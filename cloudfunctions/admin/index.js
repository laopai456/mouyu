const cloud = require('wx-server-sdk');

cloud.init({ env: cloud.DYNAMIC_CURRENT_ENV });

const { DEFAULTS, getAllConfig, invalidateCache } = require('./lib/config.js');
const { STATUS } = require('./lib/constants.js');
const auth = require('./lib/auth.js');

const db = cloud.database();
const _ = db.command;

exports.main = async (event, context) => {
  const { action, imageId, status, key, value, reason, openid: targetOpenid, role, adminOpenid } = event;
  const { OPENID } = cloud.getWXContext();

  // 鉴权：web/SCF 令牌通道 或 小程序 OPENID 角色通道（adminOpenid 仅作记录用身份串）
  const viaToken = await auth.authByAdminToken(db, event);
  const roleOfCaller = viaToken
    ? auth.ROLES.DEVELOPER
    : await auth.getUserRole(db, OPENID);
  const requestOpenid = OPENID || event.adminOpenid || (viaToken ? 'web-token' : '(empty)');
  const isDeveloper = auth.isDeveloperRole(roleOfCaller);

  try {
    if (action === 'checkAdmin') {
      return { isAdmin: isDeveloper, openid: requestOpenid, role: roleOfCaller, via: viaToken ? 'token' : 'openid' };
    }

    if (action === 'checkUpload') {
      return { canUpload: auth.canUploadRole(roleOfCaller), openid: requestOpenid, role: roleOfCaller };
    }

    if (!isDeveloper) {
      return { success: false, msg: '无权限操作', noPermission: true };
    }

    if (action === 'getPending') {
      const res = await db.collection('images')
        .where({ status: STATUS.PENDING })
        .orderBy('createTime', 'desc')
        .get();
      return { success: true, list: res.data };
    }

    if (action === 'getPendingCount') {
      const res = await db.collection('images')
        .where({ status: STATUS.PENDING })
        .count();
      return { success: true, count: res.total };
    }

    if (action === 'getStats') {
      const [pending, approved, rejected, reviewApproved, reviewRejected] = await Promise.all([
        db.collection('images').where({ status: STATUS.PENDING }).count(),
        db.collection('images').where({ status: STATUS.APPROVED }).count(),
        db.collection('images').where({ status: STATUS.REJECTED }).count(),
        db.collection('reviews').where({ action: 'approve' }).count().catch(() => ({ total: 0 })),
        db.collection('reviews').where({ action: 'reject' }).count().catch(() => ({ total: 0 }))
      ]);
      const reviewTotal = reviewApproved.total + reviewRejected.total;
      return {
        success: true,
        stats: {
          pending: pending.total,
          approved: approved.total,
          rejected: rejected.total,
          // 过审率出自 reviews 记录（人工审核口径），无记录时为 null
          reviewApproved: reviewApproved.total,
          reviewRejected: reviewRejected.total,
          approveRate: reviewTotal > 0 ? Math.round(reviewApproved.total / reviewTotal * 100) : null
        }
      };
    }

    if (action === 'getList') {
      const pageSize = (await getAllConfig(db)).adminListPageSize;
      const s = status !== undefined ? status : STATUS.PENDING;
      const res = await db.collection('images')
        .where({ status: s })
        .orderBy('createTime', 'desc')
        .limit(pageSize)
        .get();
      return { success: true, list: res.data };
    }

    // —— 配置中心：DEFAULTS 在 common/config.js（唯一源），config 集合只存 override ——
    if (action === 'listConfig') {
      const [effective, overrideRes] = await Promise.all([
        getAllConfig(db),
        db.collection('config').get().catch(() => ({ data: [] })),
      ]);
      const hasOverride = {};
      overrideRes.data.forEach(doc => { hasOverride[doc._id] = true; });
      const SECRET_KEYS = ['webAdminToken', 'uploaderToken'];
      const items = Object.keys(DEFAULTS).map(k => {
        const secret = SECRET_KEYS.includes(k);
        const has = !!hasOverride[k];
        return {
          key: k,
          value: secret ? (effective[k] ? '******（已设置）' : '（未设置）') : effective[k],
          isDefault: !has,
          isSecret: secret,
        };
      });
      return { success: true, items };
    }

    if (action === 'setConfig') {
      if (!(key in DEFAULTS)) {
        return { success: false, msg: `未知配置键: ${key}` };
      }
      // 类型与默认值对齐：数字键强制 Number，其余强制字符串
      let normalized = value;
      if (typeof DEFAULTS[key] === 'number') {
        normalized = Number(value);
        if (Number.isNaN(normalized)) {
          return { success: false, msg: `配置 ${key} 需要数字` };
        }
      } else {
        normalized = String(value === undefined || value === null ? '' : value);
        if (normalized === '' && DEFAULTS[key] !== '') {
          return { success: false, msg: `配置 ${key} 不能为空，如需还原请用 resetConfig` };
        }
      }
      await db.collection('config').doc(key).set({
        data: { value: normalized, updatedAt: Date.now(), updatedBy: requestOpenid }
      });
      invalidateCache();
      console.log('[CONFIG][INFO] set', key, '=', key.includes('Token') ? '******' : normalized);
      return { success: true, key, value: normalized };
    }

    if (action === 'resetConfig') {
      if (!(key in DEFAULTS)) {
        return { success: false, msg: `未知配置键: ${key}` };
      }
      await db.collection('config').doc(key).remove().catch(() => {});
      invalidateCache();
      console.log('[CONFIG][INFO] reset', key, '-> default');
      return { success: true, key, value: DEFAULTS[key] };
    }

    if (action === 'review') {
      const imageRes = await db.collection('images').doc(imageId).get();
      const image = imageRes.data;

      if (status === STATUS.REJECTED && image && image.md5) {
        const existRes = await db.collection('md5_blacklist')
          .where({ md5: image.md5 })
          .count();

        if (existRes.total === 0) {
          await db.collection('md5_blacklist').add({
            data: {
              md5: image.md5,
              createTime: Date.now(),
              sourceId: imageId
            }
          });
        }
      }

      await db.collection('images').doc(imageId).update({
        data: {
          status,
          reviewTime: Date.now(),
        }
      });

      // 审核记录：拒绝历史有了落点（谁拒的/为什么/何时），也是过审率等指标的数源
      const reviewAction = status === STATUS.APPROVED ? 'approve'
        : status === STATUS.FORWARD ? 'forward'
        : status === STATUS.REJECTED ? 'reject' : 'other';
      await db.collection('reviews').add({
        data: {
          imageId,
          md5: (image && image.md5) || '',
          uploaderOpenid: (image && image.uploaderOpenid) || '',
          action: reviewAction,
          reviewerOpenid: requestOpenid,
          channel: OPENID ? 'miniprogram' : 'web',
          reason: String(reason || ''),
          createTime: Date.now(),
        }
      }).catch(err => console.warn('[REVIEW][WARN] write review record failed:', err.message));

      // 人的信用轴：人工拒绝给上传者记一笔（auto-uploader 是管道批次不算人头）
      if (status === STATUS.REJECTED && image && image.uploaderOpenid && image.uploaderOpenid !== 'auto-uploader') {
        try {
          await auth.upsertUser(db, image.uploaderOpenid, {});
          await db.collection('users').where({ openid: image.uploaderOpenid })
            .update({ data: { rejectCount: _.inc(1), updatedAt: Date.now() } });
        } catch (e) {
          console.warn('[REVIEW][WARN] rejectCount inc failed:', e.message);
        }
      }

      return { success: true };
    }

    if (action === 'listReviews') {
      const page = Math.max(1, Number(event.page) || 1);
      const pageSize = 20;
      const [countRes, listRes] = await Promise.all([
        db.collection('reviews').count(),
        db.collection('reviews')
          .orderBy('createTime', 'desc')
          .skip((page - 1) * pageSize)
          .limit(pageSize)
          .get()
      ]);
      return { success: true, total: countRes.total, page, pageSize, list: listRes.data };
    }

    // —— 用户/角色管理（users 表为角色唯一治理面；env 白名单是兜底不是治理面）——
    if (action === 'syncEnvRoles') {
      // env 白名单 → users 种子（upsert 只刷 role，信用分/拒绝数等已有字段保留，防漂移）
      const envs = auth.envRoles();
      let synced = 0;
      for (const openid of envs.developer) {
        await auth.upsertUser(db, openid, { role: auth.ROLES.DEVELOPER });
        synced++;
      }
      for (const openid of envs.creator) {
        if (envs.developer.includes(openid)) continue; // developer 语义覆盖 creator
        await auth.upsertUser(db, openid, { role: auth.ROLES.CREATOR });
        synced++;
      }
      console.log('[AUTH][INFO] syncEnvRoles done, synced:', synced);
      return { success: true, synced, developer: envs.developer.length, creator: envs.creator.length };
    }

    if (action === 'listUsers') {
      const res = await db.collection('users')
        .orderBy('createTime', 'desc')
        .limit(100)
        .get();
      return { success: true, list: res.data };
    }

    if (action === 'setUser') {
      if (!targetOpenid) {
        return { success: false, msg: '缺少 openid' };
      }
      const patch = {};
      if (role !== undefined) {
        if (!Object.values(auth.ROLES).includes(role)) {
          return { success: false, msg: `非法角色: ${role}` };
        }
        patch.role = role;
      }
      if (event.creditScore !== undefined) {
        patch.creditScore = Number(event.creditScore);
        if (Number.isNaN(patch.creditScore)) {
          return { success: false, msg: 'creditScore 需要数字' };
        }
      }
      if (event.remark !== undefined) {
        patch.remark = String(event.remark);
      }
      await auth.upsertUser(db, targetOpenid, patch);
      console.log('[AUTH][INFO] setUser', targetOpenid, JSON.stringify(patch));
      return { success: true };
    }

    if (action === 'setRole') {
      // 兼容旧调用入口（等价 setUser 只改 role）
      if (!targetOpenid || !role) {
        return { success: false, msg: '缺少参数' };
      }
      await auth.upsertUser(db, targetOpenid, { role });
      return { success: true };
    }

    return { success: false, msg: '未知操作' };
  } catch (err) {
    return { success: false, msg: err.message };
  }
};

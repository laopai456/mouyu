const cloud = require('wx-server-sdk');

cloud.init({ env: cloud.DYNAMIC_CURRENT_ENV });

const { DEFAULTS, getAllConfig, invalidateCache } = require('./lib/config.js');
const { STATUS } = require('./lib/constants.js');

const db = cloud.database();

// 白名单读环境变量（云开发控制台→云函数→配置→环境变量，逗号分隔；未配置=空名单=拒绝管理操作）
const DEVELOPER_OPENIDS = (process.env.ADMIN_OPENIDS || '').split(',').map(s => s.trim()).filter(Boolean);

const CREATOR_OPENIDS = (process.env.CREATOR_OPENIDS || process.env.ADMIN_OPENIDS || '').split(',').map(s => s.trim()).filter(Boolean);

function isDeveloper(openid) {
  return DEVELOPER_OPENIDS.includes(openid);
}

function isCreator(openid) {
  return CREATOR_OPENIDS.includes(openid);
}

function canUpload(openid) {
  return isCreator(openid) || isDeveloper(openid);
}

function getUserRole(openid) {
  if (isDeveloper(openid)) return 'developer';
  if (isCreator(openid)) return 'creator';
  return 'user';
}

exports.main = async (event, context) => {
  const { action, imageId, status, key, value, openid: targetOpenid, role, adminOpenid } = event;
  const { OPENID } = cloud.getWXContext();

  const requestOpenid = adminOpenid || OPENID;

  try {
    if (action === 'checkAdmin') {
      return { isAdmin: isDeveloper(requestOpenid), openid: requestOpenid };
    }

    if (action === 'checkUpload') {
      return { canUpload: canUpload(requestOpenid), openid: requestOpenid, role: getUserRole(requestOpenid) };
    }

    if (!isDeveloper(requestOpenid)) {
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
      const [pending, approved, rejected] = await Promise.all([
        db.collection('images').where({ status: STATUS.PENDING }).count(),
        db.collection('images').where({ status: STATUS.APPROVED }).count(),
        db.collection('images').where({ status: STATUS.REJECTED }).count()
      ]);
      return {
        success: true,
        stats: {
          pending: pending.total,
          approved: approved.total,
          rejected: rejected.total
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
      return { success: true };
    }

    if (action === 'setRole') {
      const userRes = await db.collection('users')
        .where({ openid: targetOpenid })
        .count();

      if (userRes.total > 0) {
        await db.collection('users')
          .where({ openid: targetOpenid })
          .update({ data: { role } });
      } else {
        await db.collection('users').add({
          data: { openid: targetOpenid, role, createTime: Date.now() }
        });
      }
      return { success: true };
    }

    return { success: false, msg: '未知操作' };
  } catch (err) {
    return { success: false, msg: err.message };
  }
};

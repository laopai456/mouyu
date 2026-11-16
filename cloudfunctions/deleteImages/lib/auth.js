// 角色与鉴权唯一模块（唯一源：users 集合 + 环境变量兜底 + 共享令牌）。
// 角色: developer(开发者/管理) > creator(投稿者) > user(普通用户)
// 角色解析优先级: users 集合 role（治理面，控制台/后台可随时改）
//                 → 环境变量白名单兜底（兼容期，未建档时仍可用；缺省空名单=拒绝，fail-safe）
// 身份规则:
//   - 小程序端调用: 只信 cloud.getWXContext().OPENID（服务端注入，不可伪造）
//   - web 后台 / SCF 工具调用: 无微信身份，走共享令牌
//     （config.webAdminToken → admin/deleteImages/uploadFile；config.uploaderToken → autoUpload）
//     令牌未配置（空串）= 该通道关闭，fail-safe
// event.adminOpenid 只作「记录用途」的身份串（审计字段），绝不参与鉴权判断。

const { getConfig } = require('./config.js');

const ROLES = {
  DEVELOPER: 'developer',
  CREATOR: 'creator',
  USER: 'user',
};

function parseOpenidList(v) {
  return (v || '').split(',').map(s => s.trim()).filter(Boolean);
}

// 环境变量白名单（兼容期兜底；ADMIN_OPENIDS 是历史名，语义即 developer）
function envRoles() {
  return {
    developer: parseOpenidList(process.env.ADMIN_OPENIDS),
    creator: parseOpenidList(process.env.CREATOR_OPENIDS || process.env.ADMIN_OPENIDS),
  };
}

// 读用户角色：users.role 优先 → env 白名单兜底 → user
async function getUserRole(db, openid) {
  if (!openid) return ROLES.USER;
  try {
    const res = await db.collection('users').where({ openid }).limit(1).get();
    if (res.data.length > 0 && res.data[0].role) {
      return res.data[0].role;
    }
  } catch (e) {
    console.warn('[AUTH][WARN] read users failed, fallback to env whitelist:', e.message);
  }
  const envs = envRoles();
  if (envs.developer.includes(openid)) return ROLES.DEVELOPER;
  if (envs.creator.includes(openid)) return ROLES.CREATOR;
  return ROLES.USER;
}

function isDeveloperRole(role) {
  return role === ROLES.DEVELOPER;
}

function canUploadRole(role) {
  return role === ROLES.DEVELOPER || role === ROLES.CREATOR;
}

// web 后台/SCF 工具令牌通道：event.adminToken === config.webAdminToken（非空才有效）
async function authByAdminToken(db, event) {
  const expect = await getConfig(db, 'webAdminToken');
  return !!(expect && event.adminToken && event.adminToken === expect);
}

// 上传管道令牌通道：event.uploaderToken === config.uploaderToken（非空才有效）
async function authByUploaderToken(db, event) {
  const expect = await getConfig(db, 'uploaderToken');
  return !!(expect && event.uploaderToken && event.uploaderToken === expect);
}

// 统一鉴权入口（迁移期 fail-soft，部署顺序不敏感）：
// 1) 令牌通道：webAdminToken 已配置且 event.adminToken 匹配 → 视为 developer
// 2) 小程序 OPENID 角色通道：始终可用（小程序调用不受令牌影响）
// 3) 迁移兜底：webAdminToken 未配置时，允许旧 openid 白名单（P1 前行为基线，
//    web 后台/SCF 工具无微信身份就靠它）；**令牌一旦配置，此通道自动关闭**（升级为严格模式）
async function authorize(db, event, openid, rolesAllowed) {
  const expect = await getConfig(db, 'webAdminToken');

  // 1) 令牌通道
  if (expect && event.adminToken && event.adminToken === expect) {
    return {
      ok: rolesAllowed.includes(ROLES.DEVELOPER),
      role: ROLES.DEVELOPER,
      via: 'token',
      openid: openid || event.adminOpenid || 'web-token',
    };
  }

  // 2) 小程序 OPENID 角色通道
  const role = await getUserRole(db, openid);
  if (rolesAllowed.includes(role)) {
    return {
      ok: true,
      role,
      via: 'openid',
      openid: openid || event.adminOpenid || '(empty)',
    };
  }

  // 3) 迁移兜底（仅令牌未配置时）：旧 developer 白名单
  if (!expect) {
    const legacyOpenid = openid || event.adminOpenid || '';
    const envs = envRoles();
    if (legacyOpenid && envs.developer.includes(legacyOpenid)) {
      return {
        ok: rolesAllowed.includes(ROLES.DEVELOPER),
        role: ROLES.DEVELOPER,
        via: 'legacy-openid',
        openid: legacyOpenid,
      };
    }
  }

  return {
    ok: false,
    role: role || ROLES.USER,
    via: expect ? 'token-required' : 'denied',
    openid: openid || event.adminOpenid || '(empty)',
  };
}

// 上传管道鉴权（autoUpload）：uploaderToken 已配置=只认令牌；
// 未配置=迁移模式，退回旧 developer 白名单（uploader 带 developer_openid 作 adminOpenid）
async function authUploader(db, event) {
  const expect = await getConfig(db, 'uploaderToken');
  if (expect) {
    return { ok: !!(event.uploaderToken && event.uploaderToken === expect), via: 'token' };
  }
  const legacyOpenid = event.adminOpenid || '';
  const envs = envRoles();
  return { ok: !!(legacyOpenid && envs.developer.includes(legacyOpenid)), via: 'legacy-openid' };
}

// users 文档 upsert：存在则 merge patch，不存在则建默认档
// （信用分规则未做——等第一个真实滥用场景出现再加，rejectCount 先按拒绝流水记账）
async function upsertUser(db, openid, patch) {
  const now = Date.now();
  const res = await db.collection('users').where({ openid }).limit(1).get();
  if (res.data.length > 0) {
    await db.collection('users').doc(res.data[0]._id).update({
      data: Object.assign({ updatedAt: now }, patch)
    });
    return res.data[0]._id;
  }
  const add = await db.collection('users').add({
    data: Object.assign(
      { openid, role: ROLES.USER, rejectCount: 0, createTime: now, updatedAt: now },
      patch
    )
  });
  return add._id;
}

module.exports = {
  ROLES,
  envRoles,
  getUserRole,
  isDeveloperRole,
  canUploadRole,
  authByAdminToken,
  authByUploaderToken,
  authorize,
  authUploader,
  upsertUser,
};

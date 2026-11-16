// 图片状态机枚举（唯一源）：
// 0 待审核 → 1 已通过 / 3 转发群组；2 已拒绝为废弃遗留值（拒绝走 md5 黑名单 + 删记录，不落 status=2）
const STATUS = {
  PENDING: 0,
  APPROVED: 1,
  REJECTED: 2,   // 废弃遗留，仅 autoCleanup 等历史兼容路径使用
  FORWARD: 3,
};

// 数据库集合名（唯一源，新集合在此登记）
const COLLECTIONS = {
  IMAGES: 'images',
  MD5_BLACKLIST: 'md5_blacklist',
  USERS: 'users',
  LIKE_LOGS: 'like_logs',
  DISLIKE_LOGS: 'dislike_logs',
  CONFIG: 'config',
  REVIEWS: 'reviews',
};

module.exports = { STATUS, COLLECTIONS };

// 配置中心：运行参数的唯一命名源。
// - DEFAULTS：代码级默认值（唯一源）；config 集合只存运营 override（doc._id = 配置键）。
// - 解析一律走 getConfig/getAllConfig，业务代码禁止直接写魔法数字。
// - 缓存：云函数实例常驻期间 TTL 内复用，避免每次调用查库；setConfig 后调 invalidateCache。
// 注意：config 集合可能存 token，云开发控制台建集合时权限必须保持「仅创建者可读写」，
// 前端一律经云函数 listConfig 读取（token 做掩码），禁止直连查询。

const DEFAULTS = {
  // —— 分发策略 ——
  imageWindowDays: 7,        // 非首访随机图时间窗（天），窗口空则回退全量过审池
  randomMaxCount: 5,         // getRandomImage 单次拉图上限
  laughWeightCap: 15,        // 哈哈权重上限（权重 = laughCount + 1，超过上限不再增益）
  dislikeLaughPenalty: 0.5,  // 踩一次扣减的哈哈权重

  // —— 用户限额 ——
  dailyLikeLimit: 3,         // 每人每日送花上限
  dailyDislikeLimit: 3,      // 每人每日点踩上限
  dailyUploadLimit: 9,       // 非开发者每日上传上限

  // —— 清理策略 ——
  imageCapacity: 2000,       // autoCleanup 容量阈值（达到后触发清理）
  cleanupBatch: 200,         // autoCleanup 单次清理张数
  keepMonths: 2,             // monthlyCleanup 保留月数（当前月 + 上个月，累积式删更早）

  // —— 后台 ——
  adminListPageSize: 50,     // admin getList 单页条数

  // —— 鉴权 token（P1 启用；空串 = 未配置 = 拒绝 token 通道，fail-safe）——
  webAdminToken: '',         // web 后台 / SCF 工具调 admin、deleteImages、uploadFile 时携带
  uploaderToken: '',         // tools/uploader 调 autoUpload 时携带
};

const CACHE_TTL_MS = 60 * 1000;
let cache = { data: null, loadedAt: 0 };

// 读全部生效配置（DEFAULTS + override 合并结果），带实例级 TTL 缓存
async function getAllConfig(db) {
  const now = Date.now();
  if (cache.data && now - cache.loadedAt < CACHE_TTL_MS) {
    return cache.data;
  }
  let overrides = {};
  try {
    const res = await db.collection('config').limit(1000).get();
    res.data.forEach(doc => { overrides[doc._id] = doc.value; });
  } catch (err) {
    // 集合不存在/读失败时落回默认值，不影响业务
    console.warn('[CONFIG][WARN] read config collection failed, use defaults:', err.message);
  }
  cache = { data: Object.assign({}, DEFAULTS, overrides), loadedAt: now };
  return cache.data;
}

// 读单个配置项
async function getConfig(db, key) {
  const all = await getAllConfig(db);
  return all[key] !== undefined ? all[key] : DEFAULTS[key];
}

// setConfig / resetConfig 后调用，让本实例立即生效（其他实例等 TTL 自然过期）
function invalidateCache() {
  cache = { data: null, loadedAt: 0 };
}

module.exports = { DEFAULTS, CACHE_TTL_MS, getAllConfig, getConfig, invalidateCache };

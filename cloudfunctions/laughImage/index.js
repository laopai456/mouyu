const cloud = require('wx-server-sdk');

cloud.init({ env: cloud.DYNAMIC_CURRENT_ENV });

const { getConfig } = require('./lib/config.js');

const db = cloud.database();

exports.main = async (event, context) => {
  try {
    const { imageId, laughCount } = event;
    const { OPENID } = cloud.getWXContext();
    const laughWeightCap = await getConfig(db, 'laughWeightCap');

    // 必须有服务端身份（小程序真实用户），防脚本直接改权重
    if (!OPENID) {
      return { success: false, msg: '无权限操作' };
    }

    if (!imageId) {
      return { success: false, msg: '参数错误' };
    }

    if (typeof laughCount !== 'number' || laughCount < 0 || laughCount > laughWeightCap) {
      return { success: false, msg: '计数不合法' };
    }

    await db.collection('images').doc(imageId).update({
      data: { laughCount: laughCount }
    });

    return { success: true };
  } catch (err) {
    return { success: false, msg: err.message };
  }
};

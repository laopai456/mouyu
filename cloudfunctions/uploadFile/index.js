const cloud = require('wx-server-sdk');

cloud.init({ env: cloud.DYNAMIC_CURRENT_ENV });

const auth = require('./lib/auth.js');

exports.main = async (event, context) => {
  const { cloudPath, fileContent } = event;

  // 鉴权：web 后台令牌通道 或 小程序 developer（本函数主要服务 web 后台上传二维码等）
  const { OPENID } = cloud.getWXContext();
  const authRes = await auth.authorize(cloud.database(), event, OPENID, [auth.ROLES.DEVELOPER]);
  if (!authRes.ok) {
    console.log('[UPLOAD_FILE][WARN] unauthorized invoke');
    return { success: false, message: '无权限操作' };
  }

  if (!cloudPath || !fileContent) {
    return { success: false, message: '参数缺失' };
  }

  try {
    const buffer = Buffer.from(fileContent, 'base64');

    const result = await cloud.uploadFile({
      cloudPath,
      fileContent: buffer
    });

    return {
      success: true,
      fileID: result.fileID
    };
  } catch (err) {
    console.error('上传失败', err);
    return {
      success: false,
      message: err.message
    };
  }
};

const cloud = require('wx-server-sdk');

cloud.init({ env: cloud.DYNAMIC_CURRENT_ENV });

const { getConfig } = require('./lib/config.js');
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

exports.main = async (event, context) => {
  try {
    const { fileID, md5 } = event;
    const { OPENID } = cloud.getWXContext();
    const now = new Date();
    const year = now.getFullYear();
    const month = now.getMonth() + 1;
    const yearMonth = `${year}-${String(month).padStart(2, '0')}`;
    const today = now.toISOString().split('T')[0];
    const dailyUploadLimit = await getConfig(db, 'dailyUploadLimit');

    if (!canUpload(OPENID)) {
      return { success: false, msg: '无上传权限' };
    }

    if (md5) {
      // status: 0待审 1过审 2拒绝 3转发群组——3 也算重复，防止勾转后同图再入库
      const [existRes, blacklistRes] = await Promise.all([
        db.collection('images').where({ md5, status: db.command.in([STATUS.PENDING, STATUS.APPROVED, STATUS.REJECTED, STATUS.FORWARD]) }).count(),
        db.collection('md5_blacklist').where({ md5 }).count()
      ]);

      if (existRes.total > 0) {
        return { success: false, msg: '该图片已存在，请勿重复上传' };
      }
      if (blacklistRes.total > 0) {
        return { success: false, msg: '该图片已被永久拒绝，无法上传' };
      }
    }

    if (!isDeveloper(OPENID)) {
      const countRes = await db.collection('images')
        .where({ uploaderOpenid: OPENID, date: today })
        .count();

      if (countRes.total >= dailyUploadLimit) {
        return { success: false, msg: `今天上传次数已达上限（${dailyUploadLimit}张）` };
      }
    }

    await db.collection('images').add({
      data: {
        fileID,
        url: fileID,
        md5: md5 || '',
        uploaderOpenid: OPENID,
        status: STATUS.APPROVED,
        dislikeCount: 0,
        likeCount: 0,
        laughCount: 0,
        date: today,
        yearMonth,
        month,
        createTime: Date.now(),
        reviewTime: Date.now(),
      }
    });

    return { success: true, msg: '上传成功' };
  } catch (err) {
    return { success: false, msg: err.message };
  }
};
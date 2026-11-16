const cloud = require('wx-server-sdk');

cloud.init({ env: cloud.DYNAMIC_CURRENT_ENV });

const { getConfig } = require('./lib/config.js');
const { STATUS } = require('./lib/constants.js');

const db = cloud.database();

exports.main = async (event, context) => {
  try {
    const [imageLimit, cleanupBatch] = await Promise.all([
      getConfig(db, 'imageCapacity'),
      getConfig(db, 'cleanupBatch'),
    ]);

    const countRes = await db.collection('images').count();
    const totalCount = countRes.total;

    console.log(`当前图片总数: ${totalCount}`);

    if (totalCount < imageLimit) {
      return {
        success: true,
        message: `图片总数 ${totalCount} 未达到 ${imageLimit} 张，无需清理`,
        totalCount,
        deletedCount: 0
      };
    }

    console.log(`图片总数已达 ${imageLimit} 张，开始清理...`);

    // 只清待审池（status=2 已废弃恒为空，历史分支删除）；按 createTime 倒序删最老的待审
    let deletedCount = 0;
    let failedCount = 0;
    const pendingImages = await db.collection('images')
      .where({ status: STATUS.PENDING })
      .orderBy('createTime', 'desc')
      .limit(cleanupBatch)
      .get();
    const imagesToDelete = pendingImages.data;

    if (imagesToDelete.length > 0) {
      console.log(`从待审核取出 ${imagesToDelete.length} 张`);
    }

    console.log(`本次共清理 ${imagesToDelete.length} 张图片`);

    for (const image of imagesToDelete) {
      try {
        if (image.fileID) {
          try {
            await cloud.deleteFile({
              fileList: [image.fileID]
            });
          } catch (deleteErr) {
            console.error('删除云存储文件失败:', image.fileID, deleteErr);
          }
        }

        await db.collection('images').doc(image._id).remove();
        deletedCount++;
      } catch (err) {
        console.error('删除图片记录失败:', image._id, err);
        failedCount++;
      }
    }

    return {
      success: true,
      message: `清理完成`,
      totalCount,
      deletedCount,
      failedCount,
      deletedFromPending: imagesToDelete.length
    };
  } catch (err) {
    console.error('自动清理失败:', err);
    return {
      success: false,
      message: err.message
    };
  }
};
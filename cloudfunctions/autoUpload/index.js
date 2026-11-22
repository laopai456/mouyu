const cloud = require('wx-server-sdk');

cloud.init({ env: cloud.DYNAMIC_CURRENT_ENV });

const { STATUS } = require('./lib/constants.js');
const auth = require('./lib/auth.js');
const { computePHash, hamming } = require('./phash.js');

// ── pHash 近重复门（2026-11-22）：QQ 收图管道此前只有 md5 门（字节级），
// 重截图/裁切/重压缩的同梗图全部漏进待审。此门在 addImage 落库前对 JPEG 算
// 感知哈希，与近 N 天库内 phash 比对，距离≤阈值判近重复拒收。
// - 算法与本地 tools/uploader 的 Python imagehash 对齐（Lanczos+DCT+中值链路），
//   距离语义相同；实测重复对 dist=0~2、异图 ≥22，阈值 8 两侧裕量都大。
// - 与本地门是独立二层：云门比云库（QQ+本地全部入图），本地门比本地缓存
//   （煎蛋/tdl 上传时的预过滤），互不读写对方的哈希。
// - GIF/PNG/WebP/坏图解码失败 → fail-open 放行且不落 phash（与本地门同哲学）。
// - 改阈值/窗口：改下面两个常量 + 重传本函数（KISS，不进 config 中心）。
const PHASH_THRESHOLD = 8;
const PHASH_WINDOW_DAYS = 7;

exports.main = async (event, context) => {
  const { action } = event;

  // 鉴权：uploaderToken 已配置=只认令牌；未配置=迁移模式退旧 developer 白名单
  // （uploader 带 developer_openid 作 adminOpenid）。小程序用户本无通道，不受影响。
  const upAuth = await auth.authUploader(cloud.database(), event);
  if (!upAuth.ok) {
    console.log('[AUTO_UPLOAD][WARN] unauthorized invoke, action:', action || '(none)', 'via:', upAuth.via);
    return { success: false, message: '无权限操作' };
  }

  if (action === 'getTempFileURL') {
    const { fileIDs } = event;
    try {
      const result = await cloud.getTempFileURL({ fileList: fileIDs });
      return {
        success: true,
        fileList: result.fileList
      };
    } catch (err) {
      return { success: false, message: err.message };
    }
  }

  if (action === 'checkMd5') {
    // 上传前查重：uploader 在传 COS 前调用，避免重复图先落 COS 再被触发器写成重复待审记录
    const { md5 } = event;
    if (!md5) return { success: true, exists: false, blacklisted: false };

    const db = cloud.database();
    try {
      // status: 0待审 1过审 2拒绝 3转发群组——与 addImage 查重口径一致
      const [existRes, blacklistRes] = await Promise.all([
        db.collection('images').where({ md5, status: db.command.in([STATUS.PENDING, STATUS.APPROVED, STATUS.REJECTED, STATUS.FORWARD]) }).count(),
        db.collection('md5_blacklist').where({ md5 }).count()
      ]);
      return {
        success: true,
        exists: existRes.total > 0,
        blacklisted: blacklistRes.total > 0
      };
    } catch (err) {
      return { success: false, message: err.message };
    }
  }

  if (action === 'addImage') {
    const { fileID, md5 } = event;
    const db = cloud.database();

    try {
      const now = new Date();
      const month = now.getMonth() + 1;
      const yearMonth = `${now.getFullYear()}-${String(month).padStart(2, '0')}`;
      const today = now.toISOString().split('T')[0];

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

      // ── pHash 近重复门：md5 查重通过后、落库前比对感知哈希 ──
      let phash = null;
      let phashDebug = ''; // fail-open 原因随返回值带出，便于部署后诊断（成功时为空）
      try {
        // wx-server-sdk 服务端签名 downloadFile({fileID}) → {statusCode:200, fileContent:Buffer}
        // （{fileList:[...]} 是小程序端签名，曾误用报 parameter.fileID undefined）
        const f = await cloud.downloadFile({ fileID });
        if (f && f.fileContent && f.fileContent.length) {
          phash = computePHash(f.fileContent);
          if (!phash) {
            phashDebug = 'decode-fail(非JPEG/坏图)';
            console.log('[AUTO_UPLOAD][INFO] pHash 门放行(fail-open):', phashDebug, fileID.slice(-40));
          }
        } else {
          phashDebug = `download-fail(statusCode=${f ? f.statusCode : 'no-entry'})`;
          console.log('[AUTO_UPLOAD][INFO] pHash 门放行(fail-open):', phashDebug, fileID.slice(-40));
        }
      } catch (err) {
        phashDebug = `download-err: ${err.message}`;
        console.log('[AUTO_UPLOAD][INFO] pHash 门放行(fail-open):', phashDebug);
      }

      if (phash) {
        const since = Date.now() - PHASH_WINDOW_DAYS * 86_400_000;
        const lib = await db
          .collection('images')
          .where({ createTime: db.command.gte(since), phash: db.command.exists(true) })
          .field({ phash: true, md5: true })
          .limit(1000)
          .get();
        let best = null; // { md5, dist }
        for (const doc of lib.data) {
          if (!doc.phash) continue;
          const dist = hamming(phash, doc.phash);
          if (!best || dist < best.dist) best = { md5: doc.md5, dist };
        }
        if (best && best.dist <= PHASH_THRESHOLD) {
          console.log(
            `[AUTO_UPLOAD][WARN] pHash 近重复拦截: dist=${best.dist} vs 库内md5=${best.md5 || '(空)'} 本图md5=${md5 || '(空)'}`
          );
          return {
            success: false,
            duplicate: true,
            msg: `近重复图已拦截（与库内 ${best.md5 || '近期图片'} 的感知距离 ${best.dist}）`,
          };
        }
        console.log(`[AUTO_UPLOAD][INFO] pHash 门通过: 本图=${phash} 对比近${PHASH_WINDOW_DAYS}天${lib.data.length}张, 最近dist=${best ? best.dist : 'N/A'}`);
      }

      await db.collection('images').add({
        data: {
          fileID,
          url: fileID,
          md5: md5 || '',
          phash: phash || '',
          uploaderOpenid: 'auto-uploader',
          status: STATUS.PENDING,
          dislikeCount: 0,
          likeCount: 0,
          laughCount: 0,
          date: today,
          yearMonth,
          month,
          createTime: Date.now(),
        }
      });

      return { success: true, msg: '上传成功，等待审核', phashDebug };
    } catch (err) {
      return { success: false, msg: err.message };
    }
  }

  return { success: false, message: 'Unknown action' };
};

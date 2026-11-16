#!/usr/bin/env node
// 复制式公共模块同步：把 cloudfunctions/common/ 拷贝到各消费云函数的 lib/。
// common/ 是唯一源，lib/ 是构建产物（提交进 git，所见即所部署）。
// common 改动后必须重新运行本脚本，并重新上传所有引用 lib/ 的云函数。
// 用法：node tools/sync_common.js
'use strict';

const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..');
const COMMON_DIR = path.join(ROOT, 'cloudfunctions', 'common');

// 消费公共模块的云函数清单（新增消费方时在此登记）
const CONSUMERS = [
  'admin',
  'addImage',
  'deleteImages',
  'getRandomImage',
  'likeImage',
  'dislikeImage',
  'laughImage',
  'autoUpload',
  'uploadFile',
  'autoCleanup',
  'monthlyCleanup',
  'weeklyGroupCleanup',
];

if (!fs.existsSync(COMMON_DIR)) {
  console.error('[SYNC][ERROR] cloudfunctions/common/ 不存在');
  process.exit(1);
}

const files = fs.readdirSync(COMMON_DIR).filter(f => f.endsWith('.js') && f !== 'index.js');
if (files.length === 0) {
  console.error('[SYNC][ERROR] common/ 下没有可同步的 .js 模块');
  process.exit(1);
}

let copied = 0;
for (const fn of CONSUMERS) {
  const fnDir = path.join(ROOT, 'cloudfunctions', fn);
  if (!fs.existsSync(fnDir)) {
    console.warn(`[SYNC][WARN] 云函数目录不存在，跳过: ${fn}`);
    continue;
  }
  const libDir = path.join(fnDir, 'lib');
  fs.mkdirSync(libDir, { recursive: true });
  for (const f of files) {
    fs.copyFileSync(path.join(COMMON_DIR, f), path.join(libDir, f));
    copied++;
  }
  console.log(`[SYNC] ${fn}/lib <- ${files.join(', ')}`);
}
console.log(`[SYNC][INFO] done: ${CONSUMERS.length} functions x ${files.length} modules = ${copied} files`);

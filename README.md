# 木偶鱼PF - 沙雕趣图搬运工

> 微信小程序 | 沙雕趣图随机展示

> 最后更新：2026-05-10

---

## 项目概述

| 项目名称 | 木偶鱼PF |
|----------|------------|
| 项目类型 | 微信小程序 |
| 核心功能 | 随机展示梗图，用户上传，踩/送花/哈哈功能 |
| 设计原则 | 极简、傻瓜化，开源 |
| 当前版本 | v1.3.0 |

---

## 项目结构

```
mouyu/
├── 📱 小程序核心代码
│   ├── pages/              # 页面目录
│   │   ├── admin/          # 管理页面
│   │   ├── index/          # 首页
│   │   └── upload/         # 上传页面
│   ├── cloudfunctions/     # 云函数
│   ├── app.js/json/wxss   # 小程序核心
│   └── project.config.json # 项目配置
│
├── 🛠️ 工具目录（不上传）
│   ├── telegram-decrypter/  # Telegram 缓存解密
│   ├── uploader/            # 自动上传工具
│   └── tdl_downloader/      # Telegram 下载器
│
├── 📄 文档
│   ├── README.md           # 本文档
│   ├── API.md             # 云函数接口文档
│   └── .trae/rules/project_rules.md # 项目开发规范
│
└── 🔧 管理工具
    └── admin.html          # Web 管理后台
```

---

## 核心功能

| 功能 | 描述 |
|------|------|
| 随机展示 | 首页下拉刷新换图，已看图片不重复 |
| 哈哈功能 | 😂 按钮，点击后屏幕飞过各种"哈哈"文字，有权重提升效果 |
| 送花功能 | 🌸 按钮，每人每天3次 |
| 踩功能 | 💩 按钮，每人每天3次，踩后自动换图 |
| 上传入口 | 点击右上角+上传图片，每天最多9张 |
| 审核机制 | 图片上传后需管理员审核才展示 |
| 长按保存 | 长按图片弹出菜单，可保存到相册或转发给好友 |
| 开发版调试 | 开发版显示待审核/已通过/未读数量（体验版和正式版隐藏） |

### 哈哈权重系统

- 用户每点击一次哈哈，有效次数(≤15次)会记录到图片
- laughCount 越高的图片，被优先展示的概率越大
- 算法：每个图片权重 = `laughCount + 1`

### 图片展示规则

- **首次访问**：可看到所有已通过图片
- **后续访问**：只展示最近7天内**审核通过**的图片（按 reviewTime 判断）
- **开发版**：显示待审核图片，左上角显示调试面板

---

## 技术方案

| 类别 | 方案 |
|------|------|
| 前端 | 微信小程序原生开发 |
| 后端 | 云开发·云函数（Node.js） |
| 数据库 | 云开发·云数据库 |
| 存储 | 云开发·云存储 |
| 自动上传 | Python + COS SDK + SCF API |

---

## 数据库设计

### images（图片表）

| 字段 | 类型 | 说明 |
|------|------|------|
| _id | ObjectId | 主键 |
| fileID | string | 云存储fileID |
| url | string | 图片CDN地址 |
| md5 | string | 图片MD5值（去重用） |
| uploaderOpenid | string | 上传者openid |
| status | number | 0待审核/1已通过（2已拒绝已废弃：页面不再展示，拒绝=黑名单+删记录） |
| dislikeCount | number | 被踩次数 |
| likeCount | number | 被送花次数 |
| laughCount | number | 被哈哈次数（权重） |
| date | string | 上传日期 YYYY-MM-DD |
| yearMonth | string | 年月 YYYY-MM |
| createTime | number | 创建时间戳 |
| reviewTime | number | 审核时间戳 |

### qrcode（联系方式表）

| 字段 | 类型 | 说明 |
|------|------|------|
| adminContact | string | 摸鱼群管理联系方式 |
| submitContact | string | 投稿运营联系方式 |
| url | string | 二维码图片地址（可选） |

### 其他表

- `dislike_logs` - 踩记录表
- `like_logs` - 送花记录表
- `users` - 用户表
- `md5_blacklist` - MD5黑名单表

---

## 云函数列表

| 云函数 | 功能 |
|--------|------|
| getRandomImage | 获取随机图片（内存过滤status，按reviewTime判断时间窗口） |
| dislikeImage | 踩图片 |
| likeImage | 送花 |
| laughImage | 记录哈哈次数 |
| addImage | 添加图片（检查MD5去重） |
| admin | 管理员操作（审核、权限验证、统计数据） |
| getTempUrls | 获取云存储文件临时URL |
| uploadFile | 云存储文件上传（绕过免费版权限限制） |
| deleteImages | 批量删除图片 |
| autoCleanup | 自动清理（满2000张删200张，优先删已拒绝） |
| monthlyCleanup | 定时按月清理（每月3号凌晨3点删上上个月及更早，豁免转发群组） |
| weeklyGroupCleanup | 定时周清理（每周一凌晨3点删转发群组上上周及更早，仅 status=3） |
| autoUpload | 自动上传工具支持 |

---

## 自动清理规则

- 触发条件：图片总数满 2000 张
- 删除数量：每次删除 200 张
- 删除优先级：先删已拒绝(status=2，遗留兼容/存量已清)，不够再删待审核(status=0)
- 排序方式：按 createTime 倒序

**按月清理（monthlyCleanup）**：每月3号凌晨3点，删除「上上个月」及更早的图片（按 yearMonth 累积式，保留当前月+上个月；豁免转发群组 status=3；云存储文件一并删除）。测试：DevTools 控制台传 `{"dryRun": true}` 只统计不删（免白名单，部署后即可跑）。正式手动执行需两步：云开发控制台给 monthlyCleanup 配环境变量 `ADMIN_OPENIDS`（逗号分隔 openid），测试事件带 `{"adminOpenid": "<白名单openid>"}`。

**按周清理转发群组（weeklyGroupCleanup）**：每周一凌晨3点，删除转发群组素材（status=3，qqbot 滴灌池）中「上上周」及更早的图片（按 createTime 累积式，早于上周周一 00:00 即删，保留当前周+上周；云存储文件一并删除；漏跑下周一自动补上）。白名单/dryRun 用法与 monthlyCleanup 相同（dryRun 额外返回池子总数和待删数）。

---

## 管理后台 (admin.html)

访问方式：
```bash
python -m http.server 9000
# 访问 http://localhost:9000/admin.html
```

功能：
- 图片审核（通过/拒绝）
- 批量删除
- 数据统计
- 图片预览（左右切换、键盘快捷键）
- 联系方式设置（摸鱼群管理、投稿运营）

---

## 自动上传工具 (uploader)

配置 `config.json` 后运行：
```bash
pip install -r requirements.txt
python uploader.py
```

**图片压缩**：PNG/BMP/WebP/TIFF 自动转 JPEG（节省 50-80% 体积）

---

## 部署步骤

1. **建数据库集合**：config（权限**仅创建者可读写**，存令牌勿设所有人可读）、reviews（审核流水，默认权限即可）
2. **先设令牌（bootstrap，顺序敏感）**：控制台→数据库→config 集合建两份文档 `{_id:"webAdminToken", value:"自定义串"}`、`{_id:"uploaderToken", value:"另一自定义串"}`；`tools/uploader/config.json` 补 `"uploader_token"` / `"web_admin_token"` 键（同值）。顺序反了 = web 后台/上传管道/GUI 计数被拒（fail-safe，属预期）
3. **部署云函数**：admin, getTempUrls, uploadFile, deleteImages, autoCleanup, autoUpload, getRandomImage, addImage, dislikeImage, likeImage, laughImage, monthlyCleanup, weeklyGroupCleanup（改过 `cloudfunctions/common/` 时先跑 `node tools/sync_common.js` 再逐个重传）
4. **配置云函数权限**：未登录用户可调用
5. **配置定时触发器**：autoCleanup 每天凌晨2点、monthlyCleanup 每月3号凌晨3点、weeklyGroupCleanup 每周一凌晨3点（触发器已写在各自 package.json 的 `triggers`，DevTools 中右键对应云函数 →「上传触发器」即可创建）
6. **同步角色种子**：部署后进后台「用户角色」tab 点「从环境变量同步角色」（把 ADMIN_OPENIDS 刷进 users 表）
7. **启动本地服务器**访问 Web 管理工具（首次登录会 prompt 输 webAdminToken）

---

## 代码包状态

| 项目 | 值 |
|------|-----|
| 大小 | ~300KB |
| 状态 | ✅ 正常 |

已排除：tools/, docs/, admin/, .trae/, *.py, *.md, .venv/

---

## 维护规范

### .trae/rules/project_rules.md

项目开发规范，包含：
- 图片审核状态规则
- 代码评审 Checklist
- 上线回归测试用例
- 历史问题记录

### 更新规则

- 每次功能改动**完成后**，检查是否需要更新 README
- 如果有功能改动但在当前对话中未完成，**不提醒**

---

## 版本历史

### v1.3.0 (2026-05-10)

**新增功能**：
- 长按图片弹出底部菜单，支持保存到相册和转发给好友
- 添加相册写入权限声明（scope.writePhotosAlbum）

**修复**：
- 鲜花计数改为显示今日剩余送花次数（3次/天），而非图片总点赞数
- 开发者 openid 白名单更新
- debug 面板仅在开发版显示（体验版和正式版隐藏）
- .trae 目录加入打包排除列表

### v1.2.0 (2026-04-XX)

**优化**：
- 送花次数从每天1次提升到每天3次
- 图片展示时间窗口从3天扩展到7天

### v1.1.0 (2026-04-10)

**重要修复**：
- 修复正式版用户看到待审核图片的问题
- 云数据库 where() 链式调用 bug 规避（改用内存过滤）
- 时间窗口判断从 createTime 改为 reviewTime

**新增功能**：
- 开发版调试面板（显示待审核/已通过/未读数量）
- 联系方式拆分为两个独立字段（摸鱼群管理、投稿运营）
- 开发版删除按钮（当场删除不合适图片）

### v1.0.9 (2026-04-08)

- 新增 uploadFile 云函数（绕过免费版云存储权限限制）
- 管理后台批量上传改用云函数
- "社群二维码"改为"联系设置"（更安全过审）
- 刷完图后显示"联系开发者"（可复制微信号/公众号）
- 二维码改为可选功能

### v1.0.8 (2026-04-03)

- 管理后台新增社群二维码上传入口
- 二维码7天自动过期机制
- tdl_downloader 增量下载（记录消息ID，只下载新消息）
- tdl_downloader 进度显示优化
- 添加 .gitattributes 统一换行符

### v1.0.7 (2026-03-31)

- 新增首次访问规则（可看所有图，后续只看3天内新图）
- getRandomImage 优化（限制seenIds=50提升性能）
- admin 审核拒绝时自动拉黑MD5
- autoCleanup 改为满2000删200

### v1.0.6 (2026-03-27)

- 隐藏模式特效系统
- 送花解锁隐藏模式
- 飞字气泡三种动态效果
- 舞台射灯效果
- 哈哈按钮权重系统

### v1.0.5 (2026-03-26)

- 哈哈按钮权重系统
- 哈哈飞字效果增强
- 修复图片重复出现的竞态条件

---

## 已知问题

### 云数据库 where() 链式调用 bug

**问题描述**：当同时使用多个 `where()` 条件时，某些条件可能被忽略。

**示例**：
```javascript
// 错误：status 条件可能被忽略
db.collection('images').where({ status: 1 }).where({ reviewTime: _.gte(time) })

// 正确：在内存中过滤
const result = await db.collection('images').where({ status: 1 }).get();
const filtered = result.data.filter(img => img.reviewTime >= time);
```

**解决方案**：在 getRandomImage 云函数中，先查询 `status: 1`，然后在内存中过滤 `reviewTime`。

---

## 外部依赖

| 工具 | 用途 |
|------|------|
| telegram-decrypter | Telegram 缓存解密 |
| tdl_downloader | Telegram 频道图片下载 |
| uploader | 自动上传工具 |

---

## 注意事项

### 字体版权

项目代码中使用的字体均为免费商用字体：
- `-apple-system` - iOS/macOS 系统默认字体
- `PingFang SC` - 苹方，苹果开源，免费商用
- `HarmonyOS Sans` - 华为开源字体，免费商用

**请勿使用有侵权风险的字体**，如：
- 微软雅黑（版权归属方正，商业使用需授权）
- 方正系列字体（需购买授权）
- 其他未明确免费商用的字体

如需添加新字体，请确保：
1. 字体明确标注可免费商用
2. 保留授权证明文件
3. 在代码中注明字体来源和授权信息

---

## 本地部署配置（开源脱敏说明）

仓库已做历史脱敏，真实值一律放在 gitignore 的本地文件/控制台环境变量里：

| 位置 | 作用 | 做法 |
| --- | --- | --- |
| `env.local.js`（根目录） | 小程序 `wx.cloud.init` 的环境 ID | 复制 `env.local.example.js` 填入 |
| `admin/config.local.js` | 审核后台的环境 ID 与管理员 openid | 复制 `admin/config.local.example.js` 填入 |
| `tools/config.local.json` | 判重审计脚本 `tools/db_dedup_check.js` 的配置 | 复制 `tools/config.local.example.json` 填入 |
| `project.private.config.json` | 小程序真实 AppID（DevTools 优先读取，覆盖 project.config.json 的 touristappid） | 本地新建，写入 `"appid": "你的AppID"`，文件已被 gitignore |
| 云函数环境变量 `ADMIN_OPENIDS` | 角色兜底白名单：developer 角色（逗号分隔 openid；`CREATOR_OPENIDS` 为 creator 兜底，缺省同 ADMIN）。users 表有档时以 users.role 优先，env 仅兜底 | 云开发控制台→云函数→配置→环境变量 |
| 云函数环境变量 `ENV_ID` | cosUploadHandler 拼 fileID 用的环境 ID（缺失时安全跳过不写库） | 同上 |
| 环境变量 `MOYU_ADMIN_URL` | tools/gui.py 的托管后台回退地址（打包 exe 不受影响） | 本地运行 gui.py 时设置 |

鉴权模型（2026-11 概念成型重构后）：小程序调用只信服务端 OPENID（角色按 users 表/env 白名单解析）；web 后台与 Python 工具（SCF 直调）走共享令牌——`config.webAdminToken`（admin/deleteImages/uploadFile/cloud_stats）与 `config.uploaderToken`（autoUpload），**令牌未配置 = 对应通道关闭（fail-safe）**。`event.adminOpenid` 只是记录用身份串，不参与鉴权。运行参数（7 天窗/容量阈值/每日限额等）统一走「配置中心」：`cloudfunctions/common/config.js` DEFAULTS + `config` 集合 override，后台「系统配置」tab 可改。

---

## 许可证

MIT 许可证开源

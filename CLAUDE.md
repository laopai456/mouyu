# CLAUDE.md / AGENTS.md — 木偶鱼PF

> 开始任何任务前，先读 `~/.agents/global-guidelines.md`（跨项目通用规则）。本文件冲突时优先。

## 一句话
微信小程序「木偶鱼PF」：沙雕趣图随机展示 + 用户上传 + 踩/送花/哈哈互动。原生小程序前端 + 微信云开发（云函数/云数据库/云存储）。功能/部署细节看 `README.md`，开发规范/踩坑复盘看 `.trae/rules/project_rules.md`。

## 技术栈
- 前端：微信小程序原生（`app.js/json/wxss` + `pages/`）
- 后端：微信云开发（Node.js 云函数 `cloudfunctions/`，云数据库，云存储）
- 自动化工具：Python（`tools/`：telegram-decrypter / uploader / tdl_downloader）

## 启动命令
- 小程序：微信开发者工具打开项目根目录
- 管理后台：**在 `admin/` 目录下**起 `python -m http.server 9000` → 访问 `http://localhost:9000/admin.html`（服务根必须是 admin/；从项目根起会 404，对应地址变成 /admin/admin.html）
- 自动上传：`pip install -r tools/uploader/requirements.txt && python tools/uploader/uploader.py`

## 关键约定（改云函数/数据时必看）
- **公共模块（复制式）**：`cloudfunctions/common/` 是唯一源（config.js/constants.js/auth.js），`node tools/sync_common.js` 拷贝到各消费函数 `lib/`（副本提交入库）。**common 改动后必须重新 sync + 重传所有引用函数**（12 个）。禁止直接改 lib/ 下的副本。
- **配置中心**：运行参数唯一命名源 = `common/config.js` 的 DEFAULTS + `config` 集合 override（doc._id=键）。改参数走 admin.html「系统配置」tab（listConfig/setConfig/resetConfig），实例缓存 60s TTL 后生效；集合不存在 fail-open 落默认。**config 集合权限必须「仅创建者可读写」**（存令牌，勿设所有人可读）。cron 触发器仍留各 package.json（基础设施层，运行时改不了）。
- **角色与鉴权**：`common/auth.js` 唯一模块，角色 developer>creator>user；解析链 = users.role 优先 → env 白名单兜底（`ADMIN_OPENIDS` 语义即 developer，兼容期保留，缺省空=拒绝 fail-safe）。身份规则：wx 调用只信服务端 OPENID；web 后台/SCF 工具走共享令牌（`config.webAdminToken` → admin/deleteImages/uploadFile；`config.uploaderToken` → autoUpload）。**令牌是升级开关不是门槛**：未配置=迁移模式（web/SCF 退回旧 openid 白名单通道，与 P1 前行为一致，部署顺序不敏感）；一旦配置=严格模式（只认令牌，旧通道自动关闭）。`event.adminOpenid` 在严格模式只是记录用身份串。users 是角色治理面（后台「用户角色」tab 可改），`syncEnvRoles` 从 env 刷种子。
- **审核工作流**：每次人工审核落 `reviews` 集合（imageId/md5/action/reviewerOpenid/channel/reason/createTime），拒绝理由有落点，过审率指标数源。**拒绝双轴**：md5 黑名单（内容指纹轴，行为不变）+ users.rejectCount（人的信用轴，auto-uploader 不计）。写 reviews 用 .catch 吞错（集合未建时主流程不受影响）。
- **图片状态机**：status ∈ {0:待审核, 1:已通过, 2:已拒绝(废弃), 3:转发群组}（代码用 `lib/constants.js` 的 STATUS 枚举）。getRandomImage 只返 status=1，时间窗口按 `reviewTime` 判断（首次访问可看全部，后续只看 imageWindowDays 配置天内）。**拒绝不留 status=2**（「拒绝」走 deleteImages `addToBlacklist`＝md5 黑名单＋删记录＋reviews 流水；存量 status=2 已清零）。
- **哈哈权重**：`laughCount` 越高展示概率越大（权重 = laughCount + 1，上限 laughWeightCap 配置，默认 15）。
- **近重复门（双层独立）**：① 云端层 autoUpload `addImage`（覆盖 QQ 收图管道）落库前对 JPEG 算 pHash（`phash.js` 复刻 imagehash 链路，64bit hex 存 images.phash）与近 7 天库内 phash 比对，dist≤8（常量在 index.js，改了重传本函数）判近重复拒收；GIF/坏图 fail-open 放行。② 本地层 tools/uploader（煎蛋/tdl 管道）自带 pHash+OCR 文案门比本地缓存。两层算法同语义但**互不混读对方哈希**（云端只比云库、本地只比本地缓存）。补算：门上线后入库的图才有 phash，存量图不回填、随月清理滚出。
- **云数据库 where() 链式 bug**：多条件 where 可能丢条件 → 改用内存过滤（先 where status，再 filter reviewTime）。
- **autoCleanup**：满 imageCapacity（默认 2000）张删 cleanupBatch（默认 200）张待审图（status=0，按 createTime 倒序；status=2 历史分支已删——该状态恒为空）。
- **monthlyCleanup**：每月3号凌晨3点删「上上个月」及更早（`yearMonth <= 当前月-keepMonths` 累积式，默认保留 2 个月），**豁免 status=3 转发群组**（qqbot 滴灌池）；真删需鉴权（令牌或 developer，缺省拒绝 fail-safe），`dryRun` 只统计不删、免鉴权。
- **weeklyGroupCleanup**：每周一凌晨3点清转发群组图（仅 status=3）：删 `createTime` 早于上周周一 00:00（北京时间）的，累积式=「上上周」及更早，保留当前周+上周；鉴权/dryRun 规则同 monthlyCleanup。腾讯 cron 星期域 **0=周日、1=周一**（`0 0 3 * * 1 *`），别按 Quartz 的 1=周日 写。
- **令牌（升级开关）**：随时可在后台「系统配置」tab 设置 webAdminToken/uploaderToken（tools/uploader/config.json 对应小驼峰键同步填）。设了=严格模式（更安全）；不设=迁移模式照常工作。**部署云函数不需要先做任何准备**。
- **组织层（仅设计）**：合集/专题概念已占位未实施，见 `docs/collections-design.md`；触发条件（第二个按用途取图场景出现）未到不动手。
- **代码包排除**：`tools/ docs/ admin/ .trae/ *.py *.md .venv/` 不进小程序包（~300KB）。

## 字段（关键集合）
- images：`_id, fileID, status, dislikeCount, likeCount, laughCount, date(YYYY-MM-DD), yearMonth(YYYY-MM), createTime, reviewTime, md5, uploaderOpenid, phash(64bit感知哈希hex16，JPEG才落，云端近重复门用)`
- users（角色治理面）：`openid, role(developer|creator|user), rejectCount, remark, createTime, updatedAt`（信用分规则未做，等真实滥用场景）
- reviews（审核流水）：`imageId, md5, uploaderOpenid, action(approve|reject|forward), reviewerOpenid, channel(web|miniprogram), reason, createTime`
- config（参数 override，doc._id=键）：`value, updatedAt, updatedBy`
- md5_blacklist / like_logs / dislike_logs / qrcode：原样未动

## 字体版权（防侵权）
- ✅ 可用：`-apple-system`、`PingFang SC`（苹果开源）、`HarmonyOS Sans`（华为开源）
- ❌ 禁用：微软雅黑（方正版权）、方正系列（需授权）
- 加新字体前必须确认"免费商用"并保留授权证明。

## Git 规范
- commit：`type(scope): 中文描述`
- 本地 commit 后立即 push

## 工程纪律（自包含，不依赖全局文件，CC/ZCode 通用）
1. **非平凡改动前先 Plan**：涉及多文件/多函数/不确定影响范围的改动，先 plan 梳理再动手；小修可直接改。
2. **日志带固定关键词**：关键事件/状态切换/异常用固定短关键词打日志并分级（INFO/WARN/ERROR），便于 grep。

## 上下文经济（省 token，1M 上下文越长每轮越贵）
- 大文件分段读（超 200 行用 offset/limit），不重复读已读文件。
- 命令输出用 grep/findstr 过滤，不贴大段内容进对话，用 `文件:行号` 引用。
- 大范围排查委派 Explore agent，只把结论带回。
- 回答简洁，结论先行，不复述需求。

## 工作日志（WORKLOG.md，跨对话续上下文的命脉）
每次会话开始先读 `WORKLOG.md` 顶部最新条目了解上次进度。

**何时写（判定标准，按优先级）：**
1. **验证通过即写**（AI 主动）：改动落地 + 验证通过（测试/编译/核对）= 完成。验证没过的**绝不**写进 WORKLOG 当完成项。
2. **阶段切换即写**（AI 提醒）：长任务告一段落要进下一阶段，先写一条并问是否继续。
3. **用户归档即写**（用户触发）：用户说"归档/结束/换任务"，立刻写。

格式（顶部追加，最新在前，只追加不覆盖）：`## YYYY-MM-DD 标题` + 做了什么/改动文件/验证/下一步。新对话续接靠它，不靠对话历史。

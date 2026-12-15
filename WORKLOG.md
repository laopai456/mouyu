# WORKLOG

> 工作日志，最新在前。任务完成或归档时在顶部追加一条。新对话先读这里续接。

## 2026-12-15 下载器间歇自动上传：间歇塞增量上传抵扣等待 + uploader 单实例锁

- **需求**（用户）：频道间歇要停 90~300s，干脆间歇时跑自动上传，节约总时长。
- **改动**：
  - tdl_downloader_v2.py：① `GAP_UPLOAD_ENABLED/TIMEOUT(1800s)` 常量；② `run_uploader_in_gap()`——子进程跑 tools/uploader（优先 repo .venv 解释器，有 imagehash 才有 pHash 门；PYTHONIOENCODING=utf-8 防 GBK 控制台炸 `✓` 字符——裸控制台跑 uploader 会 UnicodeEncodeError 是存量问题，GUI/间歇路径都不踩；stdin=DEVNULL 防错误路径 input() 等输入卡死；超时强杀 fail-open，被杀轮本地缓存未落盘由云端 md5 门兜底判重）；③ 间歇分支改「上传抵扣间歇、剩余补睡」；④ 循环后补收尾上传（最后频道的图没有下个间歇可蹭）。
  - uploader.py：单实例锁 `cache/uploader.lock`（O_EXCL 原子建锁 + PID STILL_ACTIVE 存活检查 + 崩溃残留接管，同 downloader.lock 语义）——GUI 手动上传与间歇自动上传并发不再互踩本地缓存（各自 save 后写覆盖丢条目）。
- **成本核算**：监视目录常态 327 张/0.06GB（云容量 2000 随月清理滚出），全量 md5 重扫秒级，每间歇跑一轮无压力；上传只碰腾讯云端点不碰 Telegram，防封号节拍不变（间隔=频道实耗+上传+补睡 ≥ gap）。
- **验证**：py_compile 两文件过；锁占用冒烟过（真活 PID 持锁→判忙 exit 0；注：假锁用 PID 4 当靶子不可靠——System 受保护 OpenProcess 拿不到句柄被判死走接管，锁测试要用真活进程）；全量真跑 exit 0——**消化积压 297 新增**（近几轮下载一直没手动传）+ md5 重复 38 + pHash 门拦 20 + 文案门拦 17 + 失败 1，锁正常释放。实测 ~1s/张，297 张 ≈6 分钟在 1800s 保护内；稳态每间歇只传上一频道几十张，约 1 分钟。

## 2026-12-14 tdl 下载器频道间歇改「只补差额」——失败长耗时不再白等

- **起因**（用户看跑批日志质疑设计）：woshadiao 下载失败（retry limit=节点抖动，非卡死，进度未推进重跑无损）后，脚本仍照睡满「[节奏] 频道间歇 98s」。分析：失败路径 tdl 内部 initConnection 5 连击×60s 重连+整命令重试 1 次本身已耗数分钟墙钟，频道实际间隔早已超 90~300s 目标；且失败≈零成功流量到达 Telegram，没有风控预算可保，睡满=纯白等。极端场景（代理全断）下一频道 export 即被 `login_diag="failed"` abort 整轮，熔断存在但晚一个迭代，多付一个满额 gap。
- **改动**（tools/tdl_downloader/tdl_downloader_v2.py 单文件，CHANNEL_GAP_SECONDS(90,300) 数值未动——防封号参数红线）：间歇从「无条件睡满」改「只补差额」：`sleep(max(0, gap - 上一频道实耗))`，实耗≥目标时打印「不再补睡」。Telegram 看到的频道间隔=实耗+补睡仍≥gap，防封号语义不变；快频道之后照常有节拍。
- **验证**：python -m py_compile 过；纯计算无新 I/O，行为差异仅在失败长耗时后的下一频道。观测点=下轮跑批日志出现「上一频道实耗 Xs 已超间歇目标 Ys，不再补睡」。

## 2026-12-12 addImage 竞态收口（落库后 md5 自查，后到者认输）+ admin 文案四轮微调

- **现象**（用户报）：后台 🔍 查重打出「🔴 md5 实锤 ×1」——字节级同图两条都在库。排查：md5 门本身健全（checkMd5 预检 + addImage 落库前全库精确查、所有 status；两管道都带 md5：qq_collector.py:308 / uploader.py:669）。缝隙 = **count 查重与 add 非原子**（无事务/唯一索引）：qq_collector 与 uploader 两通道同时收同一张热图、并发调 addImage，双方 count 都=0 各自落库（uploader.py:600 注释早已承认 checkMd5→addImage 存在此竞态，addImage 内部 count→add 同形状）；次要嫌疑=调用失败自动重试撞写可见性延迟。
- **修复**（cloudfunctions/autoUpload/index.js 单文件）：add 落库后按 md5 自查 count，>1 = 自己是并发输家 → `doc(added.id).remove()` 自删 + 按「已存在」原样返回（success:false，调用方业务性失败不重试，契约零变化）。空 md5 跳过。日志关键词 `[AUTO_UPLOAD][WARN] md5 竞态自检`。
- **部署/验证**：node --check 过；tools/deploy_function.py 部署 Active、ENV_ID/ADMIN_OPENIDS/超时/内存配置恢复；checkMd5 冒烟通过。并发竞态路径无法离线复现，观测点=下次两通道同收一张热图时看函数日志自检行。存量已有的 md5 重复对（历史竞态产物）不回填，审核时人工删。
- **admin 展示真因**（用户截图实锤，上轮「旧页面/缓存」判断**错误**，道歉）：12-11 的统一只改了一半——卡片渲染分支共用（status 3 也走 reviewTime 日期分组），但外层包装 `<div class="image-grid-large">` 只在 `status===1` 套上，QQ群走 else 裸输出 → 卡片无网格约束全宽堆叠（用户截图 1 巨图）。**修复**：包装层条件放宽为 `status===1||status===3`；顺手修隐患——`id=passedGrid` 两 tab 撞 id 会导致分页加载 append 进对方 tab，改 `passedGrid-${status}`。script 抽取 node --check 过。用户 Ctrl+F5 验证。

## 2026-12-11（3）「图片加载上限」实测=无上限（20MB 秒开）；admin.html 拆除 403 兜底链+取链重试+失败占位可重试

- **需求**（用户）：大动图清理后「图片依然无法正常加载，要考虑能加载的上限是多大」。
- **实测结论：加载没有体积上限**。审核面板同款链路（getTempUrls 签名直链 → 浏览器 `<img>`）在真实浏览器体积阶梯测试：1.5MB jpg 0.6s / 8.8、11.8MB gif 1.2~1.4s / **16.3、20.1、20.2MB gif 全部渲染成功 ~1.7s**；服务端 20MB 下载 0.6~0.8s（24~32MB/s）；getTempUrls 取链是纯元数据操作与体积无关。**`QQC_MAX_KB=10MB` 与加载无关、维持不变**（它卡的是云函数 30s 超时线 ~20-22MB 与「巨图不收」的业务决定）。
- **「无法加载」的真凶（都不是体积）**：① `transformCloudUrl` 的 `tcb.qcloud.la` 无签名直链对私有存储**恒 403**（实测），面板 7 处拿它兜底=塞必裂地址；预览弹窗第三层兜底更是原始 `cloud://`（`<img>` 必裂）。getTempUrls 一抖动整批图裂。② 实锤 1 个存储对象已消失的文件（12-11 15:20 清理核验时还在、之后被未知环节删除），getTempUrls 对它永远失败 → 永久图裂。坏行规模：待审 11/11、已过审最新 50 条完好——孤例非成片。
- **改动（admin/admin.html 单文件）**：① 新增统一入口 `getSignedUrls`（失败自动重试 1 次、间隔 800ms）+ `signedUrlCache` + `retryPlaceholder`/`retrySignedImage`（失败占位「⚠ 加载失败 点击重试」，点击单文件重取，成功后换装 `<img>` 并同步 batchImages/previewImages 内存模型，挂回原预览点击）；② 拆除全部 7 处 `transformCloudUrl` 兜底（网格加载/网格渲染/查重缩略图/列表加载两分支/newImages/预览弹窗/二维码预览），取不到直链一律渲染占位；③ 查重缩略图改为 checkDupe 成功后预取直链进缓存、只渲染缓存命中的（不再放无签名 403 图）；④ 预览弹窗无链时现场取一次，取不到 `alt` 明示「文件可能已丢失」，且丢弃过期结果（弹窗已切图不再回写）。复制/下载链路（resolveCopyUrl）本就走签名直链，未动。
- **验证**：① node --check 逐 script 块语法过；② 真实浏览器（本地 http.server 托管 admin/）加载零解析错误、`transformCloudUrl` 已不存在；③ `app.callFunction` 桩测 4 场景全过——一次成功=恰 1 次调用；失败一次=恰 2 次调用且第二次拿到 map；始终失败=恰 2 次调用返回空 map；占位重试=DOM 换装 `<img>` 带签名 src。未提交（与 12-08/12-11 前两条一起等用户发话）。

## 2026-12-11（2）审核验收标准写进按钮文案：过审=只收梗图，转发=不限类型仅供Q群；统计卡/页签改名 转发小程序/转发QQ群

- **需求**（用户）：待审核验收分类要在操作按钮上写清核心——「已通过」明确只放梗图（进小程序随机刷）；「转发群组」类型不限、乱炖，只用于转发Q群。
- **改动**（admin/admin.html 单文件，纯文案零逻辑）：
  1. 批量审核按钮：`填满过审，打勾转发，未选删除` → `填满过审(只收梗图)，打勾转Q群(不限类型)，未选删除`；图例同步展开判据（填满=过审：只放梗图（进小程序随机刷）／打勾=转Q群：类型不限乱炖（仅供转发Q群））。
  2. 网格三态勾选框加 title 悬停提示（空=删除／填满绿=过审(只收梗图,进小程序)／打勾橙=转Q群(不限类型)）。
  3. 「已通过图片」「转发群组图片」两个 tab 标题后缀判据说明（灰色小字）。
  4. 列表模式按钮区分语义：status 0 `通过`→`过审(梗图)`；status 3 `通过`→`过审(进小程序)`，均带 title。
  5. 命名统一（用户拍板，二轮）：统计卡/页签/内容标题全量改名——「已通过」→「转发小程序」、「转发群组」→「转发QQ群」（含按月删除确认文案、每月统计行、批量审核代码注释），grep 全文旧词零残留。
  6. 三轮微调：批量审核按钮文案收拢为「通过」（判据留给图例+悬停 title）；「🔄 重新载入」→「🔄 刷新」（含完成日志关键词）；**转发QQ群 tab 展示与转发小程序对齐**——原为老式列表行，现同走 reviewTime 日期分组网格+悬停浮层，浮层内加「过审」按钮（转正进小程序），列表渲染分支的 status===3 死分支删除。
  7. 四轮：**删「审核记录」tab**（用户拍板没用）——页签/reviewsTab 块/switchTab 与 reloadAll 分支/loadReviews+REVIEW_ACTION_BADGE+reviewPage 全删；**云端 reviews 集合照常写**（审核流水数据源保留，listReviews 云函数未动），拒绝弹窗「将记入审核记录」文案属实保留。「待审核」→「待审」（统计卡/页签/标题/空态/按月删除文案/每月统计 6 处）。
- **验证**：script 抽取 node --check 过（每轮复验）；grep 核对全部改动点终态。三轮均为文案/渲染分支小改，无数据与云函数改动。
- **用户侧**：Ctrl+F5 刷新 admin.html 即见。
- **注**：验收判据是人工审核标准（文案提醒），未做代码层强制——过审内容是否梗图仍由审核人判断。

## 2026-12-11 文案门补「最长公共连续块」判据：跨频道裁切重复漏检根因修复

- **现象**（用户报）：今天一批上传里同一热图两张裁切版（wtmsd 紧凑裁切 vs 另一频道 Instagram 全框带 UI），三道门全放行（一张已过审、一张待审）。用户截图实锤。
- **根因**（实测复现，量化）：① md5 不同像素，放行✓正确；② pHash 汉明距离 **26** >> 阈值 8（裁切+UI 叠层彻底打散感知哈希；admin 🔍 疑似档 9~15 也够不着，结构性盲区）；③ **文案门是 bug 级漏检**：两版 OCR 全成功且同批入库（11:38/11:42），3-gram 预筛包含度 0.97 命中候选，但确认环节 `ratio()=0.373 < 0.6`——28 字核心文案逐字一致，被全框版 130 字 Instagram UI 噪声（likes/作者名/简介）按全长稀释。来源跨频道（wtmsd 1214996122 vs 1341930464），同款热图两管道各传一份。
- **修复**（tools/uploader/uploader.py 单文件）：确认环节加 LCB 判据——`ratio≥0.6 或（最长公共连续块≥18字 且 公共shingle/较短侧≥0.5）`。**包含度按较短侧归一（对称）**：初版按候选侧归一有方向漏洞（长噪声版先进缓存时 26/128=0.2 被自家门槛拦住照样漏），实施中自纠。18 字 > 煎蛋徽章水印 ~17 字避 boilerplate；0.5 挡连载同开头异正文。已知副作用：短文案完整包含于长文案会命中=裁切重复的形状，属期望行为。缓存 schema/倒排索引/fail-open/隔离逻辑全不动。
- **验证**（.venv python -I 离线，py_compile 过）：7 用例全过——真实案例双向命中（37%|30字）、18/17 字边界精确、无关对放行、煎蛋水印条目仅 1 条无对可撞；全库审计（2053 条，候选 1046 对）新判据命中 **85 对**，抽检全为真实跨管道/跨频道重复（同条推特线程两管道各传一次类）；连载保护真实对命中 2 例：其一 ratio 0.76 旧门也会拦（非本判据回归），其一共享 27 字完整图表标题的信息图对（软失败进隔离区可捞回，可接受）。
- **部署/观测**：脚本改动 **GUI exe 不用重打包**；下批上传看 `[文本门] 文案重复(相似度X%|公共块N字)` 命中行验证实战召回。**存货处置**：待审的 1214996122_212700 由用户在 admin 手动拒绝（走 md5 黑名单），已过审那张不动。云端 pHash 门/admin 🔍 对 dist>15 裁切重复的盲区本次不动——文案门补位（此类图几乎都带相同标题文案）。
- **注**：uploader.py 本次提交同时带上 12-10(3) 的 3-gram 预筛换代（当时验证过未提交）。

## 2026-12-10（6）来源群角标锚卡片顶部 + 瀑布流回滚（用户拍板：保留宽×1.8 裁切）

- **现象**：用户报「仍有图底部文字不可见」。瀑布流（未提交的上次改动）下长图卡片全量渲染、底缘远超首屏，锚底部的 src-badge（来源群组「书荒交流群3.5」）看不见。用户两点拍板：①浮层信息要在首屏方便看（顶部没问题）；②**宽×1.8 clamp+cover 裁切逻辑保留不动**——「不然八宫图怎么正常显示」，瀑布流全量渲染方向错误。
- **修复**（admin/admin.html）：
  1. `.src-badge` 锚顶部：`bottom:8px→top:2px`、`left:8px→44px`（让开勾选框）、`z-index 3→2`（低于悬停按钮），与查重结果条同 lane（查重结果出现时覆盖角标，可接受）。
  2. **回滚瀑布流**（对照 HEAD 逐字恢复）：`.batch-review-grid` 恢复 `display:grid; repeat(4,1fr)`；恢复 `clampLongImage` 函数（高>宽×1.8 → max-height=宽×1.8 + object-fit:cover，点击放大看全）+ img `onload` 挂钩 + CSS 注释；删瀑布流的 columns/break-inside。
- **验证**：script 抽取 node --check 过；IAB 驱动浏览器真数据实测（13 待审核）：四宫格 3 张长图 maxH=卡宽×1.8（324→583px）cover 裁切、1 张短图（1155×481）不裁；八宫格同样紧凑；角标卡内 top2/left44 首屏内可见，截图确认 4/8 宫格两态。用户侧待 Ctrl+F5。
- **注**：`switchTab` 依赖隐式 `window.event`，只能真实点击触发（脚本直调会炸 event.target）——历史设计未动，自动化验证要走真实 click。

## 2026-12-10（5）查重结果条从卡片底部改到顶部（用户实测「点了没有结果条」）

- **现象**：用户点 🔍 报「没有结果条」——功能链路本身通（SCF + 驱动浏览器实测都出结果），问题出在**结果条锚卡片底缘**：待审多为长图/长截图卡片，底缘整段在首屏之外，点完看不到任何反馈（用户截图实锤：「窗口不够大一眼看不到，首屏看不到底部信息」）。
- **修复**（admin/admin.html）：结果条/查重中…/查重失败三种浮层全部 `bottom:2px → top:2px`，贴着 🔍 按钮出现=首屏必见；`left:44px` 让开左上勾选框、`z-index 3→2` 低于按钮与勾选框（悬停时按钮仍可点）。曾先加 scrollIntoView 兜底后移除——浮层容器是 0 高 flow 盒（内层才是 absolute），`block:'nearest'` 对容器判定「已在视口」不滚动，治标不可靠；顶部锚定才是正解。
- **验证**：script 抽取语法过；驱动浏览器全新会话路径（清 localStorage→粘贴 openid 登录→待审核→点 🔍）：点完 400ms 出「查重中…」、结果「✓ 库内无相似（最小距离 18 / 扫描 560）」落在卡片顶部 scrollY=0 首屏内，截图确认勾选框未被遮挡。用户侧待 Ctrl+F5 重试确认。

## 2026-12-10（4）审核面板「🔍 查重」上线：单图对全库（md5 精确 + pHash 近邻）+ 部署事故修复（迁移兜底丢失）

- **需求**（用户）：审核时图错开出现没法两两比对，要「看到疑似重复就一键查全库」。Plan 已批（EnterPlanMode 双探索代理摸清 admin/index.js 动作结构与 admin.html 卡片渲染）。
- **功能实现**：
  1. 云函数 admin 新增 `findDup`（admin/index.js，developer 闸后）：入参 `{imageId, phash, md5}`（前端从待审 doc 直接带，云端不读图）；md5 精确 `where({md5})` 排自身；pHash 按 getRandomImage 的 BATCH=1000 skip/limit 全库分页（orderBy createTime 保证分页稳定），BigInt hamming（复制 autoUpload/phash.js:135，注明不做 common 化）逐条比对；返回 `exact/near(dist≤8 与 9~15 混排前 10)/minDist/scanned/noPhash`。只读不写。
  2. admin.html：网格卡片加「🔍」按钮 + `dupe-strip` 底部浮层结果条（红 md5 实锤 / 黄近重复 / 橙疑似 dist9~15 / 绿无相似+最小距离，附 top3 命中缩略图 transformCloudUrl 直链）；`checkDupe` 走 callFunction 包装器（adminToken 注入+noPermission 补填重试沿用），结果存 `img._dupeInfo` 重绘存活；旧档案无 phash 提示仅 md5 查重。范围 v1=网格模式（列表/弹窗插入点已探明未做）。
- **部署事故（诚实账，两轮修复）**：首次部署后用户 GUI 报 `WARN 待审核数查询失败: 无权限操作`——**461bfc4（11-16 角色层）重构时 admin/index.js 弃用 auth.authorize 换手搓 authByAdminToken+getUserRole，丢了「迁移模式 adminOpenid 白名单兜底」；该重构后的代码今天才第一次被部署上线**，无 OPENID 的 SCF 调用方 cloud_stats（GUI 待审计数）当场被拒。第一轮改回 auth.authorize 修好 SCF 侧；用户测 🔍 又被误弹令牌框——authorize 的迁移兜底是 `openid || adminOpenid`，web 前端走 cloudbase 匿名身份（OPENID 恒真且非开发者），真开发者号（adminOpenid）永远轮不到。第二轮改为显式候选序：令牌 → 迁移模式(未设 webAdminToken)时 adminOpenid 白名单 → 协议端 OPENID；同时 checkDupe 补上漏掉的 `adminOpenid: currentUser.openid`。SCF 三向验证：白名单开发者 getList/findDup 成功、伪造 adminOpenid 正确拒绝。教训入记忆：**部署不只是改契约时危险——「把积压的重构代码首次带上线」同样改变线上行为；且迁移期身份通道要多身份候选（web 身份≠协议端身份），部署前 git log 对比线上版本与 HEAD 的语义差**。
- **验证**：node --check 两文件过；部署两轮（Active+配置恢复）；cloud_stats 实测恢复 `pending:39 approved:685`；SCF E2E（adminOpenid 迁移通道）4/4——全库扫描 576 条、自身排除、minDist=14 且真实逮到疑似对（reject 待审 vs 831053249 待审，dist=14）；B/C 阳性对照未跑成（本地 39 张已被上传链删除，无对照样本，hamming 为生产代码原样复制兜底）。
- **待用户 UI 冒烟**：刷新 admin.html → 点卡片 🔍 → 看结果条+缩略图（F12 Console 有完整 JSON）。
- **未做（范围外）**：列表模式/弹窗入口、自动徽章批量扫描、webAdminToken 设置（用户确认从未设置=迁移模式，SCF 验证靠 adminOpenid 白名单通道）。

## 2026-12-10（3）文案门换代：前缀精确匹配 → 3-gram 倒排索引预筛 + difflib 确认（上线以来文案命中 0 的根因修复）

- **需求**（用户）：「识别文字 12 个鉴重复，成功率一般，要不要识别整张图？」——事实澄清：RapidOCR 本来就整图识别（成本在识别已付），16 字前缀（`TEXT_FINGERPRINT_LEN=16`）只是索引键；真负担在比对策略。
- **根因**：前缀精确匹配太脆——开头 16 字一个 OCR 误读/一行水印/块序变化就 miss，相似度确认没机会跑 → 上线以来 `[去重门]` 文案命中恒 0。
- **方案**（用户拍板「用推荐方案」）：3-gram 倒排索引预筛 + difflib≥0.6 确认。`_shingle_hashes`（crc32 稳定签名，截 200 字与缓存口径一致）；批起跑从缓存**全文**重建索引（不存新字段=旧格式条目天然兼容），批内即插即比；查询取归一化重合度（overlap/候选自身 shingle 数，防长文案绝对数偏大）top3 候选进 difflib。缓存 schema 不变（prefix 照写，dedup_audit 兼容）。
- **改动**（tools/uploader/uploader.py，仅此一文件）：+import zlib、+_shingle_hashes、+`_build_text_index`、__init__ 建索引、text_gate 换匹配核心+放行时入索引。
- **验证**：py_compile 过；离线 6/6——换开头同文案命中（旧门必 miss 场景）/连载同前缀异正文不误伤（相似度<0.6）/无关放行/即插即比/旧格式缓存兼容/2000 条索引+100 查询 0.04s。GUI exe 不用重打包（脚本改动）。
- **观测路径**：下批上传看 `[去重门] ... 文案命中 N`——召回上来后若连载误伤冒头，调 TEXT_SIMILARITY_MIN（0.6→0.7）一行常量；dedup_audit 的前缀碰撞段仍可跑（prefix 照写）但参考意义下降。

## 2026-12-10（2）reject 频道反复卡死根因三连：降序截断静默丢图 + md5 已知重下 + 无 tmp 卡死即冷却

- **现象**（用户）：xinjingdaily_reject 又卡（2/50），「总不能每次等两小时再重下吧」。
- **根因①（静默丢图，严重）**：tdl export 的消息序是**新→旧**，而截断取列表前 N 张、水位推进到已处理段 max——降序下=保最新段、水位越过最老尾段 → **每轮截断余量被静默跳过，永不再下**（「余量下轮继续」在降序下是假的）。修复：导出列表统一升序（老→新），截断保最老段，余量在新段下轮自然续上；顺带下载顺序变成从老到新。
- **根因②（白耗重下）**：reject 是主频道镜像，大量内容同 fileID 早已入账（9 月就有），但待下载清单只排除「磁盘已有」不排除「md5 已记录」→ 反复下载→批末去重删除。修复：md5 已记录的文件直接跳过重下；整批全部已入账时水位越过整批直接完成（不再每轮空导出）。
- **根因③（卡死即放弃/冷却）**：无 .tmp 卡死原路径直接 break 放弃，遇网络失败分支吃 2h 冷却。修复：无 .tmp 卡死改为 60s 后原地重试（≤3 轮，skip-same 保住已落盘文件）——瞬断而非单文件毒时新会话往往能续上；只有干净失败（非卡死）才进 2h 冷却。
- **验证**：py_compile 过；离线 7/7（全已知早退+水位推进/升序截断取最老段/已知剔除/无 tmp 卡死重试后成功）；真机 E2E——reject 40 计划=13 已知跳过+39 实下（37 新+1 重复），**水位 107875→107958 一步走完两天积压**，零卡死零重试；wtmsd 冷却到期顺势 94 张完成（水位→212621）；锁自动清，9 频道 next_pull=12-11。
- **注意**：reject 39 张已落盘待 GUI 上传链消化；截断语义变化后，cap 只算真实待下载（已知重复不占额度）。

## 2026-12-10 卡死半小时无人管：检测盲区（无 .tmp + 进度条活跃）+ 仿真揪出 strike 清零老 bug

- **现象**（用户）：xinjingdaily_reject 下到 14/50 后卡死半小时，无输出、目录无 .tmp、tdl 进程活着。
- **根因（检测盲区）**：四道防线对这种状态全盲——stdout 静默/总超时都被「进度条活跃」重置（else 分支才计时）；`.tmp 停滞`要求 has_tmp，tdl 卡在两文件之间时目录无 .tmp。
- **修复①**：终极兜底 `DOWNLOAD_NO_NEW_FILE_TIMEOUT=900s`——无新文件落盘超 15 分钟无条件终止（正常最慢单文件 ~80s，12 倍余量；skip-same 批量阶段远短于此）。
- **修复②（仿真揪出的原生老 bug）**：`.tmp 停滞`的 strike 计数在两次判定的 `else` 分支被无条件清零——240s 间隔内被 239 次循环洗掉，**2 击永远凑不齐，毒文件快速路径自始从未真正生效过**。改为仅在 `.tmp` 消失时清零（新文件落盘时本来就有清零）。
- **验证**：run_cmd 仿真 3/3——无 tmp+进度条活跃 12s 终止（旧行为=永久挂）/有 tmp 装死 2 击 10s 终止（旧行为=无限刷 (1/2)）/健康下载不误杀。真机：杀卡死实例（24548+tdl 5592）→ 僵尸锁被 GetExitCodeProcess 判活正确接管（二次实战验证）→ 补跑恢复。reject/wtmsd 在 2h 冷却中（GUI 链早前失败标记），~12:45 到期自动补剩余 36 张，已落 14 张 skip-same 不会重下。
- **教训**：「stdout 活跃」不是存活的证据（进度条 spinner 会伪装）；多重兜底之间要互相独立（.tmp 有无 × stdout 活跃与否四种状态都要有终点）；计数器在等待窗口内被中间迭代清零是典型累积 bug，仿真用短超时才能暴露（生产 240s 间隔肉眼永远看不出）。

## 2026-12-09（3）3DM 抓取器改「只抓今天/昨天」+ 日志打印文章发布日期（仿煎蛋 2 天窗口）

- **需求**（用户）：「打印文章日期，只要今天跟昨天的，跟煎蛋一样。」
- **实测**：列表条目自带发布时间 `<span class="time"><i></i>2026-12-09 20:00:46</span>`（与文章页「时间：」一致），选篇不必进文章。轻松一刻约 20:00 发、工作日不定期（近期周二~周五）；周一「内涵囧图」、周五「福利囧图」（不抓）。
- **改动**（只动 `tools/3dm/3dm_scraper.py`；GUI/exe 不用重打包，脚本走子进程源码）：
  - 选篇 = 命中系列 + 发布日期在时间窗内 + 未抓完。时间窗 `backfill_days`（默认 2=昨天+今天，按北京时间比日期，同煎蛋）；列表翻到「本页最旧一篇早于窗口」即停（每页 20 篇 ≈ 1 个月，通常只翻 1 页）。
  - 日志带日期：`3DM_LIST_OK … 窗口=12-08~12-09 待抓N篇(今天a篇 昨天b篇) 窗口内已完成c篇 窗口外d篇 非目标系列e篇 列表最新=<日期>「标题」`；`3DM_ARTICLE_START/DONE <id> <日期> …`；`3DM_NOTHING` 写明窗口与列表最新一篇；窗口外明细 `3DM_STALE_SKIP` 只进文件日志。
  - **废弃 `floor_id`（历史截止线）与 `first_run_articles`/`--first-run-articles`**：时间窗已天然限定范围，首次运行也是今天+昨天全抓（取代上一条 3DM 记录里的「首跑只抓最新 1 篇」）；旧状态里的 floor_id 读到即丢。上限调为 图 300 / 篇 3（原 200 / 2）——两天窗口全量最多约 3 篇 240 张，对齐煎蛋的 300，免得一次点不完。
  - 条目缺发布时间 → 不抓并 WARNING `3DM_LIST_DATE_MISS`（页面结构变了要被看见，而不是默默抓一堆旧文）。
- **验证**：py_compile 过；离线断言 29/29（真实列表 HTML：20 篇全有日期且新→旧、空状态挑 8187+8185 且只翻 1 页、真实状态只剩 8185 且 floor_id 被丢、都完成 → NOTHING 文案、跨日/历史日窗口、缺日期告警、篇数上限、选篇不写状态）；联网 dry-run（临时缓存、0.2 倍速）：`待抓2篇(今天1篇 昨天1篇) 窗口外15篇`，两篇各 20 页 80 张候选共 160，网页 41 个（列表仅 1 页），未写状态。dry-run 追加进 `tools/3dm/logs/3dm.log` 的测试行已截掉，用户实跑记录与 `cache/state.json` 原样保留。
- **注意**：更早的文章不回补——隔几天没点，中间几期就跳过了（与煎蛋同哲学）；想放宽改 `tools/3dm/config.json` 的 `backfill_days`。
- **下一步**：用户下次点「3DM下载」会抓昨天的第 1819 期（80 张 ≈ 20 分钟），之后每次只补今天/昨天的新期。

## 2026-12-09（2）qq_collector「云端拒绝-异常 msg=(空)」查因：autoUpload pHash 门对大图 OOM/超时（仅调查，未改代码）

- **需求**（用户）：GUI 机器人日志里 `qq_collector [云端拒绝-异常] … msg=(空)` 成簇刷屏，查原因。
- **结论**：不是鉴权/网络。`autoUpload` 的 pHash 近重复门把整图 `cloud.downloadFile` 进函数 + 纯 JS（jpeg-js）解码，而函数只有 512MB/30s：① ≥约 25MP 的 JPEG（实测 4500x6000 手机原图）解码时 `Task memory exceeded 512 MB`（statusCode 434，~9s）；② ≥约 20MB 的文件（实测 23.6MB GIF）光下载就超 30s → `Invoking task timed out after 30 seconds`（statusCode 433，内存才 97MB）。平台级崩溃的 RetMsg 是合法 JSON `{errorCode:-1, errorMessage, statusCode}`——**没有 success/msg 键**；qq_collector（qqbot `plugins/qq_collector.py:380-386`）只取 msg/message → `(空)` → 走「系统性拒绝」分支回拨水位 → 每 10 分钟重扫一轮、每轮重传 COS 再崩，5 轮后「放弃该时段的漏图」。
- **复现手法**：拿 COS 孤儿对象按 qq_collector 同样的 ClientContext 直调 `autoUpload addImage`，读 `Invoke().Result.ErrMsg`（SCF `GetFunctionLogs` 对这些微信云函数查不到日志，TotalCount=0）。
- **影响面**（12-08 14:49 起）：28 个文件全部不在库（12 个 JPG + 16 个 19~28MB GIF，均为用户 3873974653 在群 515872533/748214521 所发，`checkMd5` 逐个核对）；COS 孤儿 235 个对象 / 3.7GB（`memes/2026-12/`）；bot.log 230 条 WARNING。同期其余 289 张正常入库，30 条「近重复图已拦截」是正常业务拒绝。
- **顺带**：① `cloudfunctions/autoUpload/phash.js`、`package.json`（jpeg-js 依赖）、`package-lock.json` **从未入库**（未跟踪），而 HEAD 的 `index.js` 依赖它们——干净检出后部署会崩；② 12-09 成功入库的 289 张里抽查 12 张仅 3 张仍在库（当时待审 13 张），非本故障所致，原因未查。
- **状态**：**未修**，等用户定夺。建议：A 云端加「下载限时 ~8s + 解码前读 SOF 做像素上限（16MP）」，超限 fail-open 不落 pHash，再重部署；B qq_collector 加 `errorMessage` 兜底显示真实原因（uploader.py:636 同口径）；C 云端修好后拿 COS 现成对象补入库 + 清孤儿。
- **诊断脚本**：全部临时（%TEMP%），已删；两个仓库代码零改动。

## 2026-12-09 3DM「人在囧图」抓取器 + GUI「3DM下载」按钮（仿煎蛋）

- **需求**（用户）：「像煎蛋一样增加一个按钮，3DM下载，去抓取梗图」，接口在 `Documents\GitHub\meme\CLI\captured_apis.json`，「有问题跟我确认」。**确认结论：抓包里没有内容接口**——17 条全是广告位计数（`fc.3dmgame.com/gimg|dimg`）、百度统计、`getuserlogin`，唯一的业务请求 `arclistpost` 只是批量查文章互动数且没抓到响应体。原因不是站点没做接口，而是 3DM 页面是服务端直出 HTML（浏览器不向服务器要数据，所以抓不到），改网页解析，用户已认可。系列范围用户拍板：轻松一刻 + 内涵囧图，排除周五福利囧图。
- **站点结构（实测）**：内容在子频道 `/bagua_65_1/`「人在囧图」（`/bagua/` 首页是混合流，混 Cos/女星「福利图赏」，不能用）；主列表 `<div class="news_list">` 每页 20 篇，只有 3 个系列（3DM轻松一刻第N期 / 周一内涵囧图 / 周五福利囧图）；文章分页 `/bagua/{id}_N.html`，正文图在 `<div class="news_warp_center">`，每页 4 张，一期轻松一刻 20 页 80 张；末页分页器是 `<li class="next disabled">` 无 `<a>`；图片 CDN（img.3dmgame.com / pic.rmb.bdstatic.com，含 http 混源）无防盗链，无需登录/验证码。
- **新增 `tools/3dm/3dm_scraper.py`**（仿煎蛋：同款拟人节奏/退避/图片熔断/控制台白名单，日志前缀 `3DM_`）：列表 → 选篇 → 顺 next 翻到底 → 下图。① 系列白名单 `series_keywords`（标题含子串即抓）；② 增量状态 `cache/state.json`：`floor_id` 历史截止线 + `done` 已抓完文章——首次运行只抓最新 `first_run_articles`(1) 篇，floor 落在该篇，**更早历史不回溯**，之后每轮只追新（新的在前，`max_articles_per_run`=2）；半途中断不记 done，下轮重扫、已有文件幂等跳过；③ 文件名 `3dm{文章id}_{页}_{序号}.ext`；④ 结构锚点找不到即报错收手（宁可不抓，不去侧栏推荐里乱抓），next 必须是本篇分页才跟；⑤ `--dry-run`、`--cache-dir`（测试重指 tmp，不碰真实水位）、`--max-pages-per-article`（设 5=每期只取前 20 张）。
- **改动文件**：`tools/gui.py`（「😂 3DM下载」按钮 + 进度规则 `3DM_PROGRESS` + 置灰组/tooltip/已下载计数；**minsize 880→960**——多一个按钮后缩到原最小宽度，「待审核」数字贴住「TG下载」、「停止」被压窄 36px）；`admin/admin.html`（`getSourceGroup` 加 `3dm` 前缀规则 → 标「3DM{文章id}」，带前缀不靠位宽猜，避开煎蛋当年被当群号的坑）；`.gitignore`（tools/3dm 运行时产物）；`tools/uploader/config.json`（watch_folders + `Downloads\3dm`，本地不入库）；`dist/木偶鱼工具.exe` 重打包（PyInstaller 6.21.0，exe 当时未在运行）。
- **验证**：py_compile 过；离线断言 47/47（探针 HTML 解析/白名单/floor 选篇语义/幂等/熔断/日志白名单——首版 3 个 FAIL 全是测试期望写错，非代码问题）；tmp 缓存 E2E 真跑：dry-run 候选 80 张、实跑 3 张 GIF 魔数正确、同缓存续跑已有 3 张幂等跳过再下 5 张；`getSourceGroup` node 新旧对比 10 形态仅 2 个 3dm 名字变化；GUI tkinter 冒烟 22/22（DPI 无感知=exe 实际运行态：默认 1040 按钮组间距 126px、最小 960 间距 46px）；新 exe 拆包核对含新代码 + PrintWindow 离屏截图确认按钮在位、启停正常无残留。
- **注意**：① 一期 80 张 + 20 页 ≈ 100 请求，默认节奏约 20 分钟/期，首次点「3DM下载」约 20 分钟属正常（之后每天一期）；② **轻松一刻自身也混擦边图**（第 1819 期末图即内衣 Cos 照），系列白名单挡的是整个系列、挡不住单张，待审核是唯一闸口；③ bdstatic 的 GIF 可达 8MB+，uploader 只压 png/bmp/webp，GIF 原样上传（与煎蛋一致）；④ 未提交；真实状态目录 `tools/3dm/cache` 尚未生成，用户首次点击即首次运行。
- **教训**：验证打包后的 exe 别用置顶 + ImageGrab 截图——抢不到前台焦点时抓到的是用户前台窗口；改用 `PrintWindow` 离屏抓窗口自身 + `SW_SHOWNOACTIVATE` 拉起不抢焦点，且关窗必须放 `finally`（首版脚本崩在关窗前，留了一个 exe 实例，已发 WM_CLOSE 优雅关闭）。

## 2026-12-08（3）空轮推进到期日（rvalue_daily 天天空转根因）+ 一次测试事故自愈（真实 progress 缓存被毁后从日志重建）

- **需求**（用户点破）：「不是两小时内的跳过么？」——rvalue_daily 空导出后仍每轮 auto 被探测。根因：`filter_and_download` 两处空路径（纯空导出 :790 / 全被漫画过滤+黑名单剔光 :820）直接 return，不写 `next_pull`/`last_ok_ts` → 频道永远保持「到期」，2h 成功冷却（12-08（1）建立的 `SUCCESS_COOLDOWN_HOURS`）也吃不到，每轮白付一次握手+导出。
- **修复**：两处空路径都走 `mark_pulled`（推进 next_pull 1~2 天 + 写 last_ok_ts），打印「没有找到图片（记为已检查，下轮到期日已推进）」——grep 关键词不变。语义 = 空轮也是一次成功检查，与其他频道的「成功→次日」节奏一致。
- **验证**：py_compile 过；离线 4 组断言（空导出推进/全黑名单剔光推进/调度器跳过推进频道且无记录频道仍到期防饿死/测试隔离不碰真实缓存）全过；真机 `--auto`：rvalue_daily 空轮被标记推进，**9 频道全部 next_pull=2026-12-09**，今日零浪费探测。
- **测试事故（诚实账）**：首轮离线测试直接引用模块常量 `PROGRESS_CACHE_FILE`（真实路径），save+unlink 把 9 频道真实进度缓存覆盖后删除。git 未跟踪、无备份。**从本对话内抓取的两轮日志精确重建**（上午 GUI 链 5 频道 last_id/时间 + e2e4 的 jandan_pic=185532/fucku_idiot=28271/acgdaily=62147），重建后经 `due_channels` 校验=仅 rvalue_daily 到期，与预期全符。损失项：`last_img_ts`/`last_ok_ts` 不可精确重建，留空——停更体检对无记录频道不误报，下次有图拉取自动回填；2h 冷却下轮拉取后自然恢复。
- **教训**：离线测试引用模块级缓存路径常量必须先重指 tmp（`v.PROGRESS_CACHE_FILE = tmp/...`），断言前先想清楚模块函数会写哪些真实路径。

## 2026-12-08（2）实例锁判活加固：OpenProcess 成功≠进程活着（僵尸句柄把锁卡死一上午）

- **现象**：上午 GUI 定时链（PID 908）跑完 5 频道（woshadiao/shadiao_refuse/xinjingdaily/xinjingdaily_reject/wtmsd，11:22 记完 wtmsd）后被硬终止、锁未清理；此后用户点下载 ×2 + 我的补跑 ×1 全被弹回「另一下载实例正在运行（PID 908）」。
- **根因**：Windows 被终止的进程对象在父进程（GUI 持子进程句柄）未退时会残留，`OpenProcess` 对这种僵尸对象照样成功——`_pid_alive` 只看 OpenProcess 就把死实例当活实例，GUI 开着期间锁永远解不开（tasklist/Get-CimInstance 都查不到 908，OpenProcess 却成功，三重证据）。
- **修复**（`_pid_alive`）：OpenProcess 成功后再 `GetExitCodeProcess`，==STILL_ACTIVE(0x103) 才算真活；退出码查不到宁可当活（不误杀）。实测僵尸 908→False、自身→True、0/-1→False。
- **验证**：py_compile 过；带真实僵尸锁重跑 `--auto`——「锁里的 PID 908 已不存在（上次崩溃残留），接管继续」→ 补完剩余频道：jandan_pic/fucku_idiot 推进、rvalue_daily 真无新消息（获取 0 条，非失败）、acgdaily +18（25 中 7 张 md5 重复跳过），退出锁自动清，9 频道 next_pull=12-09。
- **教训**：「锁卡死」排查入口=锁里 PID 是否真存在（tasklist）+ 父进程是否持句柄；判活必须过退出码。

## 2026-12-08 GUI 扫码登录按钮（替换「打开面板」）+ tdl 下载器三修：网络失败即跳过+2h 双冷却+实例锁竞态

- **需求**（用户）：① 「exe工具里加一个按钮」——扫码登录入口常驻化，移除「打开面板」；② 下载失败「出现这种直接跳过这个群」+「2小时内已经下载成功过的群自动直接跳过，不重复去探测」；③ jandan_pic「好像不更新了，我记得我已经退了？」——查证非死群（最后新图 12-07 15:05，未到 3 天停更线；公开频道退群后 tdl 仍可拉公开历史，故仍在探测，当天导出就成功了），用户拍板保留。
- **改动①**（tools/gui.py）：「📊 打开面板」→「📱 扫码登录」（`bot_panel_btn`→`bot_login_btn`、`_do_bot_panel`→`_do_bot_login`、常量 `QQBOT_STATUS_BAT`→`QQBOT_LOGIN_PS1`），tooltip/_bot_action 置灰组同步。拉起改为 `powershell -NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File qqbot\login_window.ps1` + CREATE_NO_WINDOW——不出黑控制台直接出 WinForms 二维码窗口（-STA 为 WinForms 必需）；不等待不查退出码，登录窗口自处理全部异常场景（NapCat 未起会提示等看门狗），成功绿字后自动关闭。面板入口未消失：qqbot 仓库 `机器人状态.bat` 仍在。
- **改动②**（tools/tdl_downloader/tdl_downloader_v2.py）：网络失败不再原地退避重试（原路径=tdl 内部 5 连击+退避 94s+重试 1 次，太磨人）——非卡死失败立即跳过本频道转下一个，记 `fail_until=now+2h`；成功路径（`mark_pulled`）记 `last_ok_ts`；`due_channels` 加双冷却闸：2h 内成功过哪怕调度到期也不探测、失败冷却未到期不探测（无记录/脏数据放行，`--all-now` 手动补拉全绕过），返回值改 `(due, cooled)`，调度输出分「未到期/冷却」两行注明原因。`NETWORK_BACKOFF_*` 常量删除，代之 `FAIL/SUCCESS_COOLDOWN_HOURS=2`。水位不推进的 fail-safe 兜底不变。
- **改动③**：实例锁竞态修复——原「exists→读 pid→覆写」同秒双开双双通过（实录：venv/系统 python 两实例并存各跑一轮，同批频道被两边同时导出探测），改 O_EXCL `open('x')` 原子建锁；失败方按 pid 存活区分「活实例退出 / 崩溃残留接管（unlink 后重建，重建失败按活实例退出）」。
- **验证**：py_compile 过；冒烟 20/20——冷却闸 10 形态（成功冷却中/已过、失败冷却中/已过、未到期、脏数据放行、新频道、ok_ts 脏+fail_until 有效、ok_ts 压过已过期 fail_until、force_all 绕过）+ `mark_pulled` 记账（含「成功闸被 next_pull=明天遮蔽，须到期日拨回今天才接手」的兜底形态）+ 锁 6 断言（活锁秒拒、崩溃残留接管、双线程竞态恰一胜）；PyInstaller 6.21 按 spec 重打包 `dist\木偶鱼工具.exe` 成功（旧实例已关，直接覆盖）。
- **生效**：GUI 改动随新 exe——重开工具即用；下载器改动下次 TG下载 启动生效（锁文件残留 PID 908 已死，新代码首跑走「崩溃残留接管」路径，可当实战验证）。
- **注意**：网络失败即跳过+2h 冷却 = 节点抖动一次该频道 2h 不再试（时效换清净，用户拍板；不合意恢复原 NETWORK_BACKOFF 方案即可）。未提交。

## 2026-12-07 tdl 下载器两修：停滞阈值 90→240s（跨 DC 建连税误判）+ 单实例锁（多实例互踩被误判成节点抖动）

- **现象**（用户）：wtmsd 每轮都卡 `[文件停滞] 90秒无新文件…(1/2)`，进度每轮只前进 1~2 张；随后 GUI 轮又报「网络退避…节点抖动」「json 缺失」。
- **根因 1（停滞误报）**：单图探针实测 wtmsd（跨 DC）每张「~65s 代理建连 + 5.4s 下载」，`.tmp` 建连期恒 0 字节——90s 判定恰好踩在正常节奏上。近 DC 频道（xinjingdaily/jandan_pic）无此税，一切正常。
- **根因 2（互踩误判网络）**：当天 4 个 v2 实例并存（GUI 定时+手动+我调试用的后台 E2E）。v2 启动即 `taskkill /IM tdl.exe` + 删 export json（:1416/:1423），每轮导出前还有 ~1 分钟 filtered.json 空窗（:751）——互杀的失败全被「网络退避」分支（判据=非卡死失败）误报成节点抖动；`cannot find the file specified` 是铁证（网络问题删不了本地文件）。
- **修复**（tools/tdl_downloader/tdl_downloader_v2.py）：① `DOWNLOAD_STALL_TIMEOUT` 90→240（毒文件 2 击识别 8 分钟，无人值守可接受；降速参数是防封号设计未动）；② 单实例锁 `cache/downloader.lock`（写 PID，`_pid_alive` 用 ctypes OpenProcess；活实例→打印 `[实例锁]` 秒退 exit 0 不算失败；死 PID 接管；atexit 按内容核对后清理）。只锁下载流程，--login 不设（低频手动）。
- **验证**：py_compile 过；锁逻辑 6 断言 + 子进程级（活锁时 --auto 秒退、不碰 tdl）全过；单实例 E2E 真跑全绿——wtmsd 27 张（含一次 240s 真·慢文件 (1/2) 自愈）、fucku_idiot/rvalue_daily/acgdaily +1/+1/+27，9 频道全部记进度 next_pull=12-08，锁退出自动清。遗留：GUI 那轮旧代码（无锁）的 wtmsd tdl 被 E2E 启动清理杀了，属过渡期一次性；下轮起锁生效。
- **注意**：`--auto` 全链路现在跑 wtmsd+小频道约 20 分钟（每张 ~75s 建连税是防封号代价）；GUI 定时链与手动重跑并存安全（后来者跳过）。

## 2026-11-24 uploader 适配云端 pHash 门拒绝——近重复被误当故障（重试 3 次 + 刷 ERROR + 留孤儿）

- **现象**（用户贴日志「失败报错好多」）：一张图刷出 `云函数调用失败 ×3` + `数据库写入失败 ×1`，文件留在盘上、不记缓存。其余均为正常：`[pHash门] 近重复…隔离不上传` 是本地门 WARNING；tdl `retry limit` 是节点抖动，退避后自愈。
- **根因**：11-22 云端 pHash 门的拒绝是 `{success:false, duplicate:true, msg:'近重复图已拦截…'}`，`uploader.py` 只认旧关键词「已存在/永久拒绝」→ `write_to_database` 当瞬时故障重试 3 次、`upload_image` 落 failed 分支。每重跑一轮：再传一份 COS → 被拒 → 多一个孤儿对象。当时 E2E 只走了 SCF 直调，没覆盖调用方对返回值的处理。
- **为什么本地门没先拦**：库内那张（md5 e988848b…）不在本机 md5 缓存 = QQ 收图管道先入库，本地指纹库按设计看不到，云端门拦它是预期效果。
- **改动**（tools/uploader/uploader.py，仅此一文件）：① `write_to_database` 识别结构化 `duplicate:true` → 立即返回不重试、不打 ERROR；② `upload_image` 新增 cloud_dup 分支并入服务端拒绝处理：清 COS 孤儿 + md5 记缓存，文件走 `_quarantine` 进隔离区（与本地门同语义可回捞；旧「已存在」分支仍是删文件），计「重复」桶（summary 格式未动）。日志 `[pHash门] 云端近重复，隔离不上传` WARNING，不命中 GUI 标红正则。
- **验证**：py_compile 过；离线假客户端 22/22（云端近重复=1 次调用/零 ERROR/孤儿清/缓存落盘/进隔离区；下轮同图被本地缓存拦且不触云；瞬时故障仍重试；「已存在」行为不变；真故障仍 failed）。
- **遗留**：13:11 那轮已留下 1 个 COS 孤儿对象（修复只管以后的），`Downloads\tdl\…184511_…545.jpg` 还在盘上，下轮跑自动隔离。未提交。

## 2026-11-22 云端 pHash 近重复门——QQ 收图管道重复拦截补位

- **需求**（用户）：审核面板 8 张待审 4 张明显重复。诊断实锤：全部 `uploaderOpenid=auto-uploaded`（QQ 收图 → autoUpload），该管道只有 md5 门（字节级）；pHash+OCR 门只在本地 tools/uploader（煎蛋/tdl 路径）。实测（全量下载两两比对）：截图重截图对 pHash dist=2、异图 ≥22——pHash 门若在云端必拦。
- **实现**（cloudfunctions/autoUpload）：① 新增 `phash.js`——纯 JS pHash（jpeg-js 解码 → 灰度 → 32x32 Lanczos3 下采样（Pillow 下采样核拉伸语义）→ 非归一 2D DCT-II（scipy fftpack 语义）→ 8x8 低频 vs 中值 → 64bit hex），**与 Python imagehash 逐位对齐**（10 张实测：每张与 imagehash 仅差 0~3 位，两两距离矩阵一致）；② `index.js` addImage 在 md5 查重后落库前：cloud.downloadFile 取图 → 算 phash → 查近 7 天 `phash` 存在的记录（field 投影，limit 1000）→ 最小 hamming dist ≤8（`PHASH_THRESHOLD` 常量，与本地门同值）拒绝 `duplicate:true`，通过则 phash 随记录落库；GIF/坏图/下载失败 fail-open 放行不落 phash；③ 依赖 jpeg-js ^0.4.4（package.json + 本地 node_modules 已装，部署须含依赖或云端安装）。
- **调试踩坑**：首版 hamming 用 `parseInt` 解析 16 位 hex——64bit 超 Number 安全整数（2^53）精度截断，距离全错（10 张全挤在 7-14）；换 BigInt 修复后与 Python 逐对一致（重复对 0、异图 22-42）。中值比较 >median 恒 32/64 是数学必然，不是 bug。
- **门语义**：与本地门独立二层——云门比云库（QQ+本地全部入图），本地门比本地缓存；互不混读。存量图不回填 phash（对比范围=门上线后新入图），随月清理自然滚出。阈值/窗口是 index.js 常量，改后重传本函数即生效（KISS 不进 config 中心）。
- **验证**：node --check 两文件通过；仿真门判定（库含 6e318b99，重截图版 904fc5c6 → dist=0 拦截；全新图 e48e93cc → dist=26 放行）。**已部署+E2E 通过**（见下）。
- **部署（tools/deploy_function.py 新工具，SCF API 全自动）**：打包目录含 node_modules（20.5MB）→ **ZipFile base64 直传**（COS 中转通道被 CloudBase assume role 卡死：`get baseCodeCosInfo tmp token failed`）→ UpdateFunctionCode → 轮询 Active（~16s）→ **restore_config 恢复配置**。三坑实录：① `UpdateFunctionCode 会清空环境变量并重置 Timeout=3s/Memory=256`——首次部署后鉴权全拒（ADMIN_OPENIDS 丢失），脚本已固化部署后自动恢复 ENV_ID/ADMIN_OPENIDS/Timeout=30/Memory=512；② wx-server-sdk 服务端 `downloadFile({fileID})` 返回 `{statusCode:200, fileContent}`——`{fileList}` 是小程序端签名（报 parameter.fileID undefined），返回字段也不是 contents/status；③ 失败原因靠返回值 `phashDebug` 字段带出（云开发函数日志不在 SCF GetFunctionLogs 体系里）。
- **E2E**（SCF Invoke 直调真实链路）：变体 A（PIL q88 重编码）→ 放行落库 phash=8b85d47a…；变体 B（q80+2px 裁切，md5 全新）→ `duplicate:true 近重复图已拦截（感知距离 0）`；md5 门、pHash 门均实测生效；测试记录/COS 全清理。

## 2026-11-20 admin 令牌弹窗改按需——登录零打扰，严格模式才补填

- **需求**（用户）：admin.html 每次登录都弹「Web 后台令牌」prompt，迁移模式下纯属骚扰，「不要弹了」。
- **改动**（admin/admin.html）：① `ensureAdminToken()` 删登录时 prompt，改纯静默读 localStorage（两处无意义调用点一并删除）；② `callFunction` 包装器改 async——云端返回 `noPermission:true`（严格模式令牌缺失/错误，admin/index.js:34 的统一拒绝标记）时才 prompt 补填一次并自动重试，`tokenAsked` 内存标记防并发重复弹；迁移模式（未设 webAdminToken）全程无感。
- **测试抓到真 bug**：首版 `Object.assign({adminToken:新值}, opts.data)` 会被重试时旧合并对象里的空令牌覆盖（source 覆盖 target），重试仍带空串——已修为 `assign({}, opts.data, {adminToken})` 令牌置末位必胜。
- **验证**：从 admin.html 逐字抽出包装器代码在 node 沙箱跑 4 场景全过（迁移不弹/严格缺失弹1次补填重试成功/取消不重试/已存令牌静默）；整页 JS node --check 通过。IAB webview 禁 localhost localStorage 渲染不了本地页，浏览器级冒烟留给用户 F5 实测。
- **注意**：验证时发现 9000 静态服务已被关掉（PID 17444 死），下次使用需在 admin/ 目录重起 `python -m http.server 9000`。

## 2026-11-18 OCR 文案门 + pHash 观测审计——「同梗换底图」的重复终于有门管了

- **需求**（用户）：内容重复仍高——pHash 只看画面，同文案换底图它看不见（用户提议「检测图片前10-20个字」）；且 pHash 判断是黑盒，「无法判断重复度判断是否准确」。方案 plan 已批：RapidOCR 引擎、文案窗口 7 天；遵守 11-12 拍板不碰方案 B/C。
- **改动**（tools/uploader 三件）：
  1. `uploader.py` 文本门（镜像 pHash 门模式，插在画面门后、压缩前）：RapidOCR 懒加载单例提文字 → 归一化（去空白标点 lower）→ 前 16 字为前缀指纹（key=md5，text 截 200 字）；命中判据 = 前缀相等 **且** difflib 全文相似度 ≥0.6（连载同前缀不同正文不误伤）→ 隔离区（与画面门同区）→ 折进「重复」桶（summary 格式逐字未动，GUI 正则依赖）；窗口 168h；fail-open 三态（依赖缺失 WARNING-once / 无文字静默 / 识别失败静默），绝不因门断粮。顺手修存量真值陷阱：phash_gate 返 'skipped' 时旧代码 `if gate: return 'duplicate'` 会把跳过误折成重复，现在两道门统一 `gate == 'skipped'` 分流。
  2. 观测性：pHash 放行时 INFO 记最近距离（`_phash_match` 改为恒返最近邻+是否≤阈值）；文本门放行记文案前 20 字；summary 后新增 `[去重门] ...` 观测行（无 ✓ 前缀/不含 summary 关键词，GUI 正则验证不匹配）。
  3. `dedup_audit.py`（新，命令行读缓存不重算指纹）：pHash 两两距离直方图（7-8 命中带 / 9-12 擦边带）+ 最相似 top 对、文案前缀碰撞对 + OCR 覆盖率、近 7 天门健康（命中/放行/fail-open 计数，跳过多=用错 python 预警）。
- **requirements**：+`rapidocr-onnxruntime==1.4.4`（连带 onnxruntime 1.32.0 + opencv 5.1.0；装后验证 imagehash 仍正常，numpy 2.4.3 共存无损）。
- **验证**：py_compile 过；离线冒烟 13/13（同文案异底图 dist=12 被文本门拦+隔离落位/无文字放行计 skip/连载相似度<0.6 放行/summary 格式守护/观测行不进 GUI 正则/两缓存落盘重载一致/fail-open 路径）；audit 工具 fixture 验证（修了 hamming 忘 bit_count、直方图条形无缩放两个 bug）；**真实缓存首跑**：1207 条指纹、擦边带 17 对（多对为同频道连续序号文件，疑似同图重压缩/系列，阈值 8 放行）、门健康显示 pHash 7 天隔离 338 次、fail-open 1 次（11-12 系统 python 补拉那次）。
- **给用户的校准路径**：跑 `dedup_audit.py` 开图比对擦边带 17 对——确认真重复则把 `PHASH_THRESHOLD` 提到 10~12（一行常量）；文案门要等 GUI 下批跑积累 text_cache 后再看碰撞段。
- **注意**：手动跑 uploader 必须用 .venv python（系统 python 缺 imagehash+rapidocr，两道门都 fail-open 静默放行——audit 第 4 段就是干这个预警的）。

## 2026-11-16（6）KISS 死重清理：setRole 别名/死指标/死分支/信用分字段，四处减法

- **背景**：用户以 DRY/KISS 质询重构意义，达成共识：落地已修的（部署）、削掉死重、没场景不铺抽象。本条是「削死重」的落地。
- **四处减法**：
  1. 删 admin `setRole` 兼容别名——全仓库无调用方（web 用 setUser，小程序不用）。
  2. getStats 的 `rejected` 改口径——原统计 status=2 数量（该状态废弃恒为 0，纯误导），现出自 reviews 流水的人工拒绝数；顺带删掉冗余的 reviewApproved/reviewRejected 键（GUI 只消费 `pending`，已确认 gui.py:489 解析方式，兼容无虞）。stats 现为 `{pending, approved, rejected, approveRate}` 四键。
  3. autoCleanup 删 status=2 死分支——该状态恒为空，原第一段查询每次白跑；现直接按 createTime 倒序清待审池。返回字段删 deletedFromRejected。
  4. 删 creditScore 字段——写了默认值但零读取方。rejectCount 保留（拒绝流水真实在写）。auth.js upsertUser 默认档注释标明「信用规则等真实滥用场景」。
- **改动文件**：admin/index.js、common/auth.js（+12 lib 重同步）、autoCleanup/index.js、admin/admin.html（用户 tab 删信用分输入列）、CLAUDE.md（autoCleanup/users 字段两行）。
- **验证**：node --check 全过；grep 确认 creditScore/setRole/deletedFromRejected 零残留；gui.py 只读 pending 键已核实。
- **遗留的结构性 DRY 债（挂账不动）**：admin.html 直读 db 与云函数双通道——等「收紧云数据库权限」或「大改 admin.html」时收口到云函数单口，现在不做（触发条件纪律）。

## 2026-11-16（5）修正：令牌从「门槛」降级为「升级开关」——迁移期 fail-soft，部署不再有顺序陷阱

- **起因**（用户实测 GUI 报 `WARN 待审核数查询失败: 缺少 web_admin_token 配置`）：P1 把 fail-safe 收成了 fail-fast——cloud_stats 强制要求 config.json 新键、autoUpload/uploadFile 令牌未配置即拒绝，把「重构」变成了「不完成多步 bootstrap 一切停摆」。用户点破：**搞复杂了**。
- **修正设计**：令牌 = 升级开关，不是门槛。
  - `auth.authorize()`：webAdminToken **已配置**=严格模式（只认令牌，旧 openid 白名单通道自动关闭）；**未配置**=迁移模式（web/SCF 退回旧 developer 白名单通道，与 P1 前行为一致）；小程序 OPENID 角色通道两种模式下都照常。
  - `authUploader()`（autoUpload）同构：uploaderToken 未配置时退 `adminOpenid` 旧白名单。
  - uploader.py 两个 SCF payload 补 `adminOpenid: developer_openid`（迁移通道身份）；cloud_stats.py 删掉 fail-fast 前置检查，adminToken 空也照发（云端自选通道）。
  - admin.html 登录提示改「尚未设置可留空跳过」。
- **效果**：**部署云函数零前置**——GUI 计数/上传管道/web 后台在令牌未设时照旧工作（本次 WARN 场景无需改任何本地配置即恢复）；令牌随时在后台「系统配置」tab 设置，设完自动切严格模式。原「部署清单」从 7 步缩到 3 步（上传函数/触发器/按需建集合）。
- **改动文件**：common/auth.js + 12 函数 lib/（重同步）、autoUpload/index.js、tools/uploader/uploader.py、tools/cloud_stats.py、admin/admin.html、CLAUDE.md、README.md。
- **验证**：独立进程三组矩阵 10 项断言全过——迁移（白名单✓/伪造拒✓/小程序dev✓/user乱入拒✓/uploader白名单✓）、严格（正确令牌✓/错误令牌拒+旧通道关✓/小程序dev不受影响✓）、严格uploader（对✓/错✗）。JS 语法/py_compile 全过。**踩坑记录**：config.js 的模块级 TTL 缓存会让同进程多场景测试互相污染——测配置相关逻辑必须分进程或 invalidateCache。
- **安全语义说明（诚实账）**：迁移模式下 web/SCF 通道存在与 P1 前相同的「伪造白名单 openid」口子（攻击者需知道管理员 openid 串才能利用）；令牌一设即闭。用户单 owner 场景下接受此基线。

## 2026-11-16（4）P3 组织层设计稿 + 收尾：文档/约定全部落盘（概念成型重构代码侧完结）

- **做了什么**：
  - `docs/collections-design.md`（新）：组织层仅设计不实施——collections 表 schema、images.collId（可空零迁移）、getRandomImage collId 接口、status=3 滴灌池演化路径（第二步：出现第二个按用途取图场景才收编）、qqbot 统一分发口草案、明确不做清单（标签系统/一图多合集/存量回溯）。
  - `CLAUDE.md`（=AGENTS.md 符号链接）关键约定重写：公共模块机制（sync 纪律）、配置中心、角色与鉴权、审核工作流、令牌 bootstrap 部署顺序（顺序敏感）、字段表扩为 4 集合。
  - `README.md`：部署步骤重排（建集合→设令牌→部署→触发器→同步角色）；鉴权模型与配置中心一段说明；env 白名单行改为「兜底」语义。
- **验证**：文档类改动无需运行验证；与代码一致性由前三条 P0-P2 记录背书。
- **四阶段总览（本日）**：P0 配置中心 be88119 / P1 角色层+鉴权收口 461bfc4 / P2 审核工作流 e120e00 / P3+收尾 本条。四层概念——人（users+auth）、配置（config+DEFAULTS）、流程（reviews）、组织（设计占位）——全部成型。
- **下一步（全部是部署侧，无代码）**：①控制台建 config+reviews 集合、设两枚令牌；②tools/uploader/config.json 补 token 键；③DevTools 逐个上传 12 个函数 + admin.html 部署/本地起服务；④后台「从环境变量同步角色」；⑤按 WORKLOG 各条「下一步」清单做权限矩阵/伪造拒绝/拒绝带理由/改参数生效四组云端验证；⑥验证全过后再归档本轮。

## 2026-11-16（3）P2 审核工作流层——reviews 集合落地，拒绝历史有了落点（概念成型第三阶段）

- **做了什么**：
  - 新集合 `reviews`：`{imageId, md5, uploaderOpenid, action: approve|reject|forward, reviewerOpenid, channel: web|miniprogram, reason, createTime}`——谁拒的/为什么/何时终于有地方挂。
  - 写入点两个：`admin.review`（通过/转发/拒绝，拒绝时同款 md5 黑名单逻辑不变）+ `deleteImages.addToBlacklist`（action=reject，理由可空，channel 按 OPENID 有无自动判 web/小程序）。**md5_blacklist 行为完全不变**（内容指纹轴），users.rejectCount `_.inc(1)`（人的信用轴，auto-uploader 管道批次不算人头）——两轴并存。
  - admin 新 action：`listReviews`（20 条/页倒序分页）；getStats 扩展 `reviewApproved/reviewRejected/approveRate`（过审率出自 reviews 人工口径，无记录=null；cloud_stats.py 透传多余键无害，GUI 兼容）。
  - admin.html：拒绝时 prompt 理由（可空）；新增「审核记录」tab（分页流水：时间/动作徽章/理由/图短id/审核人+渠道）。
  - pages/admin/admin.js：拒绝前 `wx.showModal editable` 收可选理由（低版本基础库 fail-open 直接拒）。
- **改动文件**：cloudfunctions/admin/index.js、cloudfunctions/deleteImages/index.js、admin/admin.html、pages/admin/admin.js。
- **验证**（本地，云端部署待做）：admin/deleteImages/pages-admin `node --check` 过；admin.html 内联脚本解析过；lib 36 文件同步一致（本阶段 common 无改动）。
- **部署注意**：需在控制台建 **reviews** 集合（权限默认「仅创建者可读写」即可——云函数侧写，web 后台只经 listReviews 云函数读）；写 reviews 用 `.catch` 吞错（集合未建时审核主流程不受影响，只丢流水，日志 [REVIEW][WARN]）。
- **下一步**：部署后拒绝一张图验证 reviews 落记录 + rejectCount+1；继续 P3 组织层设计文档。

## 2026-11-16（2）P1 角色层落地——users 治理面 + 鉴权收口 + 修 openid 伪造漏洞（概念成型第二阶段）

- **做了什么**：
  - 新建 `common/auth.js`（角色与鉴权唯一模块）：角色 developer>creator>user；解析链 = users.role 优先 → env 白名单兜底（ADMIN_OPENIDS 语义即 developer，兼容期保留，缺省空=拒绝）→ user；`authorize()` 统一入口（令牌通道视为 developer，或 wx OPENID 角色通道）；`upsertUser()` 建档默认 creditScore=100/rejectCount=0。
  - **身份收口（修真漏洞）**：`event.adminOpenid || OPENID` 伪造口子全清——wx 调用只信服务端 OPENID；web/SCF 工具走共享令牌（config.webAdminToken → admin/deleteImages/uploadFile；config.uploaderToken → autoUpload；空=通道关，fail-safe）；adminOpenid 降级为纯记录用身份串。
  - **5 函数去重**：addImage/admin/deleteImages/monthlyCleanup/weeklyGroupCleanup 的本地白名单拷贝全删，换 auth 模块；清理函数 timer/dryRun 豁免语义不变。
  - **无鉴权函数加固**：autoUpload 仅 uploaderToken 通道；uploadFile 走 authorize；laughImage 必须有服务端 OPENID。
  - admin 新 action：`syncEnvRoles`（env→users 种子，upsert 只刷 role 防漂移）、`listUsers`、`setUser`（role/creditScore/remark）；`setRole` 保留为兼容别名。
  - admin.html：callFunction 统一注入 adminToken（monkey-patch，一处改全生效）；登录时 prompt 引导输令牌一次存 localStorage；新增「用户角色」tab（列表/改角色/信用分/备注/建档/从环境同步）。
  - tools 同步：uploader.py 两个 SCF 调用加 `uploaderToken`（config 新键 uploader_token）；cloud_stats.py 改走 `adminToken`（config 新键 web_admin_token，缺失直接报错引导）。
- **改动文件**：common/auth.js（新）、12 函数 lib/（重同步，含 auth.js）、admin/addImage/deleteImages/monthlyCleanup/weeklyGroupCleanup/autoUpload/uploadFile/laughImage index.js、admin/admin.html、tools/uploader/uploader.py + config.example.json、tools/cloud_stats.py。
- **验证**（本地，云端部署待做）：12 函数 `node --check` 过；admin.html 内联脚本解析过；uploader/cloud_stats py_compile 过；auth.js mock 九场景过（users 优先/env 兜底/未命中 user/集合缺失 fail-open 落 env/令牌匹配/不匹配/未配置拒绝/authorize 三路）。
- **部署顺序（重要，防锁死）**：①先在云开发控制台→数据库建 config 文档 `{_id:"webAdminToken", value:"自定义串"}`（bootstrap 通道，web 后台要靠它登录）和 `{_id:"uploaderToken", value:"另一自定义串"}`；②tools/uploader/config.json 补 `uploader_token`/`web_admin_token` 两键（同值）；③再部署全部 12 个引用 lib 的云函数；④web 后台登录时 prompt 输 webAdminToken。**令牌未设就部署 autoUpload/cloud_stats = 上传管道与 GUI 计数被拒（fail-safe），属预期**。
- **下一步**：部署后验证权限矩阵（developer/creator/user × 函数）；伪造 adminOpenid 旧调用应被拒；继续 P2 审核工作流层。

## 2026-11-16 P0 配置中心落地——运行参数唯一命名源（概念成型重构第一阶段）

- **背景**：四层概念成型重构（角色/配置/审核流/组织）plan 已批。P0 先铺公共层骨架 + 配置单源。组织层只出设计文档、鉴权做全套加固为 plan 默认范围。
- **做了什么**：
  - 新建 `cloudfunctions/common/`（唯一源）：`config.js`（DEFAULTS 字典 + getAllConfig/getConfig + 实例级 60s TTL 缓存 + invalidateCache；config 集合只存 override，doc._id=配置键；集合不存在 fail-open 落默认）、`constants.js`（STATUS 枚举 0/1/2/3 + COLLECTIONS 名）。
  - 新建 `tools/sync_common.js`：复制式公共模块同步（common/ → 各函数 lib/，零 npm file: 魔法，任何部署路径可靠；lib/ 副本提交进 git）。
  - `admin` 云函数新增 action：`listConfig`（生效值+默认/覆盖来源标记+token 掩码）、`setConfig`（键白名单校验+类型对齐+失效缓存）、`resetConfig`（删 override 还原默认）。
  - 7 个消费函数接入配置：getRandomImage（imageWindowDays/randomMaxCount）、autoCleanup（imageCapacity/cleanupBatch）、laughImage（laughWeightCap）、likeImage/dislikeImage（每日限+踩图扣权重）、addImage（dailyUploadLimit）、monthlyCleanup（keepMonths 改为传参）；admin pageSize 同步接入。散落的 status 魔法数换 STATUS 枚举。
  - `admin/admin.html` 新增「系统配置」tab（列表/改值/还原默认，令牌不回显）。
  - cron 触发器仍留各 package.json（基础设施层，运行时改不了）。
- **改动文件**：cloudfunctions/common/*（新）、tools/sync_common.js（新）、12 个云函数 lib/ 副本（新，构建产物入库）、8 个 index.js（getRandomImage/autoCleanup/laughImage/likeImage/dislikeImage/addImage/monthlyCleanup/admin）、admin/admin.html。
- **验证**（本地，云端部署待做）：12 函数 sync 全部成功；全部改动 JS `node --check` 过；config.js mock 三场景过（override 解析/默认回退/集合缺失 fail-open + TTL 缓存命中）；admin.html 内联脚本提取后 `node --check` 过。
- **下一步**：①用户 DevTools 逐个「上传并部署：云端安装依赖」8 个改动函数（lib/ 已就位）；②控制台建 `config` 集合（权限**仅创建者可读写**，含令牌勿设所有人可读）；③后台改 imageWindowDays=1 验证生效后还原；④继续 P1 角色层。

## 2026-11-12（补3）煎蛋爬虫断系统代理劫持——节点抖动不再陪葬国内直连流量

- **现象**（用户贴 13:56-14:05 日志）：`JANDAN_BACKOFF ProxyError('Unable to connect to proxy', RemoteDisconnected)` + 一次 SSLError(SSLEOF)；其间 IMG_SKIP 无效资源若干（无害，既有档案）。
- **根因**：`requests.Session()` 默认 trust_env=True → 经 urllib.getproxies() 读 Windows 注册表系统代理（当时 ON→17891）。煎蛋与图床全是国内站，流量却被劫进 VPN 隧道——节点一抖整个爬虫陪葬。与 qq_collector（qqbot b34123a）、httpx（mouyu uploader/downloader）同一类病，本仓库最后一个未设防的出网点。
- **修复**（`tools/jandan/jandan_scraper.py:191` 区）：`self.sess.trust_env = False`——煎蛋全链路国内直连。
- **验证**：py_compile 过；live 验证 ①`getproxies()` 此刻确实返回 17891（劫持坐实）②trust_env=False 直连拉取日志中的失败 URL 畅通（返回 404/HTML——该图图床侧真失效，IMG_SKIP 判级正确，非网络故障）。
- **注意**：JANDAN_BACKOFF 退避自愈一直在正常工作（无 BREAKER＝未被限流）；现有 memory 档案 `proxy-stuck-boot-breaks-python-http` 已覆盖此类病的通用机理。

## 2026-11-12（补）uploader 加 pHash 近重复门——相似度去重收口到唯一进库口

- **需求**：用户「在原来 md5 的基础上加图片相似度比对去重」。现状盘点：相似度门只有 tdl 链路有，QQ/煎蛋/手动投稿全靠字节级 md5。选定方案 A：所有来源都过 uploader 这一个口，在进库前拦（方案 B 存量扫描 / C 云端 phash 字段改造，另行立项不做）。
- **改动**（`tools/uploader/uploader.py` 单文件 + requirements）：①常量 `PHASH_THRESHOLD=8`（同 downloader）、`PHASH_WINDOW_HOURS=72`（比 downloader 48h 稍宽——进库前最后一道门，覆盖跨来源流行期）、独立缓存 `cache/phash_cache.json`（两进程并发不写冲突）、隔离区 `Downloads\upload_duplicates`（在全部 watch 根之外，os.walk 不会捞回）；②自包含函数组（载入裁剪/落盘/算指纹/最近距离匹配/门），实现参照 tdl_downloader_v2.py 验证过的模式；③挂钩 `upload_image()`：本地+服务端 md5 双查重之后、压缩上传之前，命中→隔离+计入 duplicate；④fail-open：指纹算不出（依赖缺失/解码失败）放行直传，绝不因门断粮；⑤批末落盘。
- **GUI 兼容（硬约束）**：summary 行 `共 X 张: ...` 与 `✓` 前缀格式逐字未动——gui.py:80-86 正则解析 stdout；pHash 隔离折进「重复」计数，明细走 `[pHash门]` 前缀日志（WARNING 级，文件+控制台都有）。改 uploader 脚本无需重打包 exe。
- **验证**：py_compile 过；.venv python 离线冒烟 8 项全过（新图入库/近重复隔离含来源归因/无关图放行/落盘重载一致/72h 过期裁剪/fail-open/隔离区在 watch 根外/summary 格式守护）。踩坑：合成图太素（纯渐变）pHash 距离 30 误判不相似，换结构化合成图（形状+噪声点）距离 0——合成图做 pHash 测试必须带高频纹理。
- **效果**：跨来源（QQ↔tdl↔煎蛋互转）重压缩同梗图在进库前被拦进 `Downloads\upload_duplicates`（不删可回捞）；**用户拍板（2026-11-12）：历史重复不管，只管最近上传的重复就够——方案 B（存量扫描）/C（云端 phash 比对）明确不做，勿再提议**。

## 2026-11-12 acgdaily 抖动失败当场补拉 + 网络退避重试 + tasklist GBK 崩溃修复

- **现场**：GUI 下载轮 acgdaily 失败（`retry limit reached`＝代理节点抖动，memory 有档案），当场诊断代理链路健康（TG 走 17891 代理 302/1.05s）后用 `--auto` 补拉成功（+18 张，水位推进 60569）。
- **顺手撞出存量 bug**：`check_shared_key_clients` 的 `tasklist` 调用 `text=True` 无显式编码——GUI 的 .venv 走 GBK 默认从没炸过，UTF-8 模式环境（如 ZCode shell）下 GBK 输出炸读线程 → `out=None` → `.lower()` AttributeError，**拉取开始前就崩**。修：显式 `encoding="utf-8", errors="replace"`（只搜 ASCII 的 Telegram.exe，无损）。
- **网络退避重试**（用户「波动频繁，能当场维护嘛」的固化）：dl 非卡死的普通失败＝节点抖动，原地退避 60~150s 重试一次（`NETWORK_BACKOFF_ROUNDS=1`，`[网络退避]` 固定关键词）；重试用尽才放弃本批——水位不推进、下轮自动重试，fail-safe 兜底不变。与坏文件剔除（.tmp 卡死）语义分离：坏文件重试无意义，网络抖动重试有意义。持续性断网最坏每频道 +2.5min。
- **验证**：py_compile 过；冒烟 4 项过（抖动→退避重试成功且水位推进/持续失败→退避后放弃且水位不动/正常路径零退避开销/check_shared_key_clients 冒烟）。补拉实测过（18 张落地）。
- **注意**：补拉是 ZCode shell 的系统 python 跑的，没装 imagehash → 4 张图 pHash 门被跳过（仅 MD5 去重生效）。GUI 正常用 VENV_PYTHON 跑不受影响；这 4 张若有漏网近重复，量级可忽略。

## 2026-11-11（补2）时效门槛：只下最近 3 天，不无限回溯（用户决策）

- **用户决策**：不需要无限往上拉图，只下载最近三天内的，设门槛。
- **改动**（`tdl_downloader_v2.py`，单文件）：①`DOWNLOAD_MAX_AGE_DAYS=3`（与 CHANNEL_DEAD_DAYS 同值但语义独立：一个管「弃拉什么」一个管「判谁死」）；②`filter_and_download` 图片列表构建后加时效门槛——超龄图直接弃拉（固定关键词 `[时效门槛]`），增量/全量兜底两种模式都过这道门；③`_msg_ts()` 助手统一 date→unix 秒（脏数据返 0=当超龄弃）。
- **关键语义（防回退）**：①弃拉后水位取保留列表 max id——TG 消息 id 随时间单调递增，弃拉旧图 id 必小于保留图，水位自然越过它们（**有意丢弃**，非 11-06 式静默丢失）；②**整批超龄必须推进水位到导出 max id + mark_pulled 写到期日**，否则水位不动下轮重扫同一窗＝复发 11-10 死循环，同时记超龄 last_img_ts 让停更体检判它死群；③`last_img_ts` 改**单调 max 回填**——dl_ok/弃拉两分支整本替换 progress dict，若直接守卫写入会在「本批比已记录更旧」时抹掉旧值（冒烟实测抓到），回写倒退还会造成停更误报；④门槛在 sequential 滤漫/百分比截断/黑名单之前，pct cap 只在 3 天窗内继续生效，窗外积压概念消失。
- **验证**：py_compile 过；冒烟 6 路径全过（混合弃旧下新+水位 21/整批超龄弃拉推水位+到期日/无图原行为不变/弃拉分支单调不抹值/dl_ok 分支全量兜底旧批次不倒退/整批超龄联动判停更）。测试脚本自身踩了 `def D()` 遮蔽常量的坑，与产物无关。
- **注意**：新频道入池的兜底 200 从此最多只有 3 天历史（时效优先的自然结果）；连续漫画组被门槛截断时只留尾部，属 3 天边界 rare case 可接受。

## 2026-11-11（补）douban_read 移出 + 停更体检并入下载主流程（用户决策）

- **用户决策**：douban_read 移出 CHANNELS（停更 217 天死群）；不要独立复查工具，停更检查随每轮下载顺手做。
- **改动**（`tdl_downloader_v2.py`）：①CHANNELS 删 douban_read（9 频道）；②`CHANNEL_DEAD_DAYS=3`（口径=用户定义：3 天没图即死群）；③`filter_and_download` 进度落盘时记 `last_img_ts`＝本轮导出里最新图片消息时间戳（取 file_list 整批而非 filtered，截断/黑名单不影响「有新图」事实；dl_ok 与沉默两分支都记，零额外 tdl 流量）；④新增 `liveness_report()`：超阈值打 `[频道停更][WARN]`（固定关键词可 grep），仅提示不自动移出（频道清单变更由用户拍板）；⑤挂在主循环结束、「完成!」之前；`[调度]` 零到期早退轮不体检（无拉取无新数据）。
- **基线播种**：progress_cache 本地清 douban_read 残留 `{}`，并用今天 liveness 扫描结果给 9 频道播种 `last_img_ts`（均为 11-10/11 时间戳）——检查从今天起即连续，不等下轮拉取建基线。
- **验证**：py_compile 过；冒烟断言过（9 频道断言/停更判定/2 天不报/脏数据不报/无记录不报/全正常路径/图片消息 max date 语义含脏 date 容错）。
- **注意**：`last_img_ts` 语义＝「最后一次见到新图」，频道死掉后时间戳冻结，3 天后即报警；独立工具 `channel_liveness_check.py` 保留（手动全量体检/校准用）。

## 2026-11-11 频道活跃度体检工具——douban_read 实锤停更 217 天

- **背景**：用户问「TG 群 3 天没图=已停更，目前有这种情况吗」。本地无人记录各频道最后消息日期（progress_cache 只记水位/到期日，文件名无消息时间戳），需 TG 侧实证。
- **新工具**（`tools/tdl_downloader/channel_liveness_check.py`）：每频道 `tdl export -T last -i 5` 仅元数据——不下载文件、不动水位（progress_cache 原样），取最后一条消息日期判停更，默认阈值 3 天（`--days` 可调），频道间歇 20~40s 随机。
- **结论（2026-11-11 实测 10/10）**：9 个活跃（最后消息均在 24h 内，含图 5/5）；**douban_read 最后消息 2026-04-08（217 天前）＝死群**。双重印证：11-11 兜底 200 条 export 的最新消息同为 04-08。日志存 `cache/liveness_check_*.log`。
- **下一步（待用户拍板）**：把 douban_read 移出 CHANNELS（每日组下它每天白付一次 export 握手+流量指纹，零收益）；liveness 工具后续可挂 GUI 按钮或每周 cron 定期体检。
- **验证**：py_compile 过；10 频道全量实跑通过（acgdaily 一次 retry-limit 瞬断、自动重试成功，业务无感）。

## 2026-11-11 全量收录：10 频道全每日组+取消错峰（用户决策）

- **用户决策**：梗图 10 个频道一起收录、不错峰——时效性完全优先，接受单日大 burst。
- **改动**（b0465a8）：①`CHANNEL_PULL_DAILY = set(CHANNELS.keys())`（全 10 个每日，随机组机制保留当前为空）；②progress_cache 清全部 next_pull 种子 → 10 频道全到期，下次 GUI 点下载立即全量收录（新 4 频道各兜底 200 + 老频道日增量 + woshadiao 等积压，单日约 800-1000 张，70% 排水后续轮自然消化）。
- **验证**：py_compile 过；due=10/10 断言过。
- **纪律提醒（已多次告知，用户已知）**：新号（收件箱预污染）单日 800-1000 张 burst 是风控敏感动作，若号出事按既定流程换号，水位无损。

## 2026-11-05 时效性优先——0.7 系数+梗图频道升每日组

- **用户决策**：梗图有时效性，收取率>节奏伪装——原「先观察」改「立即调参」。
- **改动**（5925141）：①`DOWNLOAD_CAP_PCT` 0.5→0.7——均衡积压=日增/(1-p)，延迟≈1/(1-p) 轮：0.5 时 2 轮 → 0.7 时 ~1.4 轮，代价是积压尖峰时单轮 burst 大一点；②每日组 2→6 个：+jandan_pic/fucku_idiot/rvalue_daily/acgdaily（梗图日更日拉），douban_read 非时效性留随机组（现 4 个随机：woshadiao/shadiao_refuse/xinjingdaily_reject/douban_read）。
- **延迟现状**：日更频道均衡延迟 ~1.4 轮 ≈ 1-2 天；随机组频道 2-4 天。观察一周后若仍嫌慢，剩两个旋钮：p→0.8 / 随机组缩到 1 天。
- **验证**：py_compile 过；每日组⊆频道清单断言过。

## 2026-11-10 撤积压切窗（致命 bug）+ 百分比截断 + 4 频道重置兜底

- **用户上报**：fucku_idiot/rvalue_daily/douban_read 三个频道「永远下不完」——日志实证死循环：兜底后水位在尖端，24h 切窗却往**过去**的时间扫 → 0 消息 → 不写到期日 → 永远到期 → 永远扫同一窗。切窗模式与全量兜底水位语义**根本冲突**，设计失误。
- **撤窗（660db73）**：增量一律 ID 模式；burst 控制改「百分比截断」——`min(积压, max(50, 积压×50%))`，仅增量生效（全量兜底 limit=200 本身是上限，再截会静默丢老图=11-06 事故根因）。收敛实测：30→1 轮 / 200→3 轮 / 500→5 轮 / 1000→6 轮。
- **数据修复**：fucku_idiot/rvalue_daily/douban_read/acgdaily 四个水位重置（首拉曾被 50 截断丢余量），错峰重兜底 11-11~11-14 每天一个完整 200；jandan_pic 11-04 完整兜底（当时无截断）保留水位。
- **验证**：py_compile 过；百分比收敛+水位衔接断言过。最大延迟语义：任意积压最坏 ~6 轮（1-2 天间隔 ≈ 12 天内必清完），日常增量不受影响。

## 2026-11-05 单频道单轮 50 张截断（用户提议，水位配套改造）

- **需求**：某群下载超 50 张先截断转别的群——缩短单频道连续拉取时长，打散「逐群清仓」形状。安全增益属锦上添花级（节奏参数不变，变的是 burst 时长+频道跳转纹理）。
- **关键坑**：原水位取**整批导出**的 max id——naive 截断后余量会被水位跳过、永久丢图。已配套改造：`max_id` 改为对**实际处理列表**（截断+黑名单剔除后的 filtered）取 max，余量保持在水位之下，下轮增量自然续上。
- **语义**：截断后不做同轮回头（再导出一次多付握手无收益），余量靠 mark_pulled 的 1~2 天随机间隔续。兜底 200 条 ≈ 4 轮拉完；增量日积压（如换号缺口 175 张）也按 50/轮 分摊。
- **验证**：py_compile 过；截断+水位语义断言过（200 条截 50 → max=149 → 下轮 150 续，余量无丢失）。已提交推送（576553b）。
- **与既有防线叠加**：错峰首拉（每天≤1 新频道）+ 24h 积压窗 + 48h pHash 窗 + 频道间歇——四层都在「拆小单次 burst」。

## 2026-11-05 pHash 缓存 48h 滚动窗口（用户衰减模型）

- **用户需求收窄**：只需对比**最近两天**——梗图重复集中在流行期 1~2 天，之后衰减。原「永不清理」设计作废。
- **改动**：`_load_phash_cache()` 载入时按 `PHASH_WINDOW_HOURS=48` 过滤，过期+脏条目直接丢弃（批末写回精简版）。效果：库恒定几百条、比对成本≈0、云端回填方案取消（历史盲区按衰减模型可无视）。
- **验证**：py_compile 过；窗口过滤/全过期退化/脏数据冒烟过。
- **注意**：窗口起点=11-04 首次入库，故 11-06 前的「历史重复」仍部分在窗口外——第 3 天起完全进入稳态。

## 2026-11-04 pHash 近重复过滤 + 新频道错峰首拉

- **问题**：MD5 字节级去重抓不住「重压缩/缩放/水印」的视觉重复（TG 客户端发图默认压缩，同一梗图经手 N 人=N 个字节版本），重复图持续混进池子。
- **方案**（7126afe）：`_deduplicate_new_files()` MD5 未命中分支加 pHash 门——64 位汉明距离 ≤8 判近重复 → **移入隔离区** `Downloads\tdl_duplicates`（不删可回捞，且必须在 DOWNLOAD_DIR 外——uploader `os.walk` 递归扫描会捞走）；phash_cache.json 永不清理（防旧梗隔月重发）。requirements.txt +imagehash（已装 .venv，GUI 用 VENV_PYTHON 跑 downloader 自动生效）。
- **验证**：合成图冒烟——同图重压缩+缩放后 md5 不同、pHash 距离 2 → 隔离 ✅；缓存落盘重载一致 ✅。
- **边界**：历史 2 万张字节已随上传删除无法回填，pHash 库前向积累——**头几个月与历史图的重复仍会漏**，根治需云端库加疑似重复提示（另行立项）。
- **新频道错峰**（progress_cache 预置 next_pull）：jandan_pic 今日到期（续跑，md5 跳已下）、fucku_idiot 11-06 / rvalue_daily 11-07 / douban_read 11-08 / acgdaily 11-09——**每天 ≤1 个新频道兜底 200 条**，避免新号一天灌 1000 张。
- **现场**：当前 tdl 会话=新买号（5 老频道已加入，今天 GUI 拉了 94 张 +1276 上传；收件箱满是号商前任的垃圾联系人=预污染画像，纪律从严）。

## 2026-11-04 频道清单扩至 10 个 + 11-03 备用号冻结记录

- **11-03 事故**：备用号（养 ~2 天上岗）冻结（FROZEN_METHOD_INVALID）。当天只跑过一次正常增量，冻结落在「Desktop 加搜群 bot + 加广告群 + 秒退」之后且动作全部成功——**实时冻结，触发点=广告群**（spam 关联边即时建立，秒退不撤销）。三号寿命曲线 2 个月→2 天→1 天，同一出口 IP，IP 信用加速耗尽。已入 memory。
- **频道扩容**：CHANNELS 新增 jandan_pic / fucku_idiot / rvalue_daily / douban_read / acgdaily（兜底 200 条，随机 1~2 天组；每日组不变）。仅改配置（c1c0f9b），**未探测/未加群/未拉取**（会话已冻结）。py_compile+调度断言过。
- **下一步（新号到位）**：①先换出口节点再登录；②社交白名单=这 10 个频道，只加它们，**永不加搜群 bot/广告群/陌生群**（11-03 教训）；③逐频道探测校验 messages 非空（敏感弹窗无所谓，不影响拉取）；④养 3-7 天再上 tdl；⑤水位全在本地，直接续传。

## 2026-11-02 频道分频拉取调度——防风控第二刀

- **需求**：xinjingdaily/wtmsd 量大每日必拉，其余按更新频率 1~2 天随机间隔——砍慢频道无用流量+打散固定拉取节奏。
- **改动**（`tools/tdl_downloader/tdl_downloader_v2.py`）：①配置 `CHANNEL_PULL_DAILY`/`CHANNEL_PULL_RANDOM_DAYS`；②`due_channels()`/`mark_pulled()` 调度函数，`next_pull` 记进 progress_cache；③**导出+下载都成功才写到期日**（挂在 filter_and_download 的 dl_ok 分支，失败下轮立即重试，fail-safe）；④全到期时零 tdl 流量早退（省握手税）；⑤`--all-now` 手动补拉。
- **验证**：py_compile 过；调度逻辑 7 项单测过（空缓存/到期/未到期/脏数据/固定+1天/随机1-2天/force_all）；`-h` 正常。**端到端未验**（号冻结中），下个号上线自动生效。已提交推送（ed615c7）。
- **说明**：不做「自动嗅探更新频率」——嗅探本身要 resolve+读频道，徒增流量；静态分组即达目的。xinjingdaily 与 xinjingdaily_reject 可能错开一天，无害；想配对拉把后者挪进 CHANNEL_PULL_DAILY。每周 tdl 触达约省 20%，主要收益是节奏不规则+砍无用流量。
- **（补 2）首发实战+修复（754a7cd）**：过渡号（硬锁敏感过滤的新号，弹窗不影响拉取）首跑全绿：+73 张（woshadiao 36 + xinjingdaily_reject 37），3 频道无更新。发现沉默频道（0 新消息）不写 next_pull 会每轮重复导出——补 else 分支（无新消息也 mark_pulled+落盘），下轮起沉默频道按 1-2 天随机休眠。注意：fix 前的首轮 3 个沉默频道未标记，下一轮它们仍会到期一次，自愈。
- **（补 5）共钥客户端预检（用户指出漏检后补）**：desktop 导入模式下 Desktop 与 tdl 共用 auth key，拉取期间并行运行=双客户端指纹并存（软扣分，老号实测能活）。此前启动补拉未检查 Desktop 状态——已固化进工具：`check_shared_key_clients()` 启动拉取前自动检测 Telegram.exe 并告警，`--close-desktop` 自动结束（会话已拷贝，tdl 不依赖 Desktop）。有拉取动作才检查，无到期早退轮不提醒。
- **（补 4）账号交接（同日晚）**：印度过渡号确认被地区合规拦加入（3 频道加不进，天花板 2/5），退役；**备用号顶岗**——5/5 已加入、5/5 可读（修正后标准：messages 非空），`--all-now` 补拉缺口（3 频道水位停在 11-01 15:45）。备用号状态：养号期已把 5 频道全加，晚于原计划上岗（原养 3-7 天，实际 ~2 天），后续观察它的存活时长。当前 tdl 会话=备用号。
- **（补 3）行为层审计加固（ed615c7 后续，同日）**：①积压切窗——停跑数日后增量不再一口气扫完，`MAX_BATCH_HOURS=24` 按 `-T time -i "起ts,止ts"` 时间窗切分（实测 tdl 支持 unix 时间戳对；`-i` 不支持范围语法），剩余积压由后续调度轮消化；②频道间随机间歇 `CHANNEL_GAP_SECONDS=(90,300)`，打散 5 频道背靠背的机器节拍。编译+逻辑单测过。
- **重要实测结论（防回退）**：被标记频道对未加入的新号**静默返回空列表**（见 memory 翻转）；「加群失败」曾被弹窗误导——woshadiao 实际已加入成功，弹窗只是显示层。印度号涉嫌被地区合规拦加入（3 频道加不进），过渡号天花板 2/5，备用号已顶岗。

## 2026-10-31 tdl 降强度防风控——频繁封号后的对策

- **背景**：今年 Telegram 已封 5 个号（每个约活 2 个月）；10-31 换的新号 2 天即冻结（FROZEN_METHOD_INVALID=账号冻结态，区别于 not authorized=会话吊销）。用户主号同 VPN 同样少发消息却无恙 → 锁定主因：**非官方客户端指纹（tdl/gotd）+ 零信任新号的组合**，IP 与低活跃是次因。
- **改动**（仅 `tools/tdl_downloader/tdl_downloader_v2.py` 的 `_tdl_base_args()`）：所有 tdl 调用统一追加 `--limit 1 --threads 1 --delay 500ms --pool 2`（默认 -l 2 -t 4 --pool 8 无延迟）。代价：千张图约多 8 分钟。
- **验证**：py_compile 过；flags 用冻结号实测报 `USERNAME_NOT_OCCUPIED`（业务层错）而非 unknown flag——参数合法、解析连接正常。已提交推送（809197e）。
- **运营姿态**：不追求永不封（批量抓取本就踩 ToS），目标是拉长单号寿命+封了无痛换（水位在本地）。后续建议：换出口节点、实卡自注册养号 3-7 天再上、别用主号跑 tdl。（11-02 补：用户确认 5 个号全是买的 → 号源预标记为主因，降强度属边际优化；买号申诉无意义，根治方向=备用实卡自注册。）

## 2026-10-22（补2）煎蛋图标注来源「煎蛋{帖子id}」

- **用户反馈**：既然识别出是煎蛋，就该标出来而不是不标。
- **确认**：`tools/jandan/jandan_scraper.py:269` 落盘名 `{comment_id}_{idx}{ext}`（如 `6230206_1.jpg`），经 uploader watch_folders 自动上传，与库内样本吻合。
- **改动**（仅 admin.html `getSourceGroup`）：3 段且第三段 1-3 位短序号 → 返回 `煎蛋{帖子id}`（与 QQ 的第三段 ≥5 位长消息Id 互斥不冲突）。6 用例回归过（煎蛋 2/QQ/tdl/用户上传/未映射）、内联 JS node --check 过。
- **效果**：煎蛋图角标显示如「煎蛋6230206」，可追到原帖；下载文件名同步带煎蛋标。
- **提交**：见 git log。

## 2026-10-22（补）来源解析误报修复——煎蛋图被当成群号

- **用户反馈**：admin 里出现来源「6230206」，问是哪个群。
- **排查**：网关查库仅 1 张命中 `1792651346870_6230206_1.jpg`（今日 uploader 传，status=0）——`6230206_1.jpg` 是**煎蛋爬虫的原始文件名**（`{帖子id}_{序号}`），不是群图。旧正则宽松匹配第二段数字就当来源 ID，属误报；对照三类真身采样：QQ 收集=`{ts}_{群号}_{消息Id}`（第三段 8-10 位长数字）、煎蛋=`{ts}_{帖子id}_{1-2位序号}`、tdl=`{ts}_{chatId}_{消息Id}_{文件id}`≥4 段。
- **改动**（仅 admin.html `getSourceGroup`）：解析收紧为两条精确形态——4 段 tdl；3 段且第三段 ≥5 位数字才算 QQ 来源（煎蛋/用户上传/随机名均不再误判）。7 个真实形态用例 node 实测 7/7（含本次 6230206 误报反例），内联 JS node --check 过。
- **效果**：煎蛋等非群图不再显示假群号（无来源标）；QQ/tdl 识别不受影响。
- **提交**：见 git log。

## 2026-10-22 来源群名自动同步——新绑群不再需要手动补映射（修上次遗留缺口）

- **用户反馈**：新绑定群（515872533=nga事业部）显示为群号，指出手动补映射的设计是缺口，应修根因。
- **方案**：群名数据只在机器人运行时存在 → 让 qqbot 自动同步给 admin，全链路零云函数改动。
- **改动**：① **qqbot** `plugins/qq_collector.py`：新增「来源群名同步」——`on_bot_connect` 起 10 分钟级循环（复用 FAIL_SWEEP_INTERVAL，带防重复建任务守卫），`get_group_list` 取绑定群实名，内容有变化才写 `mouyu/admin/source-groups.local.js`（`Object.assign(SOURCE_GROUPS, {...})` 格式；路径从 UPLOADER_CONFIG 向上三级推导）；② **mouyu** `admin/admin.html` 主脚本后加载该文件（缺失静默 404，托管部署无此文件不影响）；③ `.gitignore` 排除该本地文件（机器人已退出群的补条目仍手写在 SOURCE_GROUPS，不会被覆盖）。
- **验证**：py_compile 过；admin 内联 JS node --check 过；本地服务实测 admin.html 与 source-groups.local.js 均 200。已预生成当前 6 群映射（含 nga事业部）——**机器人重启前即生效**；qqbot 侧改动需重启机器人才开始自动同步。
- **提交**：mouyu / qqbot 两仓库分别见各自 git log。

## 2026-10-21 NapCat\temp 被清理垃圾误删致滴灌全挂——重建目录+启动/看门狗自愈（qqbot 仓库 5100a35）

- **故障**：10-21 10:03 起滴灌发图全挂 `ActionFailed retcode=1200 ENOENT ... Tencent Files\NapCat\temp\<uuid>`，插件熔断 10:13 触发（60 分钟自动恢复）。根因：清理垃圾（疑腾讯电脑管家，机器上 QQPCRTP/QQPCTray 在跑）把 `Documents\Tencent Files\NapCat` 整个目录删了——同目录下 QQ 账号数据/nt_qq 都在、唯独 NapCat 没了；10-20 全天滴灌正常、10-21 首轮即挂。链路：插件发 base64 → NapCat 落盘 temp\<uuid> → NTQQ 读取；NapCat 不会在运行中重建被删目录，故每张必 ENOENT。磁盘余 48G 排除写满。
- **即时修复**：手动 mkdir 重建 `NapCat\temp`（无需重启——NapCat 每张图新落盘一个 uuid 文件，目录在即恢复）。
- **自愈改动（qqbot 仓库 5100a35，仅两个 bat）**：① `start_napcat_isolated.bat` 拉起 NapCat 前确保目录存在（开机自启/一键启动/重启QQ/看门狗拉活四条路径全经此单点）；② `watchdog.bat` 每分钟末尾同款检查——运行中再被删 ≤1 分钟自动重建，无需重启。工作区其他未提交改动（515872533 群相关）未动未入库。
- **验证**：mkdir 语句真实 bat 上下文实测（首跑连父目录建、二跑幂等）；改后 watchdog.bat 实跑 exit 0、无误触发重启。**待验证**：~11:13 熔断到期后首轮滴灌应补发 833400329 欠的 5 张（届时 grep bot.log 确认）。
- **防复发待办**：电脑管家清理白名单加 `Documents\Tencent Files\NapCat`（需用户在管家里操作）。

## 2026-10-12（补2）QQ 来源显示真实群名（取自机器人群列表日志）

- **用户反馈**：显示群号认不出来，要群名。
- **取数**：qqbot `msg_trace` 插件每次 bot 连接会把 `get_group_list` 结果（含群名）打进 `logs/bot.log`（搜「机器人所在群列表」），拿到实名：983841589=安全屋办事处、833400329=推书君用户交流群、822718470=书荒交流群4.0、748214521=NGA清风村摸鱼有限公司、111489653=二次元无能人口养生互助委员会（原群名带 <$ÿĀ> 装饰符已清理）。**945949095 无群名**：该群为「只收不发」且机器人已不在群（不在当前群列表），日志全量搜过只有群号——暂显示原始群号，用户拿到群名后在 SOURCE_GROUPS 补一行即可。
- **改动**：仅 `admin/admin.html` SOURCE_GROUPS 值替换为实名。验证 node --check 过。
- **提交**：见 git log。

## 2026-10-12（补）来源标识覆盖 QQ 机器人抓图——「未知 ID」实为 QQ 群号

- **用户追问**：qq 机器人抓的来源呢？
- **真相**：qqbot 的 `qq_collector.py`（QQ 群梗图收集插件）走 COS 直传 + autoUpload addImage，命名 `{时间戳}_{QQ群号}_{消息id}.ext`——与 tdl 同构，fileID 第二段同样是来源 ID。上一条标注功能里的「未知 chatId 疑为旧频道」判断有误：**6 个未知 ID 全部是绑定 QQ 群号**（983841589/111489653/822718470/748214521/945949095/833400329，对照 qqbot `data/mouyu_state.json` 绑定列表与 `qq_collector_backfill.json` 水位群逐一吻合），对应库里约 436 张 QQ 收集图。
- **改动**（仅 `admin/admin.html`）：SOURCE_GROUPS 增补 6 个 QQ 群号条目（显示为 `QQ群{号}`，用户可自行改成实际群名），注释写明两种命名格式。解析函数零改动（本就同构）。
- **验证**：node --check 过；真实样本实测——QQ 群图显示 `QQ群822718470`、tdl 图显示 `xinjingdaily`。
- **提交**：见 git log。

## 2026-10-12 admin 图片标识来源群组（纯前端解析 fileID，零云函数改动）

- **需求**：每张图标识来源群组。
- **原理**：tdl 下载文件名为 `{时间戳}_{chatId}_{消息Id}_{文件id}.jpg` 且 uploader 上传保留原文件名（压缩图也保留 stem）→ **fileID 天然携带来源 chatId**，前端解析即可，无需改库/云函数（存量 1041 张全部生效）。chatId→群名映射用 progress_cache 的消息 ID 区间反推实测确定。
- **改动**（仅 `admin/admin.html`）：① `SOURCE_GROUPS` 映射表（5 频道：1434817225=xinjingdaily、1341930464=woshadiao、1214996122=wtmsd、1556999829=xinjingdaily_reject、1561391792=shadiao_refuse）+ `getSourceGroup`（正则解析，未映射 chatId 显示原始数字，解析不到=小程序投稿/早期文件则不标）+ `srcHtml`；② 四处标识：待审网格左下角半透明角标（`.src-badge`）、已通过列表悬停浮层、待审/转发列表 info 行、预览弹窗信息条（📂 群名）；③ 下载文件名带群名：`mouyu_{群名}_{日期}_{id尾6位}.jpg`。
- **数据面**：网关拉全库 1041 张解析，884 张带来源标记（覆盖 5 频道约九成）；157 张无标记（投稿/早期命名）；另有无映射的历史 chatId（822718470/945949095/748214521 等，疑为旧频道或迁移前 ID）显示原始数字，需要时可自行补进 SOURCE_GROUPS。
- **验证**：node --check 内联 JS 过；解析函数对 4 类 fileID（完整四段/三段/未映射/投稿）输出实测符合预期。
- **提交**：见 git log。

## 2026-10-12 admin 页新增图片下载到本地（单张+批量）

- **需求**：admin 的图片没有下载本地功能吗？默认路径本地桌面。
- **改动**（仅 `admin/admin.html`，云函数零改动）：① 新增 `doDownloadImage`：复用复制的 `resolveCopyUrl` 签名地址链路（tcb 展示域名无 CORS 头，fetch 必走签名地址）→ fetch blob → `a[download]` 点击，文件名 `mouyu_YYYYMMDD_**id尾6位**.扩展名`（扩展名取自 fileID 路径，兜底 blob MIME）；② 四个入口：待审网格悬停 📥（绿色，复制按钮左侧）、已通过列表悬停 📥、转发/待审列表操作区「下载」按钮、预览弹窗「📥 下载到本地」；③ 列表页 batch-actions 加「📥 下载选中」批量（串行 350ms 间隔防浏览器多文件拦截，quiet 模式逐张免 toast、结束报 N/N）；④ `loadImages` 列表项补 `fileID` 字段（原来映射时丢了，顺带修复：此前预览弹窗的复制只对网格模式生效，列表预览复制必挂）；`resolveCopyUrl` 兼容 `fileID||url`。
- **下载路径说明**：浏览器安全模型不允许网页指定保存路径，落哪个目录由浏览器下载设置决定——Chrome/Edge 设置→下载→位置改成桌面（一次设置长期生效）即可满足「默认桌面」；或开「每次下载前询问」。
- **验证**：node --check 内联 JS 过；下载机制与复制同链路（该链路 09-28 已 browser-use 实测 CORS 打通）。**首次真实点击待用户登录后确认**（本会话无法扫码登录）。
- **提交**：见 git log。

## 2026-10-12（修订）云函数保持原样，已拒绝只从前端拿掉

- **用户反馈**：不用修改云函数（免去部署），只从 admin 页面拿掉已拒绝。
- **改动**：① `git checkout d00681e --` 回滚 `cloudfunctions/admin` + `deleteImages` 到改动前（=线上版本，**无需部署**；上一条的删桶文件/migrateBlacklist 升级一并撤掉，日后要做再单独立项）；② admin.html 待审核列表「拒绝」按钮 `reviewImage(id,2)` 改为新增 `rejectImage()` → deleteImages `addToBlacklist`（**已部署动作**：md5 黑名单+删记录，原「拒绝」语义，零云函数改动）；③ 小程序 `pages/admin` reject() 同样改道 addToBlacklist；④ 文档改为如实描述：status=2 仍在云函数里但已无调用方无视图（autoCleanup 仍优先清它兜底）。
- **保留**（上一条）：admin.html 已拒绝统计卡/tab/面板/加入黑名单按钮移除、pages/admin 已拒绝 tab 移除、按月删除文案更新。
- **验证**：node --check（admin 内联 JS + pages/admin/admin.js + 回滚后云函数）全过；grep 确认前后端无 review(status=2) 调用残留；deleteImages 的 addToBlacklist 动作在位。
- **注意**：已发布小程序旧版在下次发版前，pages/admin 的拒绝仍调 review status=2 写不可见记录（量级=手动拒绝次数，autoCleanup 满仓时优先清，无害）；桶文件两种路径都留在原处，靠 orphan_cleanup 定期清扫（既有月度流程）。
- **提交**：见 git log。

## 2026-10-12 审核新规则：拒绝即删除，移除 admin 已拒绝入口

- **需求**：admin 的「已拒绝」不再需要，不通过的图直接删（规则级改动）。
- **改动**：① `cloudfunctions/admin/index.js` review action status=2 分支：md5 进黑名单（原逻辑保留，防重传）→ **新增删存储文件（cloud.deleteFile）+ 删记录**，不再 update status=2；status=1/3 过审/转发路径不变。② `cloudfunctions/deleteImages/index.js`：`delete`/`batchDelete`/`deleteByMonth` 全部补删桶文件（batchDelete 先 `where _id in` 取 fileID → deleteFile 每 50 一批 → 再删记录，堵孤儿——10-11 刚清完 16.5GB 孤儿，不能再造）；`migrateBlacklist` 升级为「遗留已拒绝清存量」兜底（循环清空 status=2：补黑名单+删文件+删记录，CAP 5000），存量已拒绝实测 **0 条**（getStats：67 待审核/823 已通过），本次无需跑。③ `admin/admin.html`：删已拒绝统计卡/tab/面板/loadStats 查询/switchTab+reloadAll 分支/loadImages 的 status=2 模板与「加入黑名单」按钮/batchAddToBlacklist 函数，按月删除卡片和文案去掉已拒绝；待审核列表「拒绝」按钮保留（点了即删）。④ 小程序 `pages/admin`（app.json 注册中）：wxml 删已拒绝 tab+状态分支，admin.js statusMap 砍成 [0,1]；reject() 走同一云函数自动继承新规则。⑤ 文档：CLAUDE.md（=AGENTS.md 软链）/README/API.md 状态机改为 {0,1,3}+拒绝即删除说明。
- **验证**：node --check 两个云函数 + pages/admin/admin.js + admin.html 内联 JS（抽出 script 块）全过；grep 清点 admin.html/pages-admin 无 rejected 残留；`python tools/cloud_stats.py` SCF 直调 getStats 实测通（顺带确认存量已拒绝=0）。
- **待办（部署才生效）**：微信开发者工具**重新上传 `admin` 和 `deleteImages` 两个云函数**；admin.html 刷新即用（托管版需重传静态托管）；小程序 pages/admin 随下次发版，旧版不影响（tab 显示空列表）。autoCleanup 的 status=2 优先级、admin getStats/getList 的 rejected 字段保留为遗留兼容，未动。
- **提交**：见 git log。

## 2026-10-11（晚）qqbot 滴灌挑图加每群扫描游标——调用次数大头压降

- **起因**：调用次数分布图定位：数据库请求占 70%（~5k/天），来源=qqbot `mouyu_forward` 滴灌每 300s 一轮、每群从窗口第一页重扫挑未发图（发得越多扫得越深）。安全线 6.6k/天（20万÷30），实际 ~7k 擦线超标。另：mouyu 已续费至 2027-10-14（API 核实，commit c7147b9），迁移方案休眠。
- **改动**（**qqbot 仓库** `plugins/mouyu_forward.py`，commit 98fb705）：`_pick_unsent` 加 `use_cursor` 参数（默认 False=旧行为，口令路径 L984/L1069 不变）；滴灌/自动拉入（L626/L667）传 True——每群内存游标 `{day, pool, resume_ct}`：每轮固定查最新 1 页接新图 + 从边界 `createTime < 边界` 续扫（网关 $lt 已实测可用），边界按页推进、今日内不回头；cap 中途凑齐不推边界（下轮原页重扫不丢图）；跨天/换池自动重置；重启失效=退回一次全扫（与旧行为同）。
- **验证**：py_compile 过；qqbot venv 真 nonebot 环境 + 合成 950 篇窗口对比测试 **14/14**（首轮 1 页、游标续扫深扫场景 ≤3 页 vs 旧 6-7、新图插队即取、耗尽后每轮 1 页、跨天重置、口令全扫不变）。坑：网关分布图不带文档说明，$lt/双条件均为实查确认。
- **预期**：数据库请求 ~5k→≤1.5k/天，总调用 ~7k→~3k/天（安全线 6.6k）。**生效需重启机器人**（工具「停止/启动机器人」）；明天看运营分析分布图斜率验证。
- **提交**：qqbot 仓库 98fb705（含工作区原有 2 处文件删除一并入库：make_status_shortcut.ps1、机器人控制台.vbs）。

## 2026-10-11 存储桶 79k 孤儿文件清理（释放 16.54GB）+ uploader duplicate 堵漏 + 定期清扫脚本

- **起因**：控制台「容量 3GB/3GB 已用完」但小程序没多少用户。实测桶 80,054 对象/16.75GB vs images 库 1,077 条——98% 是未入库孤儿。根因：uploader 在 2026-09-02(4995396) 之前没有传前查重，重复图全部先落桶、被 addImage 拦下后文件留在桶里；三个清理云函数只删「有记录」的文件，孤儿永无人清。调用次数 17.96万/20万 的大头未定位（qqbot 网关轮询 300s/次仅占 ~8%，计算资源≈0CU 排除云函数，待运营分析明细）。
- **改动**：① `tools/uploader/uploader.py`——addImage 返回 已存在/永久拒绝 时同步 delete_object 清掉刚传的桶文件（服务端已确认无引用，零风险；普通失败路径故意不动：文件留着让清扫兜底，防「插入已成功但响应丢失」误删被引用文件）。② 新增 `tools/orphan_cleanup.py`——桶清单 ∩ 库内白名单（images+qrcode 的 fileID；网关匿名链路 signin 需 x-device-id 头），三重保险（只删 memes/ 前缀 + 不在白名单 + >3 天），白名单 <500 中止保护，--delete 才真删（审计日志 %TEMP%/orphan_cleanup_audit.log）。建议每月 dry-run 看一眼，或盯容量面板。
- **验证**：dry-run 对账（白名单 1,077→1,098 全命中）；真删 78,972 个 0 失败，删后桶 1,105 对象（1,100 白名单 + 5 张 qrcode png），孤儿归零（repo 版脚本 dry-run 复核=真实场景冒烟通过）。坑：COS SDK 批删键名是单数 `Object`，写 `Objects` 报 InvalidArgument（首版踩坑；批删可安全重跑）。py_compile 过；uploader 改动无需重打包 exe。
- **下一步**：容量面板过一两天看回落（计费口径按天刷新）；调用次数明细从运营分析「查看明细」定位，若真顶满 20万/月需给 qqbot 轮询降频或揪其他大头；云开发 10-14 到期的去留决定仍挂着（见 docs/migration-cloudbase-to-july.md §0 追注——容量清完后路线 A「自开体验版 2GB」已无容量障碍）。
- **提交**：见 git log。

## 2026-10-08 uploader 云函数失败打 RetMsg 原文 + addImage 失败自动重试

- **起因**：批量上传 553 张，4 张偶发失败，日志只吐「未知错误」无法定位。定性分析：失败返回 JSON 里没有 msg/message 键 → 云函数没执行到自身业务逻辑，是平台层失败（未捕获异常/超时/OOM）；549 成功 4 失败穿插自愈 + 云开发库无条数上限 → 排除"插入上限"；失败集中 21:05–21:10 且 COS 单图耗时 37~52 秒 → 瞬时平台/网络抖动。
- **改动**（`tools/uploader/uploader.py`，两个函数）：① `write_to_database`——错误信息依次取 msg/message/errorMessage，都没有则打「未知错误 RetMsg=<原文前300字>」；Invoke 异常、非 JSON 返回、平台错误自动重试 2 次（间隔 2s/5s），业务性失败（已存在/永久拒绝）不重试立即返回（外层 upload_image 照旧转 duplicate/兜底）。② `check_md5_on_server`——同样提取原文进日志，失败放行逻辑不变。
- **验证**：py_compile 过；mock 冒烟 9 用例全过（首次成功 1 次调用 / 抖动重试到第 3 次成功 / 已存在不重试 / 非 JSON 带原文 / 异常重试 / RetMsg=None / checkMd5 平台错误放行 / 非字典放行 / 正常查重命中）。GUI 用 .venv python 直跑源码脚本（gui.py:33），**无需重打包 exe**。
- **下一步**：4 张失败图重跑同一文件夹即补传（失败路径不删文件不记缓存，重传安全：若已入库会被服务端查重拦成 duplicate）；再遇失败日志自带 RetMsg 原文可直接定性。
- **提交**：见 git log（fix(tools) uploader RetMsg 原文+重试）。

## 2026-09-28 审核页加「复制图片」（弹窗+网格悬停），移除预览弹窗审核按钮；两项云配置打通跨域

- **需求**：① 预览弹窗里的 通过/拒绝/删除 按钮使用率低 → 移除；② 加「复制图片」到剪贴板（聊天窗 Ctrl+V 直接发，替代不可行的浏览器拖拽到外部应用）。
- **改动**（`admin/admin.html`）：① updatePreviewModal 的 actions 只留「📋 复制图片」（reviewFromPreview/deleteFromPreview 函数保留未删，后续键盘审核流可复用）；② 网格每格右上角加悬停浮现的 📋 复制小按钮；③ 复制链路：getTempUrls 拿签名地址 → fetch → 非 PNG 经 canvas 转码 → navigator.clipboard.write；加 showToast 轻提示（成功/失败文案）。**关键坑**：网格展示用的 `tcb.qcloud.la` 无签名地址不带 CORS 头，fetch 必挂——复制必须走 getTempUrls 的签名地址（结果按 fileID 缓存在 `img._copyUrl`）。
- **云配置**（均增量可逆，控制台可见）：① COS 桶 `636c-cloudbase-8gfl3w4b18e46282-1414730090` 加 CORS 规则 `admin-copy-image`（GET/HEAD，Origin 限 localhost:9000 与托管域名）——实际验证 COS 直连域名生效，但 tcb 默认域名不走桶 CORS；② **Web 安全域名**加 `localhost:9000`（CreateAuthDomain API，写法须不带协议头）——tcb.qcloud.la 的 CORS 头按这份白名单发，这是打通的真正关键。
- **验证**：browser-use 全链路实测——签名地址 fetch 200（CORS ✓）→ JPEG 转 PNG ✓ → 真实点击网格复制按钮 toast「已复制，去聊天窗 Ctrl+V 粘贴发送」✓ 零报错；弹窗 actions 仅剩复制按钮，缩放/翻图完好（截图目检）。node --check 内联 JS 过。
- **注意**：托管版（tcloudbaseapp.com）要用此功能需把 admin.html 重新传云端静态托管（同 09-16 备注）；白名单已含托管域名，其上可直接用。
- **提交**：见 git log（feat(admin) 复制图片+移除弹窗审核按钮）。

## 2026-09-28 GUI 一期 UI 优化落地（P0 全部 + P1 全部）——按钮互斥/日志高亮/进度条/折叠面板/Toast

- **需求**：按用户交付的《UI 优化方案》落地，P0（按钮分组+互斥置灰、日志关键字高亮、拖动分割线、进度条）+ P1（右键菜单、hover 提示、命令行折叠面板、完成 Toast）全做；P2（过滤下拉/行号/主题切换/托盘/任务队列）按方案留二期。仅改 `tools/gui.py`。
- **改动明细**：① 顶部重构——左侧状态栏（已下载绿/已上传蓝/待审核橙，着色按方案对调过）、右侧任务按钮组（TG/煎蛋/统一上传 + 独立「停止」按钮：运行中红字高亮、空闲置灰；运行中三个任务按钮+清理缓存复选框全置灰，替代旧的「当前项变停止」交互），第二行左复选框、右机器人组+辅助组；② 机器人启停互斥——`_set_bot_state/_apply_bot_mutex`，开窗时探测 8080 端口初始化（看门狗自动拉起也能识别），启/停动作后切换；③ 日志高亮——`LOG_TAG_PATTERNS` 按行打 tag（ERROR/失败/✗红，WARN/警告/删除/清理橙，SUCCESS/done/完成/✓绿，INFO/diag蓝，优先级从重到轻），工具/机器人面板共用；④ 面板标题栏——工具日志带「跟随」滚动开关+清空/保存，机器人日志带清空/保存；⑤ 进度条——底部 Progressbar+文字，`PROGRESS_RULES` 解析三个脚本既有输出：tdl `已下载 N 张（预期 M 张）`→determinate、`第N张 done` 与煎蛋 `JANDAN_PROGRESS 本轮已下载N张`→indeterminate+计数、uploader 逐张 `✓`→计数、汇总 `共 X 张: 新增…`→定格+摘要；⑥ 折叠面板「▶ 命令行原始输出」默认收起，子进程原始输出全量进面板（5000 行截断），工具日志继续显示全部输出；⑦ Toast——任务完成/失败/手动停止右下角轻提示 2.6s 自动消失；⑧ ToolTip 类挂全部按钮+待审核数字；⑨ 右键菜单——复制选中/复制整行，机器人面板另有「打开日志源文件」（bot.log），工具面板源文件语义不明未加该项；⑩ 分割线 sashwidth=6（本就是 PanedWindow 可拖，加粗可见）。
- **裁剪说明**（方案中未进 P0/P1 清单的项）：行号开关、长 URL 悬浮预览、日志过滤下拉、深浅主题、托盘、任务队列标签页未做。
- **验证**：py_compile 过；冒烟测试全绿——高亮 tag 映射逐条断言正确、四类进度行解析正确（12/19 determinate、计数、逐张、汇总定格）、任务按钮 运行=disabled+停止=normal / 空闲反转、机器人互斥及初始端口探测（实测本机 bot 在跑，识别为运行中）、折叠面板展开/收起/内容、跟随开关；DPI 感知截图目检三态（默认/运行中/展开折叠面板），布局无挤压错位。注意：待审核真实值在测试期间从 60 涨到 196（用户在持续上传，链路活性佐证）。
- **下一步**：~~exe 需重新 PyInstaller 打包~~ 已完成（同日）：按原 spec 重打包 dist\木偶鱼工具.exe 并启动验证，桌面快捷方式直指该文件无需改；新 exe 已随 git 提交（chore(tools) 重新打包）。二期功能等用户排期。
- **提交**：见 git log（feat(tools) GUI 一期 UI 优化）。

## 2026-09-28 工具面板加「待审核」计数——SCF 直调 admin/getStats，子进程查询不进 exe

- **需求**：GUI 顶部信息栏原本只有 已下载/已上传 两个本地计数，加一个云端「待审核」（images 表 status=0）数量。
- **改动**：① 新增 `tools/cloud_stats.py`——SCF 直调 admin 云函数 `getStats`（event 带 `adminOpenid`=uploader config 的 developer_openid 走白名单），stdout 只出一行 `CLOUD_STATS_JSON {...}` 标记行便于解析（stderr 混有 SDK warning 不影响）；凭据与 uploader 同源（env TENCENT_SECRET_ID/KEY 优先，其次 config.json cos 段）。② `tools/gui.py`——信息栏加「⏳ 待审核」橙色计数（点击数字立即刷新）；新 `refresh_pending_count()` 用 .venv 子进程异步查询（30s 超时，busy 去重，失败显示 `-` 且只 WARN 一次、恢复时 INFO）；刷新时机=启动+每次任务结束（`set_buttons_idle`）+每 5 分钟，不进 5 秒本地计数轮询（云查询慢且有调用成本）；exe 无 .venv 时静默跳过（该场景启动日志本就有 ERROR）。
- **验证**：脚本直跑返回真实数 `pending:60, approved:808`；py_compile 过；GUI 冒烟测试（启动 9 秒自动关闭）标签实显 `60`、日志无 WARN。注意：admin 函数 ADMIN_OPENIDS 须含 config.json 的 developer_openid，否则标签显 `-` 且日志 WARN「无权限操作」。
- **提交**：见 git log（feat(tools) 工具面板待审核计数）。

## 2026-09-21 新发现：公开频道不加入也能下载——换新号后 5 频道全拉成功，加群从"必需"降级为"可选"

- **发现**：换新号后只加入了 @xinjingdaily 1 个频道（`--check-channels` 实测 1/5），跑 `--auto` 却把其余 4 个未加入频道（woshadiao / shadiao_refuse / wtmsd / xinjingdaily_reject）的图全部正常下载（共 40 张）。结论：tdl 的 `chat export -c 用户名` 解析公开用户名即可拉全量历史，**不需要是频道成员**（同 t.me 网页预览机制，MTProto 允许非成员读公开频道历史）。只有私有频道/群才必须加入。此前脚本和 09-19 WORKLOG 里"换号后需重新加 5 个频道"的说法过时——加群仅为防频道转私/改用户名后失联，非下载前提。
- **改动**（`tools/tdl_downloader/tdl_downloader_v2.py`，仅注释与提示文案，无逻辑变更）：`check_channels()` docstring 记录实测结论；"未加入"提示从 ✗ 降为 ○ 并注明"公开频道不加也能正常下载"；删掉"全部加入后重新运行/可以开始下载"等加群必需的误导措辞。
- **验证**：真实换号环境实测（下载全成功 + check-channels 显示 1/5 已加入，互相印证）；改动仅为注释/文案，py_compile 过。
- **提交**：见 git log（docs(tools) 公开频道免加群可下载）。

## 2026-09-19 tdl 掉登录全自动重登（desktop 导入 + winpty 应答），本次实情是服务端踢 session 需人工

- **起因**：GUI 跑下载报 `not authorized. please login first`，脚本停下来等人登录。用户问「为什么不能自己登录」——确实可以：`tdl login -T desktop`（默认方式）是读本机 Telegram Desktop tdata 导入会话，原脚本 docstring 把它误归类为「必须交互」。
- **改动**（`tools/tdl_downloader/tdl_downloader_v2.py`）：① `check_tdl_login()` 返回值 bool→三态 `"ok"/"not_authorized"/"failed"`——**只有明确未登录才触发自动重登**，限速/抖动/代理不通绝不触发（防误覆盖活会话）；② 主流程 export 失败后诊断，`not_authorized` 时自动 `tdl_login("desktop")` 一次，成功重试当前频道，失败落人工提示；③ `tdl_login` desktop 分支新增全自动链路 `_auto_desktop_login`：嫁接最小临时 tdata（`key_datas`+主账户 `D877F783D5D3EF8C` 两件套，排除 11 个历史残留账户干扰，`-d` 指临时父目录让 tdl 自动拼 tdata）+ `winpty -Xallow-non-tty` 伪终端自动应答 tdl 的账户选择菜单（survey 需真终端，非 TTY 报 Incorrect function；见 "successfully" 即收手，登出确认走默认否且绕开 winpty assert 崩溃的已知问题）；缺 winpty/tdata 异常退回原交互式。
- **验证**：py_compile 过；三态判定实测（未登录态 0.3s 判 `not_authorized` 不误判）；全自动链路端到端实测——自动选账户、会话导入成功（Import successfully）→ 验证环节如实报 `not_authorized` → 正确落人工提示。**本次故障根因是 Telegram 服务端把 session 踢了，tdata 里的 key 同样失效**（导入成功但 not authorized），任何本地自动重登都救不了，已留待用户人工登录一次（`python tdl_downloader_v2.py --login`，desktop 回车即成 / 或 code/qr）；自动链路适用于「tdata 会话有效而 tdl 会话损坏/被清」场景。
- **后续（同日）：旧账号被封换新号，全自动链路真实场景验证通过**——用户在 Telegram Desktop 登录新账号（tdata 的 `D877F783D5D3EF8C*` 20:49 更新），直接跑 `tdl_login('desktop')` 自动导入新会话，check 验证 `✓ 已登录(4.1s)`，零人工操作。注意点：换号后需重新加 5 个抓取频道（`--check-channels` 实测 0/5，tdl 无加群命令）。
- **提交**：见 git log（feat(tools) tdl 掉登录自动重登）。

## 2026-09-16 admin 审核页预览图补滚轮缩放（本地版缺失，用户切换本地版后感知"退化"）

- **用户报**：审核页单击图片放大后滚轮无法缩放。根因：修好 ADMIN_DIR 后 GUI 打开的是**本地版** admin.html（9月2日副本，从未有过缩放），此前用户一直看的是云端托管版；属本地/托管版本差，非功能回归。
- **改动**（`admin/admin.html`）：预览弹窗补齐交互——① 滚轮以光标为中心缩放（×1.2/÷1.2，1~10 倍，缩回 1 倍自动归位，wheel passive:false + preventDefault 防页面滚动）；② 放大后可拖动平移（grab/grabbing 光标，禁用原生拖影）；③ 双击在 1↔2.5 倍间切换；④ 切图/关闭/缩小到 1 倍时自动还原 pan/zoom（transform 合成 `translate(calc(-50%+pan)) scale(z)`，中心锚点=50%vw/45%vh 与 CSS 一致）；⑤ 底部加常驻提示「滚轮缩放 · 拖动查看 · 双击还原」。
- **验证**：node --check 内联 JS 通过；browser-use 实测 localhost:9000/admin.html——注入测试图开弹窗、连发 3 次滚轮上滚得 `scale(1.728)` 且 pan 向光标方向补偿（700,360 处放大，transform -43.68/-26.2px），提示行显示正常；用户亲自测试确认可用。
- **注**：托管版入口若也要此功能需把 admin.html 重新传云托管静态存储（GUI 本地入口已覆盖，未动云端）。
- **提交**：见 git log（feat(admin) 预览图滚轮缩放）。

## 2026-09-16 煎蛋 GUI 日志降噪——控制台只出阶段/每10张进度，逐张明细只进文件

- **用户反馈**：GUI 日志逐张刷 `IMG_OK + PACE_WAIT` 两行/张，全量跑一次刷两百行，冗余太多。
- **改动**：① `jandan_scraper.py`——控制台 handler 挂 `_ConsolePhaseFilter`（WARNING+ 一律放行；INFO 按 `CONSOLE_PHASE_KEYWORDS` 白名单放行：RUN_START/END、REPORTS_OK、DATE_START/DONE、PAGE_OK/DUP、PROGRESS、CAP_REACHED、ABORT、CONFIG_*），并新增每下载满 10 张打一条 `JANDAN_PROGRESS 本轮已下载N张`；`--console-info` 语义改为"排障全量输出"。② `gui.py`——`start_jandan()` 去掉 `--console-info`。
- **验证**：真实短跑（窗口已基本抓完，下载0张）控制台全 run 仅 11 行（阶段+1条死图 WARNING+RUN_END 汇总），文件侧行数不变（680 行历史明细仍在）；白名单外的逐张行确认不再出现在控制台。本次 run `已完成天数2`——放开上限后两天日报首次完整跑完（09-15 p2 35 条此前被旧上限截停从未翻到）。另确认：非昨日日报 API 恒返 top10（09-14 p1 仅 10 条，PAGE_DUP 干净停翻），属煎蛋服务端门禁，非我方回归。
- **提交**：见 git log（feat(tools) 煎蛋 GUI 日志降噪）。

## 2026-09-15 煎蛋抓取放开 50 上限——「有多少下多少」（用户确认不该人为限量）

- **用户问**：每天正好 50 还是限了 50？核实：是限的——`max_images_per_run=50` 触顶截停。实测 09-13 候选 52 张（p1 50条+p2 2条）、09-14 仅 p1 就 52 张（多图评论），每天都被截 2~5 张，且窗口只有 2 天、配额先被最新一天吃满 → 前一天尾巴永久漏掉。
- **改动**（`tools/jandan/jandan_scraper.py`）：默认 `max_images_per_run` 50→300，且 **0=不限制**（下载循环里对 0 短路）；300 只兜底异常（两窗口全量约 100-120 张正常碰不到），真实语义=有多少下多少。防封节奏（img 5-12s / api 6-15s / 长歇）完全不动，跑全量只是单轮时长 ~10→20 分钟。
- **验证**：py_compile 过；dry-run 启动行 `JANDAN_RUN_START dry_run=True 上限=图300/页10`，RUN_END `候选96张 API页4 停因=自然跑完`——当前窗口剩 96 张待抓（09-15 日报 + 09-14 被旧上限截停的尾巴），上限完全不触顶。注意 dry-run 也按真实节奏逐张空跑，全程 ~21 分钟；另 grep 验证须加 `--console-info` 或直接看日志文件（无该参数时 INFO 不走控制台）。
- **提交**：见 git log（feat(tools) 煎蛋放开单轮上限）。

## 2026-09-15 修「打开审核」回退托管版——ADMIN_DIR 漏挂 BASE_DIR（2026-09-14 BASE_DIR 重构漏网之鱼）

- **现象**（用户截图）：点「🔍 打开审核」日志连出 `WARN 本地admin.html不存在，回退打开托管版`，但 `admin/admin.html` 明明在仓库里。
- **根因**：`ADMIN_DIR = EXE_DIR / "admin"`——exe 住进 `dist\` 后 EXE_DIR=dist，去 `dist\admin\` 找当然没有。9月6日 exe 还在仓库根时此路径碰巧正确，BASE_DIR 重构（8b234a7）时脚本/缓存路径全改挂 BASE_DIR，唯独 ADMIN_DIR 漏了。
- **修复**（`tools/gui.py` 69 行）：`ADMIN_DIR = BASE_DIR / "admin"`；grep 确认全文件再无其他该迁未迁的 EXE_DIR（35 行 venv 二级回退是刻意保留）。
- **验证**：重编译后启动，a11y 点击「打开审核」→ 日志出 `INFO 本地审核服务已启动 http://localhost:9000/admin.html`（无 WARN），curl 本地 admin HTTP 200，浏览器正常打开本地审核页。
- **提交**：见 git log（fix(tools) ADMIN_DIR 挂回 BASE_DIR）。

## 2026-09-14 排查「工具为什么还原了」——桌面快捷方式指向根目录 9月6日旧 exe

- **现象**：用户双击桌面快捷方式，看到的工具是旧版（无煎蛋按钮等），疑似"还原"。
- **根因**：桌面 `木偶鱼工具.exe.lnk` 指向**仓库根目录**的 `木偶鱼工具.exe`（9月6日 11:47 的旧构建，非 git 跟踪）；而每次重编译的产出在 `dist\木偶鱼工具.exe`。会话里自动拉起的新窗口都来自 dist\，用户自己双击快捷方式时启动的却是根目录旧副本——两份 exe 并存导致"版本精神分裂"。
- **修复**：① 快捷方式改指 `dist\木偶鱼工具.exe`（WorkingDirectory 同步改 dist）；② 删除根目录旧 exe（确认非 git 跟踪、无代码引用后删）；③ 从 dist 拉起新窗口实拍验证（三按钮/自检行/计数正常，已上传 4830=4709+QQ机器人当日新增）。
- **教训**：**exe 的唯一权威位置是 `dist\`**，以后重编译后不用再拷贝到别处；桌快捷方式已永久指向 dist，不会再出现旧副本。

## 2026-09-14 上传 md5 台账每月自动清理（用户要求「每个月清理掉上个月旧的」）

- **需求**：GUI「已上传」计数器 = `tools/uploader/cache/md5_cache.json` 条数，只增不减（19698 条），用户要求每月清掉上个月及更早的。
- **改动**（`tools/uploader/uploader.py`）：新增 `purge_old_cache_entries()`——按条目 `upload_time` 保留本月、清掉上月及更早（无时间/坏时间视为旧，一并清），有变化才回写文件；`main()` 里 `ImageUploader` 初始化后立即调用（GUI 手动触发和 12:00 定时链路都走 `main()`，全覆盖）。安全性：台账只用于本地防重复上传（`delete_after_upload=true` 本地不留文件），清掉的旧图若重新出现有服务端 checkMd5 + DB「已存在/永久拒绝」双重兜底，不会重复入库。
- **立即生效**：手动跑了一次同款清理——删 14989 条（7月4685 + 8月10304 + 更早无时间条目），留 4709 条（2026-09）。
- **验证**：py_compile 通过；exe 无需重编（uploader.py 从 repo 运行、不打包进 exe）；重启 GUI 实拍「已上传： 4709」。注意「已下载： 0」属正常——50 张煎蛋图用户已统一上传完，本地按策略删除。
- **提交**：见 git log（feat(tools) 上传台账每月清理）。

## 2026-09-14 煎蛋下载全链路验收通过 + 「已下载」计数器补上 jandan 文件夹

- **用户实测通过**：GUI 点「🥚 煎蛋下载」完整跑通——启动等待 18s → 昨日（2026-09-13）日报 p1 50 条 → 逐张下载 5~12s 间隔、中途自动休息 → 图片数达上限 50 停（候选 52），`JANDAN_RUN_END`，图落 `C:\Users\w\Downloads\jandan`（50 张）。仿人节奏实测符合设计，无 429/5xx。
- **用户报「下载数是 0」**：根因是 GUI「已下载」计数器只扫 TG 文件夹（`Downloads\tdl`），煎蛋图在 `Downloads\jandan` 没被算。改 `get_download_count()` 把两个文件夹都计入（`tools/gui.py`）。
- **验证**：重建 exe（dist 旧 exe 句柄已释放，直接覆盖编译成功），启动实拍「已下载： 50」「已上传： 19662」，自检行解释器/脚本目录正常，图标/按钮正常。
- **提交**：见 git log（fix(tools) 已下载计数含 jandan）。

## 2026-09-14 GUI 路径解析彻底修：BASE_DIR 向上探查 + 启动自检日志（用户报 Python312 找不到脚本）

- **用户报错**：`Python312\python.exe: can't open file '...\dist\tools\tdl_downloader\tdl_downloader_v2.py'`——解释器错（系统 Python）+ 脚本路径错（dist\tools 不存在），根因同一：exe 在 dist\ 里时 `.venv` 和 `tools\` 都在上一级，此前只修了 venv 一处、脚本路径仍按 `EXE_DIR\tools` 找。
- **改动**（`tools/gui.py`）：① 新增 `BASE_DIR` 探查：`EXE_DIR\tools` 存在用之，否则 `EXE_DIR.parent\tools`（exe 在 repo dist\ 内时命中 repo 根）；全部脚本/缓存路径从 `EXE_DIR` 改挂 `BASE_DIR`；VENV 查找挂 `BASE_DIR\.venv`（保留 EXE_DIR 二级回退）。② **启动自检**：GUI 起来就把「解释器」「脚本目录」解析结果打进工具日志，若 frozen 态回退到 exe 自身则打 ERROR 行——路径问题以后一眼可见，不用再猜 rc1。
- **验证**：14:34 重建（先 taskkill 占用的两个实例，其一为用户自己开的），启动实拍：自检行显示 `解释器=...\mouyu\.venv\Scripts\python.exe`、`脚本目录=...\mouyu\tools`，全对；标题栏图标/三按钮/计数（已上传 19565）正常。按钮点击链路留用户验收（窗口已留在桌面）。
- **提交**：见 git log（fix(tools) GUI 路径解析）。

## 2026-09-14 GUI 重新打包：标题栏图标修复 + exe 模式 venv 查找真 bug（用户点 TG下载失败暴露）

- **背景**：用户提醒"工具没重新编译+标题栏图标不对"。exe 是 9/6 打包的，本轮所有改动（三按钮/煎蛋入口）都不在里面；spec 的 `icon=` 只设置 exe 文件图标，gui.py 从没设过**窗口**标题栏图标（一直是 Tk 默认羽毛）。
- **改动**：① `tools/gui.py`：加 `ICON_FILE`（源码态=tools/icon.ico；onefile exe 态=PyInstaller `_MEIPASS` 解包目录）+ `root.iconbitmap`；② `木偶鱼工具.spec`：`datas` 打入 icon.ico（**spec 被 .gitignore 忽略，此改动只在本地磁盘，重新打包时仍生效**）；③ **真 bug 修复**：exe 模式下 `EXE_DIR/.venv` 不存在时代码回退成"拿 exe 自己当 python 解释器"，所有按钮必挂（用户点 TG下载 失败返回码 1 即此因）——改为再向上一级找 `dist/../.venv`（exe 在 repo dist/ 内时命中）。
- **重新打包**：PyInstaller 6.20.0（PATH），`pyinstaller --noconfirm 木偶鱼工具.spec`，新 exe 14:24 入 dist/ 并随 git 提交（exe 本身在 git 跟踪）。
- **验证**：启动新 exe 实拍确认：标题栏图标=木偶鱼 logo ✓、三按钮渲染 ✓；「按钮点击→子进程」这一环未实测完（用户正在用电脑，前台被 QQ/Edge 占用，CUA 点击/键盘注入抢不到焦点），但按钮要跑的命令 `[repo\.venv\python.exe, tools\jandan\jandan_scraper.py, --console-info]` 已在 venv 命令行原样跑通（14:09），解析逻辑逐级核对过。**用户点一下煎蛋下载即最终验收**。
- **提交**：见 git log（fix(tools) GUI 重打包+图标+venv查找）。

## 2026-09-14 GUI 第一行改三按钮：TG下载 / 煎蛋下载 / 统一上传（全部手动触发）

- **需求**：用户要在 GUI 里自己控制触发——第一行「开始下载/开始上传」改成三按钮：⬇TG下载（原 tdl 链不变）、🥚煎蛋下载（新）、⬆统一上传（原 uploader，扫全部 watch_folders 故名统一）。
- **改动**：① `tools/gui.py`：新增煎蛋按钮与 `start_jandan`（venv python 跑 `jandan_scraper.py --console-info`），三按钮互斥（一次只跑一个，防并发上传冲突），当前项变「⏹停止」可中途杀进程树，抽了 `_set_action_buttons` 统一文案/状态；「下载前清理缓存」复选框保留在同行右侧。② `tools/jandan/jandan_scraper.py`：新增 `--console-info`（控制台出 INFO 级逐请求进度，GUI 日志区可见，默认仍只有告警/汇总）+ 屏蔽 venv requests 启动告警（同 uploader 手法）。
- **验证**：venv python py_compile 双文件过；venv 实跑 `--console-info` 确认 INFO 进度流到 stdout（GUI 捕获的就是它）、无告警污染、HAVE 幂等跳过正常。**GUI 界面本身没开过实测**（用户可能正开着 GUI，双开会触发 auto_start 并发上传），用户重启 GUI 后点按钮即验。
- **运行时机（回答用户）**：煎蛋=点按钮触发；tasks/ 调度器每天 12:00 的 TG+上传链未动、不含煎蛋。
- **提交**：见 git log（feat(tools) GUI 三按钮）。

## 2026-09-14 抓取节奏调快：从"离谱慢"到"合理慢"（50 张 30-40 分钟 → 8-10 分钟）

- **用户反馈**：一分钟一张太离谱。参照系：真人浏览器打开日报页是几十张图秒级并行加载，旧参数（图 15-40s/张 + 每 8-14 请求长歇 1-3 分钟）只有真人强度的几十分之一，纯属过度保守。
- **新节奏**：图间隔 [15,40]→[5,12]s、API 间隔 [10,25]→[6,15]s、长歇每 8-14→15-25 个请求、长歇时长 [60,180]→[30,90]s。启动随机等待 [10,70]s 不变。
- **验证**：原速真跑 3 张，实测图间隔 5.6/6.6/9.4s、API 间隔 7.1/9.1/10.4s，节奏符合新配置；50 张全量一轮估算 8-10 分钟。
- **可再调**：想更快改 `tools/jandan/config.json` 的 `img_delay_range`/`delay-scale`，想回慢改回即可；熔断、退避、幂等去重等安全机制全部不动。
- **提交**：见 git log（chore(tools) 抓取节奏调快）。

## 2026-09-14 新云函数 weeklyGroupCleanup：转发群组图每周一自动清上上周及更早

- **需求**：status=3 转发群组素材（qqbot 滴灌池）每周一自动清理一次，删「上上周」的。
- **实现**（新建 `cloudfunctions/weeklyGroupCleanup/`，照 monthlyCleanup 模式）：
  - 定时触发 `0 0 3 * * 1 *` 每周一凌晨3点（腾讯 cron 星期域 **0=周日、1=周一**，查官方文档确认，与 Quartz 的 1=周日 相反）；年域必填共 7 域。
  - 删 `createTime` 早于**上周周一 00:00（北京时间）**的 status=3 图，累积式=「上上周」及更早，保留当前周+上周（与 monthly KEEP_MONTHS=2 口径一致），漏跑下周一自动补上；云存储文件一并删。
  - 避开多条件 where 丢条件的坑：只下推单条件 `where({status:3})`，createTime 内存过滤；主循环 **createTime 升序**取批——最老的排最前删完即前进，保留窗口内的新图沉底自然终止（monthlyCleanup 的取批没排序，豁免池>100 条时会空转到超时，本次没动它，仅留意）。
  - 白名单/dryRun/软超时/failedIds 防打转/存储批量删全部同 monthly 模式；日志关键词 `[WEEKLY_GROUP_CLEAN]`。
- **改动文件**：`cloudfunctions/weeklyGroupCleanup/{index.js,package.json}`（新增）；`README.md`（函数表+清理规则+部署清单+触发器+环境变量表 5 处）；`CLAUDE.md`（关键约定加 weeklyGroupCleanup 条目，AGENTS.md 是其软链）。
- **验证**：node --check 过；cutoff 函数 5 组日期单测全过（今天周一→09-07、周三/周日/下周一、2026 跨年边界）；cutoff 含北京时间偏移处理。**云端未跑**——需 DevTools 部署后 dryRun 实测。
- **下一步（需用户操作）**：DevTools 中右键 `weeklyGroupCleanup` →「上传并部署：云端安装依赖」，再右键 →「上传触发器」；然后控制台传 `{"dryRun": true}` 验证统计（免白名单）。若要手动真删/复用 monthly 的白名单，给该函数也配 `ADMIN_OPENIDS` 环境变量（不配只影响手动真删，定时触发不受影响）。

## 2026-09-14 煎蛋日报拿到全量：from=weixin 解锁分页（top10 → 50+/天）

- **用户反馈**：每天只有 10 来张太少，日报实际有 50+ 条。
- **根因**（前端 DailyDetail 源码实锤）：`hasMore = ... && (isLogin || isWeixinYesterday)`——分页是**登录墙**，未登录唯一例外是「微信来源(from=weixin) + 昨天日报」。服务端对普通请求一律无视 page 参数、page_size 钳到 10，只回赞数 top10。
- **实测**（4 探测，间隔 5-8s）：`from=weixin&page_size=50` 对昨天日报 p1 回 **50 条**、p2 回剩下 **2 条**（真分页，50+2=52=total）；对前天日期 weixin 无效（仍 top10）；不带 from 的昨天 p2 也仍 top10。
- **改动**（仅 `tools/jandan/jandan_scraper.py`）：① comments 请求统一带 `from=weixin`（对旧日期无副作用）；② page_size 20→50（仿前端）；③ `max_images_per_run` 30→50（一天全量一轮收完）；④ `max_api_pages_per_run` 25→10（全量态每日期仅 1-2 页，收紧更稳）。
- **验证**：真跑（cap 4、delay-scale 0.15）`PAGE_OK 2026-09-13 p1 50条`，新增 4 张全部下载有效，cap 正常熔断，其余已见秒跳过。
- **边界认知**：今天的日报明天才出现（reports 最新永远是昨天），所以"昨天+今天"窗口实际=最新一份全量 50+前一份 top10，正好够用；更老日期永远只有 top10（反正不回溯，无损失）。一轮全量约 50 图，原速 30-40 分钟。
- **提交**：见 git log（feat(tools) 煎蛋日报全量抓取）。

## 2026-09-14 煎蛋抓取器安全审计+加固（用户要求"先稳"）

- **探测定性**：① comments/reports 接口的 page/page_size 参数**被忽略**（p2 返回内容=p1，无论 page_size 10/20；reports 也只回 top10），疑似 CDN 缓存键不含查询参数——意味着每天实际只能拿到赞数 top10，且读请求大多打在 CDN 边缘不触源站（对防封反而是好事）；② 之前那个返回 text/html 的 gif 复测是真 404 死链，**不是限流**，图片侧无被打压迹象。
- **加固**（仅 `tools/jandan/jandan_scraper.py`）：① page_size 20→10（符合接口实际行为）；② 整页与已处理完全重复即停翻本日（`JANDAN_PAGE_DUP`），省掉分页无效的浪费请求；③ 目标文件已存在→`JANDAN_IMG_HAVE` 幂等秒跳过（状态文件丢失/重置也不会重复下载，顺带治了之前 WinError 183 重复下载报错的病根）；④ 图片连续失败≥5 次熔断装死（`JANDAN_IMG_BREAKER`，疑似被限流立即收手，阈值可配 `max_consecutive_img_fail`）。
- **原速实测**（不缩延迟，cap 1 图）：启动随机等 59s → 请求间隔 11.5s/20.1s/24.4s/39.7s → 6 个请求共 2.5 分钟；5 个已有文件全部 HAVE 秒跳过零网络请求；状态里 3 条 ok:False 脏数据被 HAVE 成功自愈为 ok:True。**节奏符合设计，比真人刷页面慢一个数量级。**
- **提交**：见 git log（fix(tools) 煎蛋抓取器安全加固）。
- **防封观察哨**：`grep JANDAN_BACKOFF\|JANDAN_IMG_BREAKER\|JANDAN_ABORT tools/jandan/logs/jandan.log`——偶发正常（网络波动/死链），连续多轮出现才说明被针对，届时把 config.json 的 delay 区间加大即可。

## 2026-09-14 新数据源：煎蛋无聊图日报慢速拟人抓取器（tools/jandan）

- **背景**：用户要求抓 jandan.net/new/daily（无聊图热门日报），尽量拟人防封、慢速静默滴灌。
- **侦察结论**：站点是 Vue SPA，真实数据接口免登录——`/api/v1/daily-hot/reports`（日期列表，近 ~41 天）→ `/api/v1/daily-hot/comments?date=&sort=vote_desc&page=&page_size=`（当日热门吐槽，`content` 内嵌 `<img src>`，图床 img.toto.im / img.wangmoyu.com）。robots.txt 只禁搜索引擎爬虫的 wp-admin/分类/搜索页，本工具走的接口不在禁区。
- **新工具** `tools/jandan/jandan_scraper.py`（requests 单依赖）：整轮固定真实 Chrome UA + 分请求类型拟真头（API 仿 axios / 图片仿 `<img>` 加载带同源 Referer）、Session 复用连接保留 cookie、间隔区间随机抖动（API 10-25s / 图 15-40s）、每 8-14 请求随机长歇 1-3 分钟、启动随机等待错开定时打点、429/5xx 退避重试后装死收手下轮续传、每轮滴灌上限（默认 30 图/25 API 页）。增量状态记 `cache/state.json`（seen 评论 id + done 日期，dry-run 不落状态）。产物落 `C:\Users\w\Downloads\jandan`。
- **接入**：uploader `watch_folders` 已加「煎蛋无聊图日报」目录；`.gitignore` 加 `tools/jandan/{cache,logs,config.json}`（脚本本体入库无秘密）。
- **验证**：py_compile 过；dry-run 验证接口解析/候选提取/上限逻辑（顺带修掉 dry-run 污染状态的 bug）；真跑下载 3 张（delay-scale 0.15 快速档）全部 PIL 校验有效（PNG 1024×1024 / JPEG 1024×1360 / 600×875）；状态文件正确（4 seen、0 done）。**默认慢速档未整轮长跑**（无必要，节奏参数就是纯 sleep）。
- **修坑记录**：① dry-run 会把评论标 seen → 改为 dry-run 全程不写状态；② 保存目录不存在导致写 .part 报 No such file → init 时 mkdir。
- **下一步**：把 `py tools/jandan/jandan_scraper.py` 挂进现有定时任务（跟 tdl/uploader 同批即可，自带随机启动等待不怕撞车）；首轮回溯约 40 天 ≈ 数轮跑完，之后每天只增量 1 天。质量过滤 `min_vote_positive` 默认 0（日报本身已按热度排序），想更挑可配。

## 2026-09-10 uploader 控制台日志降噪：逐张明细只进 upload.log，控制台只留汇总+告警

- **背景**：uploader 每传一张图控制台打一行 `✓ 文件名`（INFO），批量跑时刷屏，用户明确不需要逐张名字/时间。
- **改动**（仅 `tools/uploader/uploader.py`）：
  1. 日志分流：FileHandler 保持 INFO（明细全在 `logs/upload.log`），StreamHandler 降到 WARNING（控制台只出告警/错误）。
  2. `upload_image` 全部退出点返回状态：uploaded / duplicate / skipped / failed（原来返回 None）。
  3. 主循环统计：每文件夹一行 `共 N 张: 新增 X, 重复 Y, 跳过 Z, 失败 W`，结尾总计行。
  4. 屏蔽 requests 启动自检告警（`RequestsDependencyWarning: urllib3/chardet doesn't match`）：提示性、不影响功能，在引入 qcloud_cos 之前按消息 filterwarnings 过滤（告警类本身拿不到，只能按消息匹配）。
- **验证**：py_compile 过；grep 审计 upload_image 全部 11 个退出点均带状态返回，主循环对 None 兜底归 skipped；`simplefilter('error')` + 消息过滤下 `import requests` 无告警（过滤生效）；实际 import uploader 模块零告警输出。未真跑（会真传 COS，等下轮定时任务看控制台效果）。
- **提交**：70d9871 + d135841（tools/uploader 在 .gitignore 但文件本身已被跟踪，add 正常）。


## 2026-09-08 tdl 调用层优化：砍登录预检 + 统一 --reconnect-timeout 60s（每次任务少付一次握手税）

- **背景**：每次定时任务起 ~11 个 tdl 进程（1 预检 + 5 export + 5 dl），每个都付一次 MTProto 握手税（实测 1.5~30s 波动，慢在 tdl 冷启动握手+内部静默重连，默认退避上限 5m）。
- **改动**（仅 `tools/tdl_downloader/tdl_downloader_v2.py`）：
  1. 新增 `_tdl_base_args()`（--proxy + --reconnect-timeout 60s），收敛 5 处调用（chat ls ×2 / export ×2 / dl）；`tdl login` 交互命令保持原样。reconnect-timeout 收紧后，握手内部失败不再静默拖 5 分钟，由脚本外层阶梯统一重试。
  2. main() 去掉登录预检；export 失败时**懒诊断**——用缓存标志保证整轮只诊断一次（`check_tdl_login`），判为掉登录/网络不通则中止剩余频道，偶发失败则继续。
- **验证**：py_compile 过；真实 `chat ls` 带新参数 exit 0（1.3s）；check_tdl_login 完整跑通（第一轮 30s 超时、第二轮 1.3s 成——阶梯正常兜住慢握手）。**懒诊断路径未实测**（需真掉登录/断网窗口，下次遇到看日志：应只见一次「正在检查 tdl 登录状态」）。
- **遗留说明**：真正治本在网络层（固定专用节点、换抗 QoS 协议如 Hysteria2/Reality、选欧洲节点近 DC2），需用户在代理客户端侧操作。

## 2026-09-08 tdl 登录检查提速：递增超时 + SOCKS5 端到端探测（淘汰一刀切 30s×3）

- **背景**：登录检查经常 3×30s 全超时误报「代理不通」，但隔几分钟重跑 1.3s 就过——链路是波动不是挂了，白等 110s 还丢掉整次定时任务。
- **实测发现**（改动后现场跑出来的）：同一时段 `tdl chat ls` 一次 26.8s、一次 1.5s；裸 SOCKS5 隧道对 Telegram DC2 建连瞬时（0.00s）——慢在 tdl 自身 MTProto 冷启动握手，波动极大。30s 一刀切正好卡在波动带中间，所以时灵时不灵。
- **改动**（仅 `tools/tdl_downloader/tdl_downloader_v2.py`）：
  1. `check_tdl_login` 超时改递增阶梯 `[30, 60, 90]`（初版 20/45/75 现场 26.8s 被第一轮 20s 误杀，回调 30 保底一刀过）。
  2. 新增 `_socks5_e2e_probe()`：stdlib 裸 SOCKS5 握手对 Telegram DC2（149.154.167.51:443）建 TCP，8s 超时。用途：超时后探测——链路通则提示「tdl 握手慢」并下一轮加长超时；不通则后续轮次跳过 tdl 干等（纯探测等恢复），失败消息也更准（节点临时故障 vs 需登录）。
  3. 每轮开始先 `probe_proxy_port` 快速失败（代理客户端没开不进重试）。
- **效果**：快链路 1.5s 一轮过（实测）；慢链路（~27s）30s 内一轮过（实测 26.8s 那次在旧策略下会 52s 两轮过）；死节点 ~60s 内给出准确结论（旧 110s+模糊提示）。
- **验证**：py_compile 过；e2e 探测真实代理 True（0.00s）/死端口 False（2s）实侧过；完整 check 现场两跑：52s（20s 首轮误杀+26.8s 二轮成）→ 调 30s 后 1.5s 一轮过。**[30,60,90] 梯度的慢链路路径未复测**（等下次自然慢窗口）。

## 2026-09-08 tdl 下载器三修复：文件名归一化 / 文件停滞检测 / 坏文件黑名单（治 xinjingdaily 反复卡死）

- **根因（当天 4 次运行日志 + 缓存对质定位）**：xinjingdaily 增量批里有张转发毒图（msg 319102，file=6123176226865222252.jpg），tdl 下载它永远 0 字节挂死（转发媒体保留原始上传者 DC，疑似坏线路）；再被两个脚本缺陷放大——①export 的 file 字段是裸 unique_id，tdl 落盘自动加 `<chatid>_<msgid>_` 前缀，「已存在检查」拿两种格式求交集永远=0 → 26 张已下的图不被认账、expected_count 永远达不到、进度从 01:15 起卡在 319099 每次整批重来；②卡死判定靠 stdout 静默，但 tdl 停滞时进度条仍在刷新输出 → 自动剔除坏文件的逻辑从未触发，只能人肉杀进程。
- **改动**（仅 `tools/tdl_downloader/tdl_downloader_v2.py`）：
  1. 新增 `_strip_tdl_name_prefix()`（正则 `^\d+_\d+_`），已存在检查与循环内 need_download_count 均改为对归一化名集合 `cached_basenames` 求差/交。
  2. run_cmd 新增文件停滞检测（独立于 stdout 静默）：目录存在未完成 `.tmp` 且 `DOWNLOAD_STALL_TIMEOUT=90` 秒无新文件落盘记一次停滞，2 次即终止并走既有 `.tmp` 剔除重试；新文件落盘时重置。`finish_time` 达标后该检测关闭。
  3. 新增 `cache/bad_files_cache.json` 黑名单（`BAD_FILE_BLACKLIST_THRESHOLD=2`）：坏文件每次停滞计数+1，达阈值后 export 后直接过滤；黑名单剔除/计数均用裸名做 key。
  - 顺手：`-t` 并发上一轮已提为 `DOWNLOAD_THREADS=8`（b40106e）。
- **人工预置**：`bad_files_cache.json` 已直接写入 319102 毒图（count=3，今天三次运行实测失败），下次运行即干净跑通：32 张正常下载 → 进度推进过 319135，319102 永久牺牲。
- **验证**：py_compile 过；归一化 4 用例（带前缀/IMG_2528.PNG/无前缀/非图片文件）、交集匹配（.tmp 与导出文件不误伤）、黑名单阈值判定，全过。**端到端未跑**——下次定时任务观察：应出现「黑名单剔除坏文件 1 张」+「其中 N 张已存在」+ 无停滞卡死。
- **代价说明**：319102 那张图放弃入库（宁可少一张，不卡整个频道）；若以后疑似误杀，删 `cache/bad_files_cache.json` 对应条目即可重试。

## 2026-09-08 tdl 下载并发 -t 2→8，治 xinjingdaily 频道下载极慢

- **诊断**：xinjingdaily 总是下载极慢而其他频道秒下。排除三项——①文件体积（已下 26 张平均 118KB 共 3MB，与 woshadiao 109KB 同量级）；②登录/代理（同次运行登录检查 1.3s 过、woshadiao 4 张 1 秒下完）；③脚本反复杀进程（日志无 `[下载阶段] 无输出` 重启记录）。结论：Telegram 媒体按文件所在 DC 拉取，xinjingdaily 媒体所在 DC 与代理节点之间线路慢，频道媒体存放位置固定所以「总是慢」。
- **改动**（仅 `tools/tdl_downloader/tdl_downloader_v2.py`）：新增常量 `DOWNLOAD_THREADS = 8`，下载命令 `-t 2` → `-t str(DOWNLOAD_THREADS)`。原理：单连接吞吐有上限，多连接聚合带宽在慢线路上提升明显；代价是易触发 Telegram 临时限速，tdl 会自动退避，小文件场景风险可控。
- **验证**：py_compile 过、常量导入正常。**实际提速效果未验证**——待下次下载跑 xinjingdaily 时对比（此前 26 张/3MB 慢到需手动停）。
- **后续可选项**：若 -t 8 仍慢，用「切代理节点再下」判定是节点到该 DC 线路问题还是账号限速。

## 2026-09-08 tdl 登录检查加代理端口预探测，区分「代理没开」和「节点慢」

- **背景**：`check_tdl_login` 的 `tdl chat ls` 30 秒超时重试 3 次后只提示「代理可能不通」，分不清代理客户端没开（重试无意义，白等 100 秒）和节点瞬断（重试可恢复）。
- **改动**（仅 `tools/tdl_downloader/tdl_downloader_v2.py`）：
  - 新增 `probe_proxy_port()`：TCP connect 探测 `PROXY`（socks5://127.0.0.1:17891）端口，2 秒超时，host/port 从 URL 解析（缺省回退 127.0.0.1:1080）。
  - 超时分支：先探端口——不可达则立即返回 False 并提示「代理客户端未运行，请先启动」（不再空转 3 轮重试）；可达则继续重试，提示改为「节点/到 Telegram 链路慢」。
  - 连接异常（返回码非 0）分支：同样先探端口，不可达直接 fail-fast；可达才走原重试逻辑。
- **验证**：py_compile 过；probe 实测——真实端口 17891 返回 True、关闭端口 59999 返回 False、urlparse 三种格式（带端口/无端口/localhost）解析正确。未实测 30s 超时真实场景（需等节点瞬断时机）。
- **说明**：登录会话存本地不变，快慢反映的是当时「本地代理→节点→Telegram DC」链路健康度，检查失败≠未登录（代码注释已有，本次提示语更精确）。

## 2026-09-07 新增 monthlyCleanup：每月3号定时删「上上个月」及更早的图

- **需求**：按月删除图片，每月3号清理「上上个月」的（用户先说上个月、后更正为上上个月）。
- **改动**（新增 `cloudfunctions/monthlyCleanup/`，index.js + package.json，云函数零改动其他文件）：
  - **触发**：package.json `triggers` 定时器 `0 0 3 3 * * *`（每月3号北京时间凌晨3点），与 autoCleanup 每天2点错开。
  - **口径**：`yearMonth <= 当前月-2`（北京时间计算，**累积式**——漏跑下月自动补上，终态恒为保留当前月+上个月）；豁免 **status=3 转发群组**（qqbot `mouyu_forward.py` 的滴灌池，8-27 autoCleanup 同款豁免，查过转发插件确认 status=3 是长期复用素材不是一次性队列）。
  - **实现**：单条件 where 下推（避开多条件 where 丢条件的坑）+ status 内存过滤；存储文件 `deleteFile` 整批 100 个删（autoCleanup 是逐个删，这次批量更快）；50s 软超时保护（云函数上限 60s），超时剩余留给下次；整批全是删失败残留时停止防打转。日志带 `[MONTHLY_CLEAN]` 关键词。
  - **权限**：Timer 触发与 dryRun（只统计不删）放行；真删需 `ADMIN_OPENIDS` 白名单（缺省空名单=拒绝，fail-safe 同 deleteImages）。DevTools 控制台真删：`{"adminOpenid": "<白名单openid>"}`（控制台调用 OPENID 为空），且云端须先给 monthlyCleanup 配好 ADMIN_OPENIDS 环境变量（新函数默认无任何环境变量）。
- **修正（同日 8027cf7）**：初版白名单检查排在 dryRun 前面，导致部署后直接跑 `{"dryRun": true}` 返回「无权限操作」，与操作指引自相矛盾——已改为 dryRun 免白名单（只读统计无风险），真删仍需白名单。
- **文档**：README 云函数表+清理规则+部署步骤、API.md 第11节、CLAUDE.md 关键约定（顺手把状态机补上 status=3）。
- **验证**：node --check 过；cutoff 计算单测 6 边界全过（9月→07、10月→08、跨年1月→前年11月、3月→01、CST/UTC 日期临界）。**线上未部署未验证真实库**。
- **待办（人工）**：① DevTools 右键 `cloudfunctions/monthlyCleanup` → 上传并部署（云端安装依赖）；② 右键 → 上传触发器；③ 控制台先跑 `{"dryRun": true}` 看候选数，确认后再正式触发。存量「上上个月」前的图较多时首次真跑可能 50s 软超时，timedOut=true 就再手动跑一次即可。

## 2026-09-06 git 脱敏收尾：Gmail 邮箱历史重写 + 根目录 tdl-export.json 出库

- **背景**：全库脱敏审计——六组真实值（AppID/envId/两个 openid）pickaxe+逐树扫全历史零残留；但 a11c81f 之后 5 个提交作者邮箱是真实 Gmail（本机 git config 未改回，脱敏后新提交继续泄漏），根目录 tdl-export.json 因 .gitignore 规则带路径前缀漏网仍被跟踪（内容为 TG 消息元数据，无凭据，敏感度低）。
- **改动**：① 本机 `git config user.email` 改回 GitHub noreply（堵源头）；② 顺带 commit 遗留的 getRandomImage 轻量化改动（9-02 已验证）；③ .gitignore 规则去路径前缀 + `git rm --cached tdl-export.json`；④ `python -m git_filter_repo --email-callback` 重写 Gmail→noreply（先删 .git/filter-repo 旧 already_ran 标记避免交互卡死；提交信息里的旧 hash 引用自动同步，如 a11c81f→35f5bf8）；⑤ force push（8cd3ba6→75fff14）。
- **验证**：`git log --all --format='%ae|%ce'` 仅剩 noreply 一种；提交数 122 不变；`git ls-files` 无 tdl-export；工作区干净；GitHub 已强推成功。
- **注意**：GitHub 服务端旧 hash 对象或可短暂直链访问（邮箱敏感度低，不处理）；tdl-export 历史版本按用户确认不清理。

## 2026-09-06 工具「清理所有进程」→「打开面板」；qqbot 开机面板去误杀

- **需求**：工具内机器人日志面板与开机状态面板内容重复，且开机面板藏陷阱——`机器人控制台.vbs` 设计为关窗即跑一键停止.bat（bot+NapCat/QQ 全杀）。用户拍板：面板改纯展示（关窗不杀），工具里用不到的「清理所有进程」按钮换成「打开面板」。
- **改动**：
  - qqbot 仓库（b5eb89a）：`机器人控制台.vbs` 改 fire-and-forget（清 STOPPED 标志→弹面板→退出，GBK+CR-LF 重写），快捷方式描述同步，详见该仓库 WORKLOG。
  - `tools/gui.py`：`🧹 清理所有进程` → `📊 打开面板`；`_do_bot_clean`/`_run_bat_streamed`/`QQBOT_STOPALL_BAT` 死代码全删。**坑**：hidden 父进程（CREATE_NO_WINDOW）里 `cmd /c start` 弹的窗口不可见——必须对子进程直接用 `CREATE_NEW_CONSOLE` 才出真窗口（实测 Windows Terminal 弹出「QQ机器人 - 状态监控面板」）。
  - exe 重打包，根目录/dist 均已更新（打包时工具正开着锁文件，已关闭进程后换入，**用户需重开工具**）。
- **验证**：py_compile 过；CREATE_NEW_CONSOLE 弹窗实测出现面板标题；测试残留 status_dashboard 进程已清。
- **注意**：全量清退能力没有消失——qqbot 目录 `一键停止.bat` 仍在；工具里「停止机器人」仍是轻停（不动 NapCat/QQ）。

## 2026-09-06 exe 图标重制：白底细线鱼 → 透明底满格鱼（对齐灵感板观感）

- **需求**：「木偶鱼工具.exe 图标设置成和灵感工具一样大小」——灵感板.exe（`cc/兄弟你不死我怎么成神/`，桌面 lnk 解析目标）是满格像素画；旧鱼图标是**不透明白底方块**包细线圆环鱼，同尺寸下视觉小一圈。
- **改动**（`tools/icon.ico` + 重打包两个 exe）：边缘泛洪抠掉圆外白底（圆内白底是封闭域保留）→ 连通域分析清掉 77 个噪点碎块 → 内容居中放大撑满 256 画布（bbox 1,5,255,251）→ 多尺寸 ico（16–256 七档）→ pyinstaller 重打包，根目录与 dist 的 exe 均已更新，ExtractAssociatedIcon 回读确认新图已嵌入。
- **注意**：Windows 图标缓存可能让资源管理器短暂显示旧图；任务栏/重启资源管理器或改路径后即为新图。

## 2026-09-02 getRandomImage 轻量化：7天窗口下推DB+轻字段投影，冷调用快一个数量级

- **背景**：该函数（正式版路径）一直**全表拉取**过审图再在 JS 里过滤——8 页×100 条全字段顺序翻页（现 774 条会更多），探针实测冷调用 3.7s，库再涨迟早顶到函数超时上限，正式版会偶发 `system error`。
- **改动**（`cloudfunctions/getRandomImage/index.js`，取池逻辑重写，返回协议不变）：
  1. **7 天窗口下推 DB**：常规调用直接 `where({status:1, reviewTime:_.gte(窗口起点)})`，窗口内通常远小于全表（实测 214/774）；窗口为空仍回退整个过审池（保持旧语义，含 10 条缺 reviewTime 的老图——窗口查询天然排除、全量池天然包含）。
  2. **轻字段投影**：`.field({_id, url})`——客户端（`pages/index/index.js`）只消费 `_id`（seenIds/点赞/删除）和 `url/tempUrl`（显示），已逐处核对。分页 `limit 100→1000`（云函数端上限，实测单页拉全表 89ms，分页循环保留兜底）。调试分支（status:0）同样加投影。
  3. **顺带堵信息泄露**：旧版把整份文档返回前端（含 `uploaderOpenid`、`md5` 等字段，任何匿名用户可见）；新版只回 `_id/url/tempUrl`。
- **验证**（`@cloudbase/js-sdk` 匿名探针对真实库）：新旧窗口集合逐 _id 比对**完全一致**（214 条）；DB 窗口查询 1 页轻字段 40ms vs 旧 8 页全字段 500ms；首访全量路径 774 条集合一致、79ms；`reviewTime` 确认为数值时间戳（DB gte 与旧 JS 过滤同语义）。node --check 通过。
- **待办（人工）**：微信开发者工具里右键 `cloudfunctions/getRandomImage` → 上传并部署（云端安装依赖）。部署前线上仍是旧版。
- **注意**：早前探针抽样 3 条打印 reviewTime=undefined 是撞上了全库仅 10 条的无此字段老数据（无排序查询的自然序），**不是**字段类型问题——已用窗口内文档全字段复核为数值。

## 2026-09-02 开源脱敏：全历史重写清除环境ID/openid/appid，真实值改走本地配置

- **背景**：仓库确认对外公开（MIT），但历史里散布云开发环境 ID（两个）、开发者 openid（两个）、小程序 appid（两个）、TG 下载缓存（含频道号）——匿名登录 + 公开 openid 意味着任何人可读库甚至伪装管理员删库，必须清。
- **历史重写**（git filter-repo，备份 `../mouyu-pre-scrub-backup.bundle`）：replace-text 六组值→占位符；`tools/tdl_downloader/cache/md5_cache.json` 与 `__pycache__` 整体出历史（仅改缓存的两个空提交被剪，117→115）；作者邮箱→GitHub noreply。重写后全历史 grep 敏感串=0。
- **结构改造（防再泄漏）**：小程序 `app.js`、审核后台 `admin/admin.html`、审计脚本 `tools/db_dedup_check.js` 改读 gitignore 的本地配置（example 模板入库）；admin/addImage/deleteImages 白名单改读云函数环境变量 `ADMIN_OPENIDS`（缺省空名单=拒绝，fail-safe）；cosUploadHandler 的 fileID 环境 ID 改读 `ENV_ID` 变量、缺失跳过不写坏数据；gui.py 回退地址改读 `MOYU_ADMIN_URL`。`.gitignore` 补 `tdl-export.json`（TG 会话！）、`__pycache__/`、三个 config.local。
- **代价**：本地 md5 缓存被历史清理连带删掉（自动重建，云端 md5 查重兜底）；README 新增「本地部署配置」表。
- **待办（人工，重新部署云函数前必做）**：云开发控制台给 admin/addImage/deleteImages 配 `ADMIN_OPENIDS`、给 cosUploadHandler 配 `ENV_ID`，否则下次部署后管理操作会被拒、COS 触发器会跳过写库。旧部署未动，当前线上不受影响。
- **补记**：四项环境变量已配置+新代码已部署（16:53–16:54），匿名探测全绿（admin 真 openid isAdmin:true、伪造 COS 事件实测 ENV_ID 拼出真实 fileID 后清理）。`project.config.json` 的 appid 脱敏成 touristappid 后 DevTools 报「更改 AppID 失败」——真实 AppID 改放 `project.private.config.json`（DevTools 优先读、已出库+gitignore）。

## 2026-09-02 uploader 服务端重复图不删本地文件的根因修复 + 传前查重

- **现象**：日志报「✗ 该图片已存在，请勿重复上传」，但文件仍留在源文件夹，每轮重扫都会再撞一遍。
- **根因（两层）**：
  1. `uploader.py`：本地缓存查重（`md5 in cache`）会删文件，但服务端返回「已存在」走的是 `db_result['success']=False` 分支——只 error 日志，**不删文件也不记缓存**。
  2. 更深一层：上传顺序是「先传 COS → 再调云函数查重」，COS 触发器（cosUploadHandler）只按 fileID 去重（事件里拿不到 md5），而重复图每次上传的文件名带时间戳、fileID 必然不同——**重复图先落 COS 对象、触发器写一条新待审记录，之后才被 autoUpload 按 md5 拒掉**。即：库进重复待审图 + COS 落孤儿对象。
- **改动**：
  - `tools/uploader/uploader.py`：(a) md5 算出后、传 COS 前新增 `check_md5_on_server()`（调 autoUpload 新动作 `checkMd5`），查到重复/黑名单 → 删本地文件 + md5 记入本地缓存（file_id=None 的 marker）；(b) addImage 阶段返回「已存在/永久拒绝」的兜底分支同样删文件+记缓存（防其他通道竞态抢先入库）。查重调用失败/云函数未部署 → 放行走原流程，不卡上传。
  - `cloudfunctions/autoUpload/index.js`：新增 `checkMd5` 动作，查 images（status in [0,1,2,3]）+ md5_blacklist，口径与 addImage 完全一致。
- **验证**：py_compile / node --check 通过；check_md5_on_server 用桩 SCF 客户端单测 5 分支（库中存在/黑名单/新图放行/未部署 Unknown action/网络异常）全部符合预期。
- **待办（人工）**：autoUpload 云函数需再次在微信开发者工具上传部署（上午部署的版本不含 checkMd5；部署前 uploader 自动降级为老流程——重复仅本地文件暂留，不会再进库）。存量库里经审计无重复（见下一条），无需清理。

## 2026-09-02 全库 md5 判重审计：0 组重复，「存量重复」系 _id 前缀误读（虚惊）

- **起因**：上午修完 status=3 查重口径后，我汇报"库里 24 张 status=3 有同图重复入库（同 md5 前缀、不同 key）"，用户要求清理存量。
- **审计结果**（`@cloudbase/js-sdk` 匿名登录全量翻页，1100 条）：md5 重复组 **0**、fileID 重复组 **0**、空 md5 0 条；47 张 status=3 的 md5 两两不同。**库里没有重复图，无需删除。**
- **误判根因**：当时按 `_id[:8]` 分组当成了 md5 前缀——实际那是 TCB 自动 id 的**批次前缀**（同批/同通道入库的文档共享，全库仅 `3dcd4ae6/a9defcfd/10b550da/4c2f81c7` 等寥寥几种，和内容无关；例：`3dcd4ae6…` 开头 5 条的 md5 为 `00e58570/2c76c3a0/c7de0f7b/02460ff2/3d6d9bd2…` 各不相同）。qqbot WORKLOG 早前已记过同一次虚惊（"前缀只是上传者/批次标识"），这次又踩——**判重只认 md5/fileID 字段，永远别拿 `_id` 前缀当指纹**。
- **顺带确认**：admin.html 上午的 `in([0,1,3])` 查重改动已随「批量上传→重新载入」重构整块移除（admin 端不再上传，无影响）；线上 md5 查重实际只剩 autoUpload/addImage 两个云函数——**用户已于当日重新部署完成**，status=3 查重口径全量生效。
- **沉淀**：新增 `tools/db_dedup_check.js`——全库 md5/fileID 判重审计，默认只读，`--delete` 才按"bot已发 > status3 > status1 > status0、同级取早"保留一条并走 deleteImages 云函数硬删（删前写 dedup_backup.json）。依赖 `npm i @cloudbase/js-sdk`，本次实测通过（node 24 直跑，注意脚本需 process.exit，js-sdk 有后台定时器不退出）。

## 2026-09-02 修复 admin 全列表「加载失败」：CDN latest SDK 3.9.0 破坏性更新，锁版 2.32.0

- **现象**：admin 所有图片列表 tab（待审核/已通过/转发群组/已拒绝）全显示「加载失败」，但顶部统计数字正常。用户怀疑是当天「批量上传→重新载入」改动删代码导致。
- **定位**（IAB 实测复现）：错误真实信息为 `Invalid order format`——`db.collection().orderBy(字段,'desc')` 被服务端拒绝；不带 orderBy 的 count()（统计）正常，不带 orderBy 的 get() 也正常。根因：`cloudbase-js-sdk` CDN 的 `/latest/` 链接近期切到 **3.9.0**，该版把排序序列化成 `{字段:-1}` 的新协议，老环境服务端不认（已下载 3.9.0 与 2.32.0/3.8.2 的 bundle 对比确认 orderBy 实现不同）。与删上传代码无关（diff 复核：删除行全部在上传功能块内）。
- **修复**（`admin/admin.html`）：
  1. SDK 引用 `/latest/` → **锁定 2.32.0**（npm release-v2 稳定线，保留注释说明为何必须锁版）。
  2. 两个 catch（loadImages/loadBatchImages）的「加载失败」改为带上 `err.message`，下次一眼能看出原因。
- **验证**（IAB 浏览器真实点击/调用）：待审核网格 2 张、已通过 100 张+3 个日期分组、转发群组 47 条（与统计一致）、重新载入按钮刷新列表+统计（验证期间待审核 2→3 实时反映 uploader 新上传）。
- **提醒**：凡是引用 `static.cloudbase.net/cloudbase-js-sdk/latest/` 的页面（包括以后新写的）都会踩同一个坑，一律锁版本号。exe 直出磁盘 admin.html，强刷即生效，无需重打包。

## 2026-09-02 admin 批量上传 → 重新载入

- **需求**：图片上传实际走 uploader.py（COS 直传），admin 页里的批量上传是冗余功能，改成一键「重新载入」——刷新顶部统计数量 + 当前 tab 的图片列表。
- **改动**（`admin/admin.html`）：
  - tab 栏「批量上传」→「🔄 重新载入」按钮（紫色强调样式，非 tab，不切页），点击调用新增 `reloadAll()`：`loadStats()` + 按 `currentTab` 刷新对应列表（pending→`loadBatchImages`，passed/forward/rejected→`loadImages`，qrcode→`loadQRCode`，monthDelete→`loadMonthList`）。
  - 整块移除上传功能：uploadTab HTML（拖拽区/预览/开始上传）、`setupDropZone/handleFiles/renderPreview/removeFile/clearPreview/calculateMD5/startUpload` 全部 JS、`selectedFiles` 变量、`drop-zone/preview-item/upload-actions` CSS、spark-md5 CDN 引用。二维码上传（`saveQRCode`，走 uploadFile 云函数）是独立逻辑，保留未动。
  - `switchTab` 增加 `currentTab` 跟踪（初始 'qrcode'，与 HTML 默认 active 一致）。
- **验证**：内联 script `node --check` 通过；div/button 标签配平（112/112、35/35）；本地 http.server 起服 curl 确认页面含「重新载入」且无批量上传残留；无任何对已删符号的悬空引用（grep 全空）。
- **注意**：admin.html 由本地工具（exe 内嵌 server，no-store）直出磁盘文件，无需重打包；浏览器强刷即生效。若当时 9000 端口的旧服务被误杀，点工具里「打开审核」会自动重启。

## 2026-09-02 md5 查重补上 status=3（转发群组）口径

- **问题**：一张图被勾成转发群组（status=3）后，三条上传通道的 md5 查重都不含 3——同图可再次入库（admin 批量上传查 {0,1}，autoUpload/addImage 云函数查 {0,1,2}）。qqbot 群收集与 admin 手动互查时都会漏。
- **改动**：`cloudfunctions/autoUpload/index.js`、`cloudfunctions/addImage/index.js` 查重改为 `in([0,1,2,3])`；`admin/admin.html` 批量上传查重改为 `in([0,1,3])`——status=2（拒绝）在 admin 端**有意**保持不拦（被拒的图允许手动重传），收集端云函数仍拦 2（自动管线不收死图）。
- **未动**：`cosUploadHandler`（COS 事件兜底通道，事件里拿不到 md5，只能按 fileID 去重）。
- **验证**：三个文件语法检查通过（node --check / 内联 script 提取检查）。
- **待办（人工）→ 已完成（当日）**：autoUpload、addImage 两个云函数已在微信开发者工具重新部署，云端生效；admin.html 由本地工具直出（no-store），强刷即生效。已入库的历史重复不追溯，仅拦新增——后经全库审计确认历史本就无重复（见顶部条目）。

## 2026-08-30 云开发到期迁移预案（mouyu env → july env）

- **产出**（**预案未执行**，触发条件=云开发套餐到期不续）：
  - `docs/migration-cloudbase-to-july.md`：完整迁移方案。核心拓扑已核对（2026-08-30）：mouyu env `MOYU_ENV_ID_PLACEHOLDER`（appid touristappid，桶 `636c-...-1414730090` ap-shanghai）→ july env `JULY_ENV_ID_PLACEHOLDER`（appid JULY_APPID_PLACEHOLDER，西瓜太浪hd）
  - 关键决策：①mouyu 6 集合迁入加 `mouyu_` 前缀（july 有同名 `users` 集合，必冲突）②fileID 全量改写（`cloud://env.bucket/key` 双变化，images 的 fileID+url 两字段）③COS 服务端桶到桶 copyObject（不落本地）④保留 _id（qqbot mouyu_state 不重推）⑤只增不删→回滚=各端 env 指回旧环境
  - `tools/migration/`：4 个可直接跑的 Node 脚本（01 导出+fileID映射 / 02 桶拷贝带断点 / 03 导入加前缀改fileID幂等 / 04 对账验证），全部支持 --dry-run；依赖 `npm i`（@cloudbase/node-sdk + cos-nodejs-sdk-v5）；config.json 放真实密钥已 gitignore（模板 config.example.json）
  - 代码改动清单（集合改名波及面）已列进方案 §5.1：13 云函数 + admin.html + qqbot mouyu_forward.py(L77 集合路径) + uploader config + gui/tdl 的 ADMIN_URL
- **验证**：4 脚本 node --check 通过；json 模板可解析。未连真实环境跑（按需求"现在不用"）
- **执行前置**（方案 §0）：两小程序同主体确认、july 默认桶名/地域查填、密钥有 TCB+COS 权限、旧环境到期≥7 天

## 2026-08-30 admin 审核新增十六宫格

- **改动**（`admin/admin.html`）：宫格下拉新增「十六宫格 (16张)」，按钮文案映射表加 `16:'十六'`。列数固定 4 列不动，16 张即 4 行，`.limit(gridSize)` 原本就参数化，无其它改动。
- **验证**：内联 script 语法检查通过；两处标记 grep 确认。
- **修复**（`tools/gui.py` + 重建 exe）：用户反馈「新打开的页面没有十六宫格」——排查为**浏览器 heuristic 缓存旧 admin.html**（服务端文件与 curl 实测均已是新版）。`_QuietAdminHandler` 加 `Cache-Control: no-store` 响应头，本地服务不再被缓存，以后改 admin.html 即点即新。模拟验证 no-store 生效 + 内容含十六宫格，exe 重建。用户侧需：关旧工具开新 exe + 浏览器 Ctrl+F5 强刷一次。

## 2026-08-28 工具加机器人控制三按钮 + 日志左右分屏

- **改动**（`tools/gui.py` + 重建 `木偶鱼工具.exe`）：
  - 第三行按钮：🤖 启动机器人 / ⏹ 停止机器人 / 🧹 清理所有进程（互斥禁用，后台线程执行，过程写机器人日志面板）
    - 启动 = 删 `logs\STOPPED` + NapCat 不在才经计划任务拉起（在跑则跳过，防重启 QQ 触发风控）+ 8080 未监听才 wscript `silent_start_bot.vbs`
    - 停止 = 写 STOPPED + 杀 8080 监听 python 及所有 cmdline 含 bot.py 的 python（含历史残留实例），**不动 NapCat/QQ**
    - 清理 = 跑 qqbot `一键停止.bat /auto`（bot + NapCat/QQ + 看门狗暂停，GBK 输出流式回显）+ 兜底清 bot.py 残留
  - 日志区改左右分屏（`ttk.PanedWindow`）：左侧工具日志原样；右侧机器人日志 = 每秒 tail `qqbot/logs/bot.log`（UTF-8 解码、剥 loguru ANSI 色码、打开回看末 8KB、超 10MB 轮转自动重置、3000 行封顶），与状态面板同源，bot 由谁启动都能看
  - 窗口 800x600 → 1000x620
- **验证**：py_compile 通过；只读探测单测（8080 监听=True、NapCat=True、枚举到 2 个 bot.py 含残留旧实例）；GUI 冒烟（分屏两面板就位、botlog 实时追到当前秒日志、无 ANSI 残留、半截首行已跳过）；exe 重建 → 覆盖根目录 → 5 秒存活冒烟通过
- **注意**：本机 Python 子进程 text 模式默认 UTF-8，而 netstat/tasklist/wmic 输出 GBK，`subprocess.run(..., text=True)` 会解码崩——所有系统命令捕获显式 `encoding="gbk", errors="replace"`

## 2026-08-27 审核三态勾选框 + 转发群组分类 + 工具改开本地后台

- **改动**（`admin/admin.html`）：
  - 图片状态机新增 **status=3 转发群组**：不进小程序随机池（getRandomImage 只查 status=1）、autoCleanup 不删它（只删 2/0）、云函数零改动（review/getList 按传参工作）
  - 宫格审核勾选框**三态循环**：空 → 填满(绿,过审 status=1) → 打勾(橙✓,转发 status=3) → 空；`selectedMap` 值从 bool 改 0/1/2；勾选框 24px→30px 加大
  - 批量按钮文案改「填满过审，打勾转发，未选删除」+ 颜色图例；全选 = 全部填满 / 再点清空
  - 新 tab「转发群组」（已通过后面）：复用 `loadImages(3)` 通用列表，含通过(转回已通过)/删除/批量删除/预览；顶部统计栏加转发群组计数
  - 顺手修复：已拒绝 tab 的「通过」按钮此前误刷待审核列表（`reviewImage` 增加 `fromStatus` 参数；批量操作改用 `reviewImageRequest` 统一刷新）
- **改动**（`tools/gui.py` + 重建 `木偶鱼工具.exe`）：
  - 「打开审核」改为内置 ThreadingHTTPServer（localhost:9000 serve `admin/` 目录）后打开 `http://localhost:9000/admin.html`；admin.html 缺失回退托管版；端口被占则复用现有服务
  - **修复 windowed exe 下 ERR_EMPTY_RESPONSE**：console=False 的 exe 里 sys.stderr 为 None，SimpleHTTPRequestHandler 每请求写访问日志抛异常掐断连接（用户实测浏览器 ERR_EMPTY_RESPONSE，curl/python 控制台正常所以先前未暴露）。覆写 `_QuietAdminHandler.log_message` + `_QuietAdminServer.handle_error` 静默，serve 线程加异常兜底日志；stderr=None 模拟复现并验证修复（200 OK），exe 已重建
- **验证**：inline script node 语法检查通过；mock 测试壳浏览器实测三态/统计/tab，用户人工确认点击正常；本地真实后台 openid 登录读数 待审核194/已通过587/转发0/已拒绝0；gui 本地服务单测（起服务/页面200含转发群组/复用）通过；exe 重建冒烟（进程存活）通过
- **注意**：线上托管版 admin.html 仍是 7-26（a39af08）旧代码，无本次新功能，用户决定暂不管；`tdl_downloader_v2.py` 内 ADMIN_URL 仍指托管版（仅日志提示用），未改
- **提交**：`feat(admin)` 三态+转发群组、`feat(tools)` 本地审核链接+exe

## 2026-07-26 换号后封装登录/加群 + 缓存清理拆分 + 八宫格十二宫格

- **背景**：tdl 换 Telegram 账号，新会话写入 default namespace，社群需重新加。
- **改动**（`tools/tdl_downloader/tdl_downloader_v2.py`，提交 `70a74c5`）：
  - CLI 重构：`sys.argv` -> argparse
  - `--login [desktop|code|qr]`：清理残留进程后调起交互式登录，完成后自动验证（实测 1.3s 判定已登录）
  - `--check-channels`：用 `chat ls -o json` 对比 CHANNELS 配置，列出已加入/未加入；未加入输出 t.me 链接（tdl 无 join 命令）
  - 缓存清理拆分：原「清理缓存 y/N」拆为 1.清md5_cache 2.清progress_cache 3.全清 N.保留；默认保留，去重与进度解耦
- **改动**（`admin/admin.html`，提交 `a39af08`）：
  - 八宫格长图截断：`clampLongImage` 在 onload 按原图比例判定，长图（高>宽×1.8）内联设 max-height 截断，短图原比例不拉伸
  - 审核模式下拉新增「十二宫格 (12张)」，4列×3行，按钮文案三档映射
- **数据状态**（重要）：用户误勾清理缓存导致 md5_cache 从 22275 条清空到 277 条，progress_cache 从 5 频道变 2 频道。用户选择不恢复 git 历史，从头累积。git 历史的 22275 条仍可恢复（如需）。
- **待验证**：`--check-channels` 真实运行（下载进程占用数据库锁，未实测解析）；换号后重新下载已触发，部分频道全量重下。
- **下一步**：等下载结束后实测 `--check-channels`；观察新去重 size 预筛在真实流量下的效果。

## 2026-07-09 tdl_downloader 三项修复 + 八宫格截断调整

- **改动**（`tools/tdl_downloader/tdl_downloader_v2.py`，提交 `ebd0650` 已 push）：
  1. **看门狗误杀修复**：批量跳过重复文件时 tdl 不写新文件、stdout 只输出被过滤的进度条，看门狗两个进展信号同时失效被误判卡死。`_read_process_output` 新增 `last_activity_time`（含被过滤行），看门狗优先用进程活跃度判断；重试超时不再降到 15s，统一 60s；删除无用 `NO_OUTPUT_TIMEOUT_RETRY`。
  2. **登录检查误判修复**：原用 `chat export --with-content` 拉内容验证登录，限速被误判为未登录。改用 `chat ls`（只列对话不拉内容）；严格三分法（not authorized 才判未登录，其它失败重试 3 次间隔 5s，超时 60s->30s）；提示语区分未登录 vs 限速。实测 1.8s 判定。
  3. **去重 size 预筛**：缓存新增 `size` 字段 + `size->[md5]` 索引。size 在缓存从未出现 -> 必为新图免算 MD5 直接入库；size 命中候选 -> 算 MD5 确认。基于"文件相同->size必相同"逆否命题，老缓存缺 size 时兜底回填。单元测试 4 场景全过。
- **改动**（`admin/admin.html`，**未提交**）：八宫格缩略图从 `aspect-ratio:1;object-fit:cover` 改为 `max-height:300px;object-fit:cover`，只截断超长图，普通图完整显示不影响审核。点击放大看原图（已有 modal）。仍待用户确认效果后提交。
- **验证**：去重逻辑单测 4 场景全过；登录检查实测 1.8s 判定已登录；py_compile 通过。
- **下一步**：admin.html 八宫格改动待用户确认效果后提交；其它工作区改动（tdl-export.json / md5_cache.json / uploader 等）非本次范围，未动。

## 2026-07-08 取消每日定时任务邮件 + 修复八宫格长图拉长

- **改动**：
  - `.github/workflows/daily-job.yml`：注释 `schedule` cron，仅保留 `workflow_dispatch` 手动触发 -> 不再每天自动跑、不再发成功/失败邮件。
  - `admin/admin.html`：`.batch-review-item img` 加 `aspect-ratio:1; object-fit:cover`，长图不再无限拉长；点击放大（`openPreview` modal，已有）看完整原图。（注：此方案后于 07-09 改为 max-height 截断，见上条）
- **提交**：`bfc4d3c`（已 push master）。
- **验证**：CSS 改动复用 `.grid-item-large img` 已验证模式；放大 modal 代码已存在无需新增。
- **下一步**：无。其它工作区改动（tdl-export.json / md5_cache.json / uploader 等）未提交，保持原样。

## 2026-06-15 初始化
- 项目 AI 配置初始化：CLAUDE.md + AGENTS.md 软链 + WORKLOG 规范接入
- 改动文件：CLAUDE.md, AGENTS.md(软链), WORKLOG.md

# 组织层设计：合集（collections）——概念成型第四阶段（设计稿，暂不实施）

> 状态：**仅设计，未落地**。本文档占住概念位：内容越成熟，越需要一个组织内容的中间层（对应剧项目「集」的层级）。实施前先过一轮需求讨论。
> 上游背景：WORKLOG 2026-11-16 概念成型重构 P0-P2（配置中心/角色层/审核工作流层）已落地代码。

## 1. 概念定位

木偶鱼内容目前是**原子**的：`images` 表一张张随机分发。运营动作只有「维护一个随机池」。
组织层引入「**合集**」（collection）概念后，运营升级为「**策划**」：

- 节日专题（如「年会摸鱼特辑」）
- 系列连载（如「猫咪每周速报」）
- 来源聚合（如「煎蛋精选」「群友投稿top」）

原子的图不删不改，只是**多挂一个组织维度**——合集是视图，不是容器。

## 2. 与 status=3（转发群组滴灌池）的关系

status=3 现在是 qqbot 滴灌池：weeklyGroupCleanup 按周清、qqbot 定时取用。它本质上已经是一个**隐式的合集**（「转发群组素材」），只是用魔法值承载、按时间窗治理。

演化路径（不急，分两步）：

1. **第一步（本设计不实施）**：保持 status=3 原样——它的治理逻辑（周清/豁免）跑得好好的，不要为概念而动。
2. **第二步（未来）**：当出现第二个「按用途取图」的场景时，把 status=3 收编为内置合集 `_forward_group`（或 `builtin: true` 的合集文档），weeklyGroupCleanup 改为按 collId 治理。**触发条件：第二个消费场景真实出现，才动手。**

## 3. 数据模型

### collections 集合

```
{
  _id: "<auto>",
  slug: "newyear-2027",        // 短标识，URL/接口用，唯一
  name: "年会摸鱼特辑",          // 展示名
  description: "...",           // 一句话说明（可选）
  coverFileID: "cloud://...",   // 封面图（可选，取合集中一张或单独传）
  status: 1,                    // 0 下线 / 1 上线（复用 images 的状态机语义）
  sortWeight: 0,                // 排序权重（可选）
  builtin: false,               // 内置合集（如未来收编 status=3 的 _forward_group）
  createTime, updatedAt
}
```

### images 增量字段

```
collId: "<collections.slug 或 _id>",   // 可空 = 不属于任何合集（历史图全空，零迁移）
```

- **只加字段，不改存量**：历史图 collId 为空，getRandomImage 全局模式照旧。
- 一图多合集怎么办：**第一版不做**。真需要时加 `collIds: []` 数组字段，接口形状不变。

## 4. 接口草案

### getRandomImage 扩展（唯一分发口，保持单口纪律）

```
action 参数不变，event 增加可选:
  collId: "newyear-2027"    // 传了 → 池子从全局换成该合集（status=1 且 collId 匹配）
                            // 不传 → 现状行为，零影响
```

- 合集内为空 → 返回 `noMore: true`（前端展示空态，不回退全局——策划语义要纯净）。
- 权重策略（laughCount 权重）不变，池子换了、公式不换。

### admin 云函数新 action（合集管理）

```
listCollections / setCollection(slug, name, ...) / removeCollection(slug)
setImageColl(imageId, collId|null)     // 策展动作：把图挂进/摘出合集
```

### qqbot 消费侧接口草案（第二步才谈）

qqbot 滴灌现在直接消费 status=3。未来若收编为合集：

```
qqbot → SCF Invoke getRandomImage { collId: "_forward_group", count: N, excludeIds: [...] }
```

好处：滴灌池的分发也走唯一口，权重/去重逻辑复用；weeklyGroupCleanup 从「按 status 清」变「按合集清」。
**代价**：qqbot 仓库要同步改取用逻辑 + 加 uploaderToken 同源的令牌。第二步启动时再立项。

## 5. 实施顺序（未来真要做时）

1. 建 collections 集合 + images.collId 字段（零迁移，空 = 现状）
2. getRandomImage 支持 collId（全局模式行为零变化）
3. admin 云函数五个管理 action + admin.html「合集管理」tab
4. （可选）小程序端专题入口——前端 UI 另起讨论，本文档不覆盖
5. （远）status=3 收编为内置合集，qqbot 改走统一分发口

## 6. 明确不做

- 标签/专题作为独立概念——合集够用，标签系统等真有检索需求再说
- 一图多合集（collIds 数组）——第一版明确单挂
- 存量图打标迁移——运营按需逐张挂，不做批量回溯

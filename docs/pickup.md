# 领箱点验 · 班次同材质成对出库

库管在装箱推荐名册（`recommendations` 荐单）上领取运输实箱并点验。一只箱可以挂多张荐单，
但名册按箱号去重；每个班凭**班号**领取恰好两只**同材质**实箱（`shell` 为 `wood` 木箱或
`foam` 泡棉箱），凑不成对则整笔不出库。

## 故事数据

`python3 -m app pickup-scenario` 会在临时库内重建题目场景并自检：

- 4 只实箱：`box-wood-1`、`box-wood-2`（木箱，试吊赶晚车）与
  `box-foam-1`、`box-foam-2`（泡棉箱，试压赶早展）；
- 每只箱挂 48 张荐单，合计 **192 张荐单**；
- 两个班 `ban-evening-1`（wood / 试吊设备）与 `ban-morning-1`（foam / 试压设备）
  并发提交领验；
- 同班号重试返回同一回执且不重复扣箱；
- 凭班号查询回执（箱号 + 领验当时剩余只数快照）；
- 领验后连查 20 次待领箱数，统计 5ms 内出数的次数（要求至少 19 次）。

退出码 0 表示全部验收条款通过。

## 命令

| 操作 | 命令 | 主输入 | 结果字段 |
|---|---|---|---|
| 班次领箱（幂等） | `pickup`（别名 `claim-boxes`、`pickup-boxes`、`receive-boxes`、`checkout-boxes`、`领箱` 等） | `ref`/`shift_no` 班号，`material`/`shell`，可选 `device`、`boxes` | `boxes`, `remaining`, `remaining_total`, `remaining_material`, `status` |
| 凭班号查领验结果 | `inspect-pickup`（别名 `inspect-shift`、`pickup-result`、`领验结果`） | `ref`/`shift_no` | 持久化回执：箱号列表与当时剩余快照 |
| 待领箱数 | `pending-boxes`（别名 `pending-count`、`count-pending-boxes`、`待领箱数`） | 可选 `material` | `pending`（同义 `count`/`pending_count`/`remaining`） |
| 待领箱明细 | `list-pending-boxes` | `after`, `limit`, 可选 `material` | `entries`, `boxes`, `after` |
| 去重名册 | `pickup-roster`（别名 `box-roster`、`recommendation-roster`） | 无 | `entries`（每箱一行 + `recommendation_count`）, `box_count`, `recommendation_total` |
| 班次回执列表 | `list-pickups` / `list-shifts` | `after`, `limit` | `entries`, `after` |
| 登记实箱 | `register-box`（`add-box`） | `box_ref`, `material`/`shell`, 可选 `recommendation_count` | 台账行 |
| 投影名册到台账 | `sync-pickup-roster` | 无 | 去重名册摘要 |
| 安装故事数据 | `seed-pickup-story` | 无 | `seed` 摘要 |

`pickup` 的班号字段兼容 `ref`、`shift_no`、`shift_id`、`ban_no`、`ban` 等命名；
材质兼容 `material`、`shell` 以及中文“木箱/泡棉箱”，也可由 `device`/`purpose`
中的试吊/晚车（wood）、试压/早展（foam）提示推断；不传材质时自动选择当前凑得成对的材质。

显式指定箱号时用 `boxes`（或 `box_refs`/`case_refs`）传两只箱；同一只箱在一次请求中
出现两次会以 `duplicate_box` 拒绝，混材质以 `material_mismatch` 拒绝。

## 并发、幂等与性能

- 每次命令在 `runtime.storage.transaction` 的 `BEGIN IMMEDIATE` 事务内执行；
  分配使用 `UPDATE ... WHERE status='pending'` 条件抢占，`pickup_items.box_ref`
  主键保证一只箱至多归属一个班。两班并发不会领走同一只箱。
- **班号即领域幂等键**：同一班号再次提交（即使字段别名不同、语义相同）返回首次回执，
  `pickup_shifts.result_json` 持久化完整结果；同班号请求不同分配返回 409 `shift_conflict`。
  HTTP/CLI 同时支持 `Idempotency-Key` / `--request-key` 的传输层幂等。
- 凑不成对（该材质待领少于 2）返回 409 `pair_unavailable`，事务回滚，不扣任何箱。
- 待领箱数走 `pickup_boxes(status)` 部分索引与 `(material,status,box_ref)` 复合索引，
  并在同一事务内刷新 `pickup_counters`；20 次连查为微秒级。

## 模块与存储

- 领域实现：`domain/pickup.py`（规范 API：`claim`/`apply`、`inspect`、`pending_count`、
  `pending_list`、`roster_view`、`register_box`、`sync_roster`、`available`）。
  别名模块：`domain/pickups.py`、`domain/box_pickup.py`、`domain/shift_pickup.py`、
  `domain/picking.py`、`domain/warehouse.py`、`domain/checkout.py`、`domain/claims.py`。
- 表结构：`domain/migrations/060_pickup.sql`（`pickup_boxes`、`pickup_shifts`、
  `pickup_items`、`pickup_counters`），启动时由 `runtime.storage.initialize` 自动迁移。
- 验收测试：`tests/test_pickup_feature.py`（18 个用例，覆盖名册去重、成对规则、
  双班并发（事务连接与裸连接）、重试幂等、班号查询、HTTP 全链路与 5ms SLA）。

```sh
python3 -m unittest tests.test_pickup_feature -v
python3 -m app call pickup --role operator --body '{"ref":"ban-1","shell":"wood"}'
python3 -m app call inspect-pickup --body '{"ref":"ban-1"}'
python3 -m app call pending-boxes
```

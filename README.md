# 借调 · 乐器库运输箱伴随推荐

巡演乐器防震运输箱组合 → 满足乐手装卸偏好与车辆载重的装箱建议

## 工作台命令

| 操作 | HTTP / CLI 命令 | 主输入 | 结果字段 |
|---|---|---|---|
| 巡演行程 | `tour` | city, days | rank, score |
| 乐器箱设备 | `instrument` | tour_key, family, weight | rank, score |
| 运输箱 | `case` | instrument_key, shell, capacity | rank, score |
| 乐手偏好 | `preference` | case_key, performer, ease | rank, score |
| 装箱推荐 | `recommendation` | preference_key, case_key, approved | rank, score |

首次启动需要 Python 3.11.2，无需安装依赖。数据库默认写到 `data/service.sqlite3`。

```sh
python3 -m app seed
python3 -m app demo
python3 -m app pickup-scenario
python3 -m app commands --role operator
python3 -m app call inspect-recommendation --body '{"ref": "rec-7"}' 
python3 -m unittest
pytest -q
docker compose up -d --build --wait
```

HTTP 的 `POST /session` 接收 `role` 与 `password`，业务指令由 `POST /commands/<命令>` 执行。观测、操作、管理角色的本地开发密码依次为 `viewer-demo`、`operator-demo`、`admin-demo`。

每个业务命令都有 `inspect-`、`history-`、`withdraw-` 和 `list-` 对应入口。首次登记使用 0 版；更新携带 `expected_revision`。查询会逐层核对发布或撤回记录。只有管理角色可撤回记录，历史读取限于操作和管理角色。

运行说明见 [HTTP 命令](docs/http.md)、[持久化](docs/persistence.md)、[业务操作](docs/workflow.md)。采用 MIT 许可证。


## 在线接口

乐团装车库根据乐手装卸偏好、壳体保护和车辆可用载重组合运输箱。多选一背包规划保证一件乐器仅占一个运输箱，偏好随时间衰减。运输事故登记会从后续规划移除对应箱体。

```sh
python3 -m app call plan-tour-cases --body '{"tour": "tour-winter", "performer": "岑号", "vehicle_limit_kg": 40, "days_on_road": 8, "preference_age_days": 30}'
```

确认数据的在线传播时，查询 `inspect-recommendation` 可读取持久化回执。

## 领箱点验（班次成对出库）

在装箱推荐名册上按班号领取两只同材质实箱：两只 `wood` 木箱试吊赶晚车、两只 `foam` 泡棉箱
试压赶早展；四只箱挂 192 张荐单，名册按箱号去重。每班凑不成对不出库；两班并发由
`BEGIN IMMEDIATE`、条件更新与主键约束保证不领同一只箱；班号即幂等键，重试不重复扣箱，
凭班号可查箱号与当时剩余只数；待领箱数走索引聚合，连查 20 次至少 19 次在 5 毫秒内返回。

```sh
python3 -m app pickup-scenario                      # 重建 4 箱/192 荐单场景并自检全部条款
python3 -m app call pickup --role operator \
  --body '{"ref":"ban-evening-1","material":"wood","device":"trial-lift-crane"}'
python3 -m app call inspect-pickup --body '{"ref":"ban-evening-1"}'
python3 -m app call pending-boxes                   # {"pending": 2, ...}
python3 -m app call pickup-roster                   # 192 张荐单去重为 4 只箱
```

完整命令、字段、并发与性能说明见 [docs/pickup.md](docs/pickup.md)，验收用例见
`tests/test_pickup_feature.py`。

# 职业夜校实训课负反馈召回接口与数据契约规范

## 1. 服务定位

- **包名**：`nighttutor`
- **使用角色**：成人夜校教务排课运营
- **主业务对象**：夜校技能实训课推荐请求与学员退选反馈
- **主业务结果**：对高退选课实施实时降权并保护新开课曝光的课表
- **核心指标字段**：`dropoff_penalty`（标准单位 `ratio`，兼容辅助单位 `pct`，换算倍率 `0.01`）
- **业务分区字段**：`skill_track`

## 2. SQLite WAL 数据表清单

| 表名 | 角色 | 主键 / 唯一约束 |
| --- | --- | --- |
| `ngt_edition_ledger` | 四维世代台账（lexicon/catalog/restriction/telemetry） | `PRIMARY KEY (ngt_domain_slot)` |
| `ngt_lexicon_rules` | 词典映射与生效时间窗规则 | `PRIMARY KEY (ngt_rule_id)` |
| `ngt_active_courses` | 在线主目录记录 | `PRIMARY KEY (course_id)` |
| `ngt_staged_courses` | 暂存待发布批次（坏行已隔离） | `PRIMARY KEY (ngt_batch_id, course_id)` |
| `ngt_catalog_snapshots` | 历史目录世代全量快照 | `PRIMARY KEY (ngt_generation)` |
| `ngt_restriction_rules` | 禁售/停权独立约束表（不随目录回滚覆盖） | `PRIMARY KEY (course_id, ngt_win_start)` |
| `ngt_telemetry_feed` | 双时点（采样/到达）遥测与实验观测流水 | 索引 `(course_id, ngt_sampled_at)` |
| `ngt_issued_receipts` | 已签发回执与四维世代摘要台账 | `PRIMARY KEY (ngt_receipt_id)` |
| `ngt_runtime_state` | 授权凭据、Schema 版本与熔断开关状态 | `PRIMARY KEY (ngt_state_key)` |

## 3. HTTP API 端点与状态码

- `GET /healthz` → `200 OK`：返回 WAL 模式、各表计数、四维世代与熔断状态。
- `GET /routes` → `200 OK`：返回全部已注册路由清单。
- `GET /api/v1/editions` → `200 OK`：返回当前四维世代号与有效 Schema。
- `GET|POST /api/v1/courses` → `200 OK`：执行主查询，返回 `course_slate`、词典解析、可见性决策、召回轨迹、遥测摘要及绑定世代的 `receipt`。
- `POST /api/v1/lexicon` → `200 OK` / `400 Bad Request`：写入或更新词典规则并递增 `lexicon` 世代。
- `POST /api/v1/catalog/stage` → `200 OK`：校验待发布批次，合法行写入暂存表，非法行原样返回至 `rejected`。
- `POST /api/v1/catalog/publish` → `200 OK` / `409 Conflict`：校验 `expected_generation` 乐观锁后签发新世代。
- `POST /api/v1/catalog/restore` → `200 OK` / `409 Conflict`：按历史快照恢复主目录并继续递增目录世代号，保留独立禁售约束。
- `POST /api/v1/restrictions` / `POST /api/v1/grants` / `POST /api/v1/telemetry` → `200 OK`：分别推进 `restriction` / `telemetry` 世代。
- `GET /api/v1/receipts/<receipt_id>` → `200 OK`（有效） / `409 Conflict`（世代已漂移） / `404 Not Found`。
- `POST /api/v1/receipts/<receipt_id>/feedback` → `200 OK` / `409 Conflict`（陈旧回执拦截）。

## 4. CLI 子命令约定

- `python3 -m nighttutor init-db [--force]`：建表并幂等装载 `sample_data/baseline_seed.json`。
- `python3 -m nighttutor status`：打印当前数据库状态与四维世代。
- `python3 -m nighttutor recommend-courses --query "..." [--at ...] [--zone ...]`：执行单次查询并输出结构化 JSON。
- `python3 -m nighttutor demo-dirty`：一键演示脏查询退化、零结果轨迹与坏行隔离。
- `python3 -m nighttutor stage / publish / restore / verify-receipt / feedback`：直接从终端验证目录发布、回滚与回执防漂移。

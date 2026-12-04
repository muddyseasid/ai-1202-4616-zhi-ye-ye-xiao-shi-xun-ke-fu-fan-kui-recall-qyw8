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
- `GET|POST /api/v1/courses` → `200 OK`：执行主查询，返回 `course_slate`、词典解析、可见性决策、召回轨迹、遥测摘要、实验状态 `experiment`、保护期评估 `protection` 及绑定世代与状态纪元的 `receipt`。请求体或查询参数带 `protection_compare=true`（或 `compare=protection`）时，额外返回 `protection_compare`（同一请求的 `before_protection` / `after_protection` 两份课表）与顶层 `slate_before_protection` / `slate_after_protection`。
- `GET|POST /api/v1/protection/compare` → `200 OK`：`/api/v1/courses` 的保护前后对比别名入口，强制开启对比视图。
- `GET /api/v1/experiment/state` → `200 OK`：返回原实验分流相位、熔断标记、单调状态纪元 `epoch`、最近护栏快照与护栏/保护期配置。
- `POST /api/v1/experiment/guardrail/evaluate` → `200 OK`：按双时点到达口径聚合 `control`/`treatment` 两臂曝光，输出 `srm_chi2`、`ratio_skew`、`failure_rate`、`breached` 与原因码；`protection` cohort 与晚到样本分别单列，不混入原实验护栏。`apply=true` 时命中即落自动熔断。
- `POST /api/v1/protection/evaluate` → `200 OK`：评估新课保护窗口（半开区间）、风险压制标记、可选新课数与复位样本盘点；新课全撤掉时返回 `NGT_PROTECTION_RESET_NO_NEW_COURSES` 空集状态。
- `POST /api/v1/experiment/reset` / `POST /api/v1/protection/reset` → `200 OK`：熔断复位别名，推进状态纪元并附带 `protection_reset_evaluation`。
- `POST /api/v1/lexicon` → `200 OK` / `400 Bad Request`：写入或更新词典规则并递增 `lexicon` 世代。
- `POST /api/v1/catalog/stage` → `200 OK`：校验待发布批次，合法行写入暂存表，非法行原样返回至 `rejected`。
- `POST /api/v1/catalog/publish` → `200 OK` / `409 Conflict`：校验 `expected_generation` 乐观锁后签发新世代。
- `POST /api/v1/catalog/restore` → `200 OK` / `409 Conflict`：按历史快照恢复主目录并继续递增目录世代号，保留独立禁售约束。
- `POST /api/v1/restrictions` / `POST /api/v1/grants` / `POST /api/v1/telemetry` → `200 OK`：分别推进 `restriction` / `telemetry` 世代。遥测点可用 `arm` 标注 `control` / `treatment` / `protection`（含 `ctrl|trt|new_protect|coldstart` 等别名），并携带 `exposures` / `failures` 臂级计数。
- `POST /api/v1/breaker/trip` → `200 OK`：手工熔断并推进实验状态纪元。
- `POST /api/v1/breaker/reset` → `200 OK`：复位熔断、推进状态纪元并执行新课保护期复位评估。
- `GET /api/v1/receipts/<receipt_id>` → `200 OK`（有效） / `409 Conflict`（四维世代漂移或实验状态纪元漂移，原因码 `NGT_STALE_EDITION_MISMATCH` / `NGT_STALE_EXPERIMENT_STATE`） / `404 Not Found`。
- `POST /api/v1/receipts/<receipt_id>/feedback` → `200 OK` / `409 Conflict`（陈旧回执或熔断/复位后旧状态回执拦截）。

## 4. CLI 子命令约定

- `python3 -m nighttutor init-db [--force]`：建表并幂等装载 `sample_data/baseline_seed.json`。
- `python3 -m nighttutor status`：打印当前数据库状态与四维世代。
- `python3 -m nighttutor recommend-courses --query "..." [--at ...] [--zone ...] [--subject-id ...] [--layer ...] [--protection-compare]`：执行单次查询并输出结构化 JSON；`--protection-compare` 在同一请求中附加保护前/后两份课表。
- `python3 -m nighttutor demo-dirty`：一键演示脏查询退化、零结果轨迹与坏行隔离。
- `python3 -m nighttutor stage / publish / restore / verify-receipt / feedback`：直接从终端验证目录发布、回滚与回执防漂移。
- `python3 -m nighttutor experiment-state`：查看实验分流相位、状态纪元与护栏配置。
- `python3 -m nighttutor guardrail-evaluate --at ... [--srm-chi2-threshold ...] [--dropoff-rate-limit ...] [--apply]`：只读评估 SRM/退选护栏（`--apply` 命中时落熔断）。
- `python3 -m nighttutor protection-eval --at ...`：评估保护期窗口、风险压制与复位样本盘点。
- `python3 -m nighttutor breaker-trip [--reason ...] / breaker-reset [--at ...]`：手工熔断/复位，均推进状态纪元并使上一状态回执失效；复位输出保护期复位评估。

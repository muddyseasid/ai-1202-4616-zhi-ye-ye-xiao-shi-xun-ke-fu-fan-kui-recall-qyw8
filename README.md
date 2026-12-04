> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 职业夜校实训课负反馈召回（`nighttutor`）

面向**成人夜校教务排课运营**的纯 Python 3.11 标准库后端服务，围绕**夜校技能实训课推荐请求与学员退选反馈**提供在线检索、目录暂存发布与回滚、禁售与窗口校验、双时点遥测兼容及回执审计能力，最终输出**对高退选课实施实时降权并保护新开课曝光的课表**。

## 核心特性

- **零第三方依赖**：全程仅使用 Python 3.11 标准库（`sqlite3`、`http.server.ThreadingHTTPServer`、`dataclasses`、`argparse`、`unittest`），无需联网装包。
- **持久化状态与版本传播**：内置 SQLite WAL 账本与原子 JSON 回执导出，维护 `lexicon`、`catalog`、`restriction`、`telemetry` 四维世代号。
- **双形态交互**：提供结构化 CLI 子命令与 JSON HTTP API，内置 `sample_data/baseline_seed.json` 与 `sample_data/dirty_scenario.json`。
- **M8 实验护栏与新课保护期**：按采样/到达双时点口径聚合 `control`/`treatment` 两臂曝光，SRM 卡方失衡或试验组退选率超限时当次即熔断、后续课表强制 `experiment_arm=control` 暂停原分流；晚到样本到达前不计护栏，`protection` 保护期曝光独立 cohort 不混入实验样本；保护期排位放大退选风险压制；熔断/复位推进状态纪元使上一状态回执核验拒绝；`--protection-compare` 或 `POST /api/v1/protection/compare` 用同一请求返回保护前后两份课表；新课全撤掉时复位评估返回空样本安全状态。

## 模块结构

- **M1 `course_intent`（实训技能词条解析）**：规整夜校工种简写与证书别名并保留原文字符范围。
- **M2 `curriculum_store`（开课目录增量发布）**：隔离缺学时或教室的排课草稿，支持乐观锁发布与回滚。
- **M3 `seat_cutoff_gate`（满班与停开拦截校验）**：按半开报名截止窗与停开通知硬过滤不可选实训课。
- **M4 `class_recall`（工种与校区双路召回）**：在可报课程上融合工种倒排与通勤校区匹配并做 IPS 纠偏。
- **M5 `feedback_decay`（退选负反馈指数衰减）**：按双时点接入退选与差评事件，计算半衰期降权并防未来穿越。
- **M6 `coldstart_reranker`（冷启保护与降权重排）**：在实时降权高退选课的同时为新开课保留最大余额冷启配额。
- **M7 `enrollment_receipt`（课表回执与反馈追溯）**：签发绑定负反馈水位与开课世代的推荐回执并校验过期。

## 快速开始

```bash
# 1. 初始化数据并检查状态
PYTHONPATH=src python3 -m nighttutor init-db
PYTHONPATH=src python3 -m nighttutor status

# 2. 执行常规查询与脏数据退化演示
PYTHONPATH=src python3 -m nighttutor recommend-courses --query "电工晚班实操 考证" --at "2026-12-02T10:00:00Z"
PYTHONPATH=src python3 -m nighttutor demo-dirty

# 3. 启动 HTTP 服务（默认端口 18255）
PYTHONPATH=src python3 -m nighttutor serve --host 0.0.0.0 --port 18255
```

## 运行测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v
pytest -q
```

## Docker Compose 部署

```bash
docker compose up -d --build
curl -s http://127.0.0.1:18255/healthz
```

更多契约与运维细节请参阅 `docs/SPEC.md`、`docs/DEPTH.md` 与 `docs/RUNBOOK.md`。

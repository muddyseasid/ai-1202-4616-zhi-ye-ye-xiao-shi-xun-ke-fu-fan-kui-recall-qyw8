# 职业夜校实训课负反馈召回架构与工程深度登记

- **所属领域**：AI/ML — 搜索与推荐（实时负反馈降权与冷启保护）
- **服务角色**：面向成人夜校教务排课运营，承接夜校技能实训课推荐请求与学员退选反馈并输出对高退选课实施实时降权并保护新开课曝光的课表
- **运行依赖**：Python 3.11 纯标准库（零第三方依赖），持久化基于 SQLite WAL 与原子 JSON 导出
- **跨模块版本传播**：词典（lexicon）、目录（catalog）、限制/授权（restriction）、遥测（telemetry）四维世代号经 SQLite 台账单调推进，并在回执核验与反馈提交时严格校对

## 功能模块

| 编号 | 模块名称 | 职责摘要 | 核心文件 | 验证测试 |
| --- | --- | --- | --- | --- |
| M1 | 实训技能词条解析 | 规整夜校工种简写与证书别名并保留原文字符范围。 | `src/nighttutor/course_intent/contracts.py`, `src/nighttutor/course_intent/skill_terms.py`, `src/nighttutor/course_intent/service.py` | `tests/test_course_intent.py` |
| M2 | 开课目录增量发布 | 隔离缺学时或教室的排课草稿，支持乐观锁发布与回滚。 | `src/nighttutor/curriculum_store/contracts.py`, `src/nighttutor/curriculum_store/term_editions.py`, `src/nighttutor/curriculum_store/service.py` | `tests/test_curriculum_store.py` |
| M3 | 满班与停开拦截校验 | 按半开报名截止窗与停开通知硬过滤不可选实训课。 | `src/nighttutor/seat_cutoff_gate/contracts.py`, `src/nighttutor/seat_cutoff_gate/enroll_fence.py`, `src/nighttutor/seat_cutoff_gate/service.py` | `tests/test_seat_cutoff_gate.py` |
| M4 | 工种与校区双路召回 | 在可报课程上融合工种倒排与通勤校区匹配并做 IPS 纠偏。 | `src/nighttutor/class_recall/contracts.py`, `src/nighttutor/class_recall/track_recall.py`, `src/nighttutor/class_recall/service.py` | `tests/test_class_recall.py` |
| M5 | 退选负反馈指数衰减 | 按双时点接入退选与差评事件，计算半衰期降权并防未来穿越。 | `src/nighttutor/feedback_decay/contracts.py`, `src/nighttutor/feedback_decay/dropoff_model.py`, `src/nighttutor/feedback_decay/service.py` | `tests/test_feedback_decay.py` |
| M6 | 冷启保护与降权重排 | 在实时降权高退选课的同时为新开课保留最大余额冷启配额。 | `src/nighttutor/coldstart_reranker/contracts.py`, `src/nighttutor/coldstart_reranker/explore_quota.py`, `src/nighttutor/coldstart_reranker/service.py` | `tests/test_coldstart_reranker.py` |
| M7 | 课表回执与反馈追溯 | 签发绑定负反馈水位与开课世代的推荐回执并校验过期。 | `src/nighttutor/enrollment_receipt/contracts.py`, `src/nighttutor/enrollment_receipt/slate_audit.py`, `src/nighttutor/enrollment_receipt/service.py` | `tests/test_enrollment_receipt.py` |

## 深度陷阱登记表

| 陷阱编号 | 业务边界与故障场景 | 处理位置 | 验证测试 |
| --- | --- | --- | --- |
| TRAP-19 | 禁售与授权有效窗口严格按左闭右开 [start, end) 判定，起止边界不误放也不误杀 | `src/nighttutor/seat_cutoff_gate/enroll_fence.py` | `tests/test_seat_cutoff_gate.py::TestNightCourseRestriction::test_half_open_window_boundary` |
| TRAP-23 | 目录发布与回滚校验预期世代号（乐观锁），冲突返回冲突异常，回滚时世代继续单调递增 | `src/nighttutor/curriculum_store/service.py` | `tests/test_curriculum_store.py::TestNightCourseCatalog::test_optimistic_lock_and_monotonic_restore` |
| TRAP-24 | 重排阶段按区域份额与新品保底规则平衡排序，避免单一来源垄断前排曝光 | `src/nighttutor/coldstart_reranker/explore_quota.py` | `tests/test_coldstart_reranker.py::TestNightCourseRanker::test_quota_and_diversity_allocation` |
| TRAP-26 | 回执与审计快照经临时文件刷盘后原子替换写入，服务重启后可完整回读状态 | `src/nighttutor/enrollment_receipt/slate_audit.py` | `tests/test_enrollment_receipt.py::TestNightCourseAudit::test_atomic_receipt_export_and_reload` |
| TRAP-35 | 回执绑定词典/目录/限制/遥测四维世代摘要，任一上游变更后沿用旧回执立即拦截 | `src/nighttutor/enrollment_receipt/service.py` | `tests/test_enrollment_receipt.py::TestNightCourseAudit::test_stale_receipt_rejected_after_mutation` |
| TRAP-42 | 结合词条倒排与代码编码双路召回并采用倒数秩融合（RRF）生成稳定候选集 | `src/nighttutor/class_recall/track_recall.py` | `tests/test_class_recall.py::TestNightCourseRecall::test_dual_channel_rrf_fusion` |
| TRAP-43 | 禁售/停权规则独立于目录快照持久化，目录回滚至旧世代后不会复活已禁售项 | `src/nighttutor/seat_cutoff_gate/service.py` | `tests/test_seat_cutoff_gate.py::TestNightCourseRestriction::test_restriction_survives_catalog_restore` |
| TRAP-45 | 严格匹配无命中时按预设层级记录放宽轨迹或返回明确零结果/拒答状态码 | `src/nighttutor/class_recall/track_recall.py` | `tests/test_class_recall.py::TestNightCourseRecall::test_zero_result_or_relaxation_trace` |
| TRAP-50 | 监测实验分组流量配比偏斜（SRM）及异常失败率，超阈值立即触发护栏告警与熔断 | `src/nighttutor/feedback_decay/dropoff_model.py` | `tests/test_feedback_decay.py::TestNightCourseTelemetry::test_srm_guardrail_breach_detection` |
| TRAP-53 | 上游词典、目录、禁售或遥测任一变更均推进对应世代位并向回执与审计模块实时传播 | `src/nighttutor/enrollment_receipt/service.py` | `tests/test_enrollment_receipt.py::TestNightCourseAudit::test_edition_vector_propagation` |
| TRAP-54 | 脏查询、空白字符或过期凭据进入请求链时优雅退化并返回清晰可观测状态，不崩溃 | `src/nighttutor/course_intent/service.py` | `tests/test_course_intent.py::TestNightCourseLexicon::test_dirty_query_graceful_degradation` |

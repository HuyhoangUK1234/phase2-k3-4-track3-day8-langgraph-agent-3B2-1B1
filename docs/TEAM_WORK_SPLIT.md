# Phân chia công việc nhóm 4 người

## Mục tiêu

Hoàn thiện toàn bộ bài lab LangGraph Agentic Orchestration theo rubric: state schema,
LLM integration, graph routing, retry/HITL, persistence, metrics, tests, report và phần mở rộng.

## Phân công

| Thành viên | Vai trò | Công việc | Deliverable |
|---|---|---|---|
| Người 1 | State, Nodes & LLM | `state.py`, `llm.py`, `nodes.py`: state fields/reducers, classify structured output, grounded answer, tool, evaluate, clarification, risky action, approval, retry, dead letter, finalize | Các node chạy đúng và có LLM thật ở classify/answer |
| Người 2 | Routing, Graph & Persistence | `routing.py`, `graph.py`, `persistence.py`: 4 routing functions, 11 node registrations, conditional edges, retry loop, HITL branches, checkpointer và `thread_id` | Graph compile, mọi route kết thúc ở `finalize -> END`, có persistence evidence |
| Người 3 | Metrics, Evaluation & Report | `metrics.py`, `report.py`, `cli.py`, `reports/lab_report.md`: metrics schema, scenario runner, evaluation score, metrics validation, report và failure analysis | `outputs/metrics.json` hợp lệ, evaluation có score, report hoàn chỉnh |
| Người 4 | Tests, Frontend & Observability | `tests/`, `frontend/`, observability module, README/demo: test route/state/metrics/graph, dashboard, structured logs, event timeline và hướng dẫn chạy | Test pass, dashboard demo được, run truy vết được bằng `thread_id` |

## Chi tiết theo người

### Người 1: State, Nodes & LLM

- Bổ sung các field còn thiếu trong `AgentState`: `evaluation_result`, `pending_question`, `proposed_action`, `approval`.
- Xác định field overwrite và append-only reducer cho messages, tool results, errors, events.
- Cấu hình `get_llm()` và triển khai structured classification theo thứ tự ưu tiên risky > tool > missing_info > error > simple.
- Sinh câu trả lời grounded từ query, tool results và approval; không hard-code scenario ID.
- Bàn giao state contract và tên node cố định cho Người 2.

### Người 2: Routing, Graph & Persistence

- Triển khai `route_after_classify`, `route_after_evaluate`, `route_after_retry`, `route_after_approval`.
- Đăng ký đủ 11 node, nối START/intake/classify, các nhánh route, retry/dead-letter và finalize/END.
- Bảo đảm retry bị giới hạn bởi `max_attempts`; risky route đi qua approval trước khi thực thi.
- Implement MemorySaver và SQLite checkpointer nếu dependency đã cài; chứng minh state history hoặc resume.

### Người 3: Metrics, Evaluation & Report

- Chạy toàn bộ `data/sample/scenarios.jsonl`, ghi route, node count, retries, approvals, errors và latency.
- Tạo evaluation deterministic theo coverage, route accuracy, completion, bounded retry và approval path.
- Hoàn thiện `render_report()` với architecture, state reducers, metrics table, persistence evidence và failure analysis.
- Validate schema bằng `make grade-local`; ghi lại kết quả và hạn chế còn tồn tại.

### Người 4: Tests, Frontend & Observability

- Viết hoặc hoàn thiện unit test cho state, routing, metrics và graph smoke; thêm edge cases cho retry/HITL/dead-letter.
- Xây Streamlit dashboard đọc `outputs/metrics.json` và `outputs/evaluation.json`, gồm KPI, route distribution, scenario table và event timeline.
- Ghi JSON log cho mỗi run với `thread_id`, `scenario_id`, node, route, latency, retry và error.
- Cập nhật README/demo script, chụp evidence và kiểm tra dashboard xử lý file thiếu hoặc JSON lỗi.

## Thứ tự tích hợp

1. Người 1 chốt state contract, node names và LLM response schema.
2. Người 2 wiring graph và persistence dựa trên contract đó.
3. Người 3 chốt metrics/evaluation JSON schema và report generator.
4. Người 4 viết test tích hợp, nối observability và làm dashboard theo hai schema trên.
5. Cả nhóm chạy scenarios, sửa lỗi tích hợp và cập nhật report/demo.

## Quy ước branch

```text
feature/state-nodes-llm
feature/graph-routing-persistence
feature/metrics-evaluation-report
feature/tests-frontend-observability
```

Mỗi người chỉ sửa các file thuộc phạm vi mình phụ trách. Các file dùng chung cần thống nhất
schema trước khi code. Thứ tự merge nên theo đúng thứ tự tích hợp ở trên.

## Tiêu chí nghiệm thu

```bash
make test
make lint
make run-scenarios
make grade-local
streamlit run frontend/app.py
```

- `make test`, `make lint` và `make typecheck` hoàn tất không có lỗi liên quan đến phần nhóm sửa.
- `outputs/metrics.json` được tạo và `make grade-local` validate thành công.
- Có đủ 7 sample scenarios và route đúng, gồm retry, risky approval và dead letter.
- Dashboard đọc được metrics/evaluation và hiển thị scenario results.
- Evaluation có score, từng check và failure details.
- Log có thể truy ngược một run bằng `thread_id`.
- Báo cáo Markdown có architecture, metrics, persistence evidence, failure analysis và improvement plan.
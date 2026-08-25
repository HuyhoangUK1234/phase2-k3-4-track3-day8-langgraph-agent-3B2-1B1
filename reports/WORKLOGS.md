# Nhật ký phân công nhóm 3B2+1B1

## Thông tin chung

- Tên nhóm: **3B2+1B1**
- Bài thực hành: Day 08 - LangGraph Agentic Orchestration
- Ngày tổng hợp: 25/08/2026

## Tổng quan phân công

| Thành viên | Vai trò | Phạm vi chính | Kết quả bàn giao |
|---|---|---|---|
| Nguyễn Văn Tiến | Người 1 - State, Nodes & LLM | `state.py`, `llm.py`, `nodes.py` | State contract, 10 node TODO, structured classification và grounded answer |
| Nguyễn Văn Minh | Người 2 - Routing, Graph & Persistence | `routing.py`, `graph.py`, `persistence.py` | 4 routing function, graph 11 node, checkpointer và recovery evidence |
| Huỳnh Hoàng Việt | Người 3 - Metrics, Evaluation & Report | `metrics.py`, `report.py`, `cli.py`, `outputs/`, `reports/` | Metrics, evaluation, validation và báo cáo kết quả |
| Trần Thị Thanh Tâm | Người 4 - Tests, Frontend & Observability | `tests/`, `frontend/`, README và observability | Bộ kiểm thử, dashboard, log và hướng dẫn demo |

## Chi tiết công việc

### 1. Nguyễn Văn Tiến - State, Nodes & LLM

- Xây dựng `AgentState`, xác định các field ghi đè và các reducer nối thêm cho
  `messages`, `tool_results`, `errors` và `events`.
- Bổ sung các trường phục vụ đánh giá, làm rõ thông tin, hành động rủi ro và phê
  duyệt: `evaluation_result`, `pending_question`, `proposed_action`, `approval`.
- Triển khai các node nghiệp vụ: classify, tool, evaluate, answer, clarify,
  risky action, approval, retry, dead letter và finalize.
- Tích hợp LLM structured output cho classifier và dùng grounded context khi tạo
  câu trả lời.
- Bàn giao state contract, tên node và schema phản hồi LLM cho Người 2 tích hợp.

### 2. Nguyễn Văn Minh - Routing, Graph & Persistence

- Triển khai bốn hàm định tuyến sau classify, evaluate, retry và approval.
- Đăng ký đủ 11 node và kết nối các conditional edge trong LangGraph.
- Bảo đảm mọi route kết thúc tại `finalize -> END`.
- Thiết lập retry hữu hạn theo `max_attempts`, dead-letter khi hết lượt thử và
  chuyển yêu cầu bị từ chối phê duyệt sang clarification.
- Tích hợp MemorySaver/SQLite checkpointer, sử dụng `thread_id` và bổ sung bằng
  chứng state history, checkpoint và crash-resume recovery.

### 3. Huỳnh Hoàng Việt - Metrics, Evaluation & Report

- Xây dựng schema metrics và thu thập route, số node, retry, approval, lỗi và
  trạng thái hoàn tất của từng kịch bản.
- Chạy và tổng hợp bảy sample scenarios vào `outputs/metrics.json`.
- Xây dựng đánh giá deterministic cho route accuracy, completion, approval path,
  retry coverage, bounded retry, metrics coverage và persistence resume.
- Sinh `outputs/evaluation.json`, kiểm tra tính hợp lệ và điểm đánh giá.
- Hoàn thiện báo cáo tiếng Việt tại `reports/lab_report.md`, gồm kiến trúc, state
  reducers, kết quả, persistence evidence, failure analysis và kế hoạch cải tiến.
- Phối hợp với Người 4 để thống nhất schema dữ liệu đầu vào cho dashboard.

### 4. Trần Thị Thanh Tâm - Tests, Frontend & Observability

- Xây dựng và hoàn thiện test cho state, routing, metrics, graph smoke và các
  trường hợp retry, HITL, dead-letter.
- Xây dựng dashboard đọc `outputs/metrics.json` và `outputs/evaluation.json`.
- Trực quan hóa KPI, phân bố route, bảng kết quả kịch bản và event timeline.
- Bổ sung khả năng truy vết theo `thread_id`, hiển thị retry, approval, lỗi và kết
  quả cuối.
- Cập nhật phần hướng dẫn chạy/demo và xử lý trạng thái thiếu file hoặc JSON lỗi
  trên giao diện.

## Công việc phối hợp chung

- Thống nhất state contract, route name, metrics schema và evaluation schema trước
  khi tích hợp.
- Merge các nhánh theo thứ tự phụ thuộc: state/nodes, graph/persistence,
  metrics/report, tests/frontend.
- Kiểm tra không có API key hoặc hidden grading data trong Git.
- Chạy kiểm thử, lint, typecheck, scenario validation và kiểm tra dashboard trước
  khi nộp bài.

## Trạng thái tích hợp

- Các phần của bốn thành viên đã được tích hợp vào nhánh `main`.
- Metrics gần nhất ghi nhận 7/7 kịch bản hoàn tất và evaluation đạt 100/100.
- Báo cáo nhóm đã được Việt hóa và cập nhật đầy đủ tên bốn thành viên.
- Gate cuối vẫn cần xử lý các cảnh báo/lỗi Ruff và mypy trước khi nộp chính thức.

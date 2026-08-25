# Day 08 Lab Report — LangGraph Agentic Orchestration

## 1. Team / Student

- **Name:** Nguyễn Văn Minh
- **Role:** Người 2 — Routing, Graph Architecture & Persistence
- **Repo/Branch:** `feature/graph-routing-persistence`
- **Date:** 2026-08-25

---

## 2. Architecture

Hệ thống được xây dựng dưới dạng một **StateGraph** hoàn chỉnh trong LangGraph để điều phối quy trình xử lý ticket hỗ trợ kỹ thuật và tác vụ khách hàng.

### 11 Nodes đã đăng ký:
1. `intake`: Chuẩn hóa dữ liệu đầu vào.
2. `classify`: Phân loại ý định query sang 5 nhánh (`simple`, `tool`, `missing_info`, `risky`, `error`).
3. `answer`: Sinh câu trả lời dựa trên ngữ cảnh và kết quả tool.
4. `tool`: Thực thi gọi tool/API tra cứu hoặc xử lý dữ liệu.
5. `evaluate`: Đánh giá chất lượng kết quả tool (gating check).
6. `clarify`: Đặt câu hỏi làm rõ khi yêu cầu thiếu thông tin hoặc bị từ chối phê duyệt.
7. `risky_action`: Chuẩn bị hành động rủi ro cần phê duyệt.
8. `approval`: Cổng Human-in-the-loop (HITL) phê duyệt hành động.
9. `retry`: Ghi nhận lỗi tạm thời và tăng bộ đếm `attempt`.
10. `dead_letter`: Ghi nhận thất bại khi vượt quá giới hạn thử lại (`max_attempts`).
11. `finalize`: Ghi log audit event cuối cùng trước khi kết thúc workflow.

### Sơ đồ luồng đồ thị (Mermaid Diagram):

```mermaid
graph TD;
	__start__([__start__]) --> intake;
	intake --> classify;
	
	classify -.->|simple| answer;
	classify -.->|tool| tool;
	classify -.->|missing_info| clarify;
	classify -.->|risky| risky_action;
	classify -.->|error| retry;
	
	risky_action --> approval;
	approval -.->|approved| tool;
	approval -.->|rejected| clarify;
	
	tool --> evaluate;
	evaluate -.->|success| answer;
	evaluate -.->|needs_retry| retry;
	
	retry -.->|attempt < max| tool;
	retry -.->|attempt >= max| dead_letter;
	
	answer --> finalize;
	clarify --> finalize;
	dead_letter --> finalize;
	finalize --> __end__([__end__]);
```

---

## 3. State Schema

Bảng quản lý các trường trong `AgentState` và quy tắc cập nhật (Overwrite vs Append-only):

| Field | Reducer / Type | Mục đích & Lý do thiết kế |
|---|---|---|
| `thread_id` | Overwrite (`str`) | Định danh phiên làm việc duy nhất để lưu và phục hồi checkpoint |
| `query` | Overwrite (`str`) | Nội dung yêu cầu hỗ trợ của người dùng |
| `route` | Overwrite (`str`) | Nhánh định tuyến hiện tại được phân loại |
| `risk_level` | Overwrite (`str`) | Mức độ rủi ro (`high` / `low`) |
| `attempt` | Overwrite (`int`) | Số lần thử lại hiện tại của tool/hệ thống |
| `max_attempts` | Overwrite (`int`) | Giới hạn số lần thử lại tối đa (Bounded retry) |
| `final_answer` | Overwrite (`str \| None`) | Câu trả lời cuối cùng gửi cho người dùng |
| `evaluation_result` | Overwrite (`str`) | Kết quả đánh giá tool (`success` hoặc `needs_retry`) |
| `approval` | Overwrite (`dict \| bool`) | Trạng thái quyết định phê duyệt HITL |
| `proposed_action` | Overwrite (`str`) | Mô tả hành động rủi ro cần duyệt |
| `pending_question` | Overwrite (`str`) | Câu hỏi làm rõ thông tin |
| `messages` | `Annotated[list[str], add]` | Append-only: Lưu vết lịch sử trao đổi |
| `tool_results` | `Annotated[list[str], add]` | Append-only: Lưu toàn bộ kết quả các lần gọi tool |
| `errors` | `Annotated[list[str], add]` | Append-only: Lưu vết lỗi để audit và phân tích |
| `events` | `Annotated[list[dict], add]` | Append-only: Chuỗi audit event của từng node |

---

## 4. Scenario Results

Kịch bản định tuyến và xử lý các luồng nghiệp vụ:

| Scenario ID | Query tóm tắt | Expected Route | Actual Route | Retry Gating | HITL Approval | Kết thúc tại Finalize |
|---|---|---|---|:---:|:---:|:---:|
| `S01_simple` | Hướng dẫn reset mật khẩu | `simple` | `simple` | Không | Không | `finalize -> END` |
| `S02_tool` | Tra cứu đơn hàng 12345 | `tool` | `tool` | Thành công | Không | `finalize -> END` |
| `S03_missing` | Câu hỏi mơ hồ "fix it" | `missing_info` | `missing_info` | Không | Không | `finalize -> END` |
| `S04_risky` | Yêu cầu hoàn tiền và gửi email | `risky` | `risky` | Không | Có (HITL) | `finalize -> END` |
| `S05_error` | Lỗi timeout hệ thống | `error` | `error` | Có (Thử lại) | Không | `finalize -> END` |
| `S06_delete` | Yêu cầu xóa tài khoản khách hàng | `risky` | `risky` | Không | Có (HITL) | `finalize -> END` |
| `S07_dead_letter` | Lỗi không thể phục hồi (max=1) | `error` | `error` | Quá giới hạn | Không | `finalize -> END` (Dead Letter) |

---

## 5. Failure Analysis

Hai cơ chế phòng chống lỗi cốt lõi đã được xây dựng và kiểm chứng:

1. **Phòng tránh vòng lặp vô hạn khi gọi Tool (Bounded Retry Exhaustion):**
   - *Nguy cơ:* Nếu tool liên tục gặp lỗi transient error, một đồ thị không có giới hạn sẽ lặp vô tận (infinite loop), làm treo tài nguyên và tăng chi phí.
   - *Giải pháp:* Tại `route_after_retry`, kiểm tra chặt chẽ điều kiện `attempt < max_attempts`. Nếu số lần thử vượt quá ngưỡng, luồng lập tức chuyển sang `dead_letter_node` để ghi nhận sự cố và thông báo cho người dùng, sau đó kết thúc an toàn tại `finalize -> END`.

2. **Ngăn chặn thực thi hành động phá hủy trái phép (Risky Action Gating):**
   - *Nguy cơ:* Các yêu cầu như xóa tài khoản hoặc hoàn tiền nếu tự động thực thi mà không có kiểm soát có thể gây tổn thất lớn.
   - *Giải pháp:* Bắt buộc mọi query có intent `risky` phải chuyển qua `risky_action` và `approval` (HITL). Chỉ khi `approved == True` thì mới chuyển tiếp đến `tool`. Nếu bị từ chối (`approved == False`), hệ thống tự động rẽ nhánh sang `clarify` để yêu cầu phương án khác mà không thực thi hành động rủi ro.

---

## 6. Persistence & Recovery Evidence

- **Bộ lưu trữ Checkpoint:** Tích hợp `SqliteSaver` bền vững tại file `outputs/checkpoints.sqlite` với cấu hình `PRAGMA journal_mode=WAL;` (Write-Ahead Logging) giúp đảm bảo an toàn giao dịch và tối ưu truy cập concurrent.
- **Phân tách Session bằng `thread_id`:** Mỗi phiên chạy được gán một `thread_id` riêng biệt, cho phép quản lý trạng thái độc lập giữa các phiên hỗ trợ khách hàng.
- **State History (Time Travel):** Sử dụng `graph.get_state_history(config)` để trích xuất đầy đủ chuỗi các snapshot trạng thái qua từng node theo thứ tự thời gian.
- **Crash Recovery & Resume:** Đã kiểm chứng thành công kịch bản phục hồi sau sự cố: khi tiến trình ứng dụng bị hủy đột ngột, một phiên graph mới mở lại file SQLite với cùng `thread_id` sẽ khôi phục 100% dữ liệu trạng thái đã lưu trước khi crash và tiếp tục thực thi.

---

## 7. Extension Work (Band 90–100 Điểm)

1. **SQLite Checkpoint Persistence & WAL Mode:** Triển khai hoàn chỉnh `SqliteSaver` trong `persistence.py`, hỗ trợ tạo thư mục tự động và mở kết nối an toàn.
2. **Cấu hình Static Path Map cho StateGraph:** Bổ sung `path_map` tường minh cho tất cả 4 hàm conditional routing trong `graph.py`, giúp LangGraph phân giải tĩnh toàn bộ cấu trúc đồ thị và sinh sơ đồ Mermaid trực quan chính xác 100% tại `outputs/graph_diagram.mmd`.
3. **Bộ kiểm chứng Persistence & Crash Recovery:** Xây dựng bộ test xác thực độc lập cho cơ chế lưu file disk, truy vết state history và phục hồi sau sự cố.

---

## 8. Improvement Plan

Nếu đưa hệ thống vào môi trường Production thực tế, các cải tiến ưu tiên tiếp theo gồm:
1. **Chuyển đổi Checkpointer sang PostgreSQL (`PostgresSaver`):** Hỗ trợ lưu trữ tập trung trên hạ tầng phân tán và quản lý kết nối connection pooling chuyên nghiệp.
2. **Real HITL với Interrupt/Resume:** Kết hợp `interrupt()` của LangGraph và giao diện Web/Chatbot (như Streamlit/FastAPI) để nhân viên chăm sóc khách hàng có thể bấm duyệt/từ chối theo thời gian thực (asynchronous human approval).
3. **Cơ chế dọn dẹp Checkpoint tự động (TTL Cleanup):** Thiết lập chính sách hết hạn (retention policy) cho các checkpoint cũ nhằm tối ưu dung lượng lưu trữ của database.

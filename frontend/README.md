# Frontend — LangGraph Run Console

Dashboard quan sát một lần chạy scenario: transcript của agent bên trái, metrics của
lần chạy bên phải. Một file HTML tĩnh, không build step, không dependency.

## Chạy

```bash
make frontend          # phục vụ repo root ở cổng 8080
# → http://localhost:8080/frontend/
```

Phải serve qua HTTP chứ không mở bằng `file://`, vì trang dùng `fetch()` để đọc dữ liệu
thật trong `outputs/`. Mở trực tiếp file vẫn xem được nhưng luôn rơi về dữ liệu demo.

## Dữ liệu

Khi load, trang thử đọc ba file. Thiếu file nào thì phần đó dùng fixture demo nhúng sẵn,
và chip ở góc phải trên hiện `demo data` (chấm vàng) thay vì `outputs/metrics.json`
(chấm xanh).

### `outputs/metrics.json` — bắt buộc để có số thật

Sinh bằng `make run-scenarios`. Đúng schema `MetricsReport` trong
[`src/langgraph_agent_lab/metrics.py`](../src/langgraph_agent_lab/metrics.py), không cần
thêm field nào. Trang đọc:

- `total_scenarios`, `success_rate`, `avg_nodes_visited`, `total_retries`,
  `total_interrupts`, `resume_success` → hàng KPI
- `scenario_metrics[].actual_route` → biểu đồ phân bố route
- `scenario_metrics[].latency_ms` + `.success` → biểu đồ latency
- toàn bộ `scenario_metrics[]` → bảng chi tiết

### `outputs/evaluation.json` — điểm đánh giá

Sinh cùng lúc với metrics bởi `make run-scenarios`. Dashboard hiển thị tổng điểm,
phần trăm đánh giá và từng check pass/fail từ `EvaluationReport`; khi thiếu file này,
phần evaluation dùng fixture demo nhưng metrics và transcript thật vẫn có thể tải độc lập.

### `outputs/transcripts.json` — chat thật

Cùng sinh bởi `make run-scenarios`. Đây là projection thuần của `AgentState`, làm trong
[`src/langgraph_agent_lab/transcripts.py`](../src/langgraph_agent_lab/transcripts.py) —
không bịa nội dung, mọi thứ hiện trên UI đều truy được về một event mà graph đã emit:

| Nguồn trong state | Hiện trên UI |
|---|---|
| `query` | bubble xám của user |
| mỗi phần tử `events[]` | một dòng trace mảnh (`node · message · metadata · latency`) |
| `final_answer` / `pending_question` | tin nhắn agent, gắn vào node sinh ra nó |
| `proposed_action` + `approval` | thẻ HITL vàng, ghi ai duyệt và comment |
| `errors[]` | thẻ đỏ cuối transcript |

Shape của một turn:

```json
{
  "S04_risky": [
    { "t": "user",  "text": "Refund this customer", "time": "+0 ms" },
    { "t": "node",  "node": "classify", "detail": "route=risky risk=high · source=llm · 412 ms" },
    { "t": "approval", "title": "Cần người duyệt",
      "body": "Execute on behalf of the user: Refund this customer",
      "decided": "Đã duyệt bởi mock-reviewer · auto-approved for offline run" },
    { "t": "agent", "name": "Agent", "text": "...", "time": "+1.2s" },
    { "t": "errors", "items": ["classify: LLM classification failed (...)"] }
  ]
}
```

Text dài hơn 190 ký tự tự động thu gọn 3 dòng kèm nút **More**.

## Ghi chú thiết kế

- **Chat** theo treatment của Airtasker: tin nhắn phẳng dạng text thay vì bubble hai
  chiều, tên người gửi màu accent, nút **More** thu gọn câu trả lời dài — hợp với agent
  hay trả lời nhiều đoạn.
- **Màu route** gắn cố định theo route (`simple` → slot 1, `tool` → slot 2, …) nên lọc
  hay đổi thứ tự không bao giờ đổi màu của một route. Bảng màu 6 slot đã được validate
  cho cả light lẫn dark (lightness band, chroma floor, tách biệt CVD, contrast).
- **Không dùng màu đơn độc để mang thông tin**: legend luôn kèm tên route và số lượng,
  pill pass/fail có icon + chữ, và bảng chi tiết là bản text đầy đủ của mọi biểu đồ.
- **Theme** bám theo hệ điều hành, có nút chuyển tay; lựa chọn lưu trong `localStorage`.
- Ô soạn tin chỉ thêm vào transcript trong bộ nhớ trang, **chưa nối vào graph** — đây là
  chỗ để cắm resume-from-checkpoint theo `thread_id` khi persistence xong.

# Day 08 Lab Report — Người 4

## 1. Team / student

- **Name:** Trần Thị Thanh Tâm
- **Role:** Người 4 — Tests, Frontend & Observability
- **Repo/commit:** `main` @ `7587f46`
- **Date:** 2026-08-25

Báo cáo này viết cho phần việc của tôi. Architecture, routing và persistence do Người 2
trình bày trong [`lab_report.md`](lab_report.md).

## 2. Architecture

Graph có 11 node, mọi nhánh đều kết thúc ở `finalize → END`:

```
START → intake → classify ─┬→ answer ──────────────────────┐
                           ├→ tool → evaluate ─┬→ answer ──┤
                           │                   └→ retry ───┤
                           ├→ clarify ─────────────────────┤
                           ├→ risky_action → approval ─┬→ tool
                           │                           └→ clarify
                           └→ retry ─┬→ tool               │
                                     └→ dead_letter ───────┤
                                                           ↓
                                                    finalize → END
```

Bốn conditional edge: `route_after_classify`, `route_after_evaluate`, `route_after_retry`,
`route_after_approval`. Vòng retry bị chặn bởi `max_attempts`; hành động rủi ro phải qua
`approval` trước khi `tool` thực thi.

Phần tôi làm nằm ngoài graph: test suite, dashboard đọc kết quả, và module chiếu state ra
transcript.

## 3. State schema

| Field | Reducer | Why |
|---|---|---|
| `messages` | append | audit hội thoại, hai node cùng superstep đều phải giữ |
| `tool_results` | append | bằng chứng để `answer` grounded và `evaluate` chấm |
| `errors` | append | không được mất lỗi cũ khi retry ghi lỗi mới |
| `events` | append | audit trail, `metrics.py` đếm retry/approval từ đây |
| `route` | overwrite | routing phải đọc giá trị hiện tại, không phải lịch sử |
| `risk_level` | overwrite | trạng thái hiện tại |
| `attempt` | overwrite | bộ đếm, append sẽ làm hỏng điều kiện chặn vòng lặp |
| `evaluation_result` | overwrite | `route_after_evaluate` đọc kết quả mới nhất |
| `final_answer` | overwrite | chỉ một câu trả lời cuối |
| `pending_question` | overwrite | câu hỏi làm rõ hiện tại |
| `proposed_action` | overwrite | hành động đang chờ duyệt |
| `approval` | overwrite | quyết định của người duyệt, `route_after_approval` đọc |

`events` là field tôi dựa vào nhiều nhất: cả `metrics.py`, `transcripts.py` và event timeline
trên dashboard đều đọc từ đúng một nguồn này.

## 4. Scenario results

Chạy đầy đủ với Gemini, 3 phút 35 giây, không lỗi API. `success_rate` 100%,
`avg_nodes_visited` 6.4.

| Scenario | Expected route | Actual route | Success | Retries | Interrupts | Latency (ms) |
|---|---|---|---|---:|---:|---:|
| S01_simple | simple | simple | ✓ | 0 | 0 | 10.552 |
| S02_tool | tool | tool | ✓ | 0 | 0 | 50.007 |
| S03_missing | missing_info | missing_info | ✓ | 0 | 0 | 53.463 |
| S04_risky | risky | risky | ✓ | 0 | 1 | 27.125 |
| S05_error | error | error | ✓ | 2 | 0 | 12.023 |
| S06_delete | risky | risky | ✓ | 0 | 1 | 56.847 |
| S07_dead_letter | error | error | ✓ | 1 | 0 | 3.788 |

Ba lỗi còn trong state là lỗi cố ý để test retry, không phải lỗi thật: `tool_node` fail hai
lần đầu ở route `error`.

Latency trung bình ~30 giây/scenario. Con số này đo tốc độ Gemini chứ không đo tốc độ
orchestration, vì mỗi run gọi LLM 2–3 lần.

**Test suite:** 28 test. 22 test không cần LLM đã xác nhận pass; 6 test smoke gọi LLM thật đang chạy lại sau khi sửa lỗi skip ở mục 5.3.

| File | Test | Phụ thuộc |
|---|---:|---|
| `test_state.py` | 3 | — |
| `test_routing.py` | 13 | — |
| `test_metrics.py` | 3 | — |
| `test_persistence_evidence.py` | 3 | `langgraph-checkpoint-sqlite` |
| `test_graph_smoke.py` | 6 | LLM API key |

## 5. Failure analysis

**1. Retry / tool failure.** `tool_node` trả kết quả chứa `ERROR` ở hai attempt đầu của route
`error`. `evaluate_node` bắt được, đặt `evaluation_result = needs_retry`, `route_after_evaluate`
đẩy về `retry`. `route_after_retry` so `attempt` với `max_attempts`: còn lượt thì quay lại
`tool`, hết lượt thì sang `dead_letter`. S05 phục hồi ở lần thứ ba, S07 với `max_attempts=1`
đi thẳng dead letter. Vòng lặp không thể chạy vô hạn vì `attempt` là field overwrite và điều
kiện chặn nằm ở routing chứ không nằm trong node.

**2. Risky action không qua approval.** `risky_action_node` chỉ ghi `proposed_action`, không
thực thi gì. Chỉ `tool_node` mới thực thi, mà đường duy nhất tới đó là qua `approval`. Nếu
người duyệt từ chối, `route_after_approval` đẩy sang `clarify` để hỏi phương án an toàn hơn.
`metrics.py` đánh scenario là fail nếu `approval_required` mà `approval is None`, nên bỏ qua
bước duyệt là không thể pass.

**3. Test xanh nhưng không hề chạy.** Đây là lỗi tôi tìm ra trong chính phần của mình. Sáu
test trong `test_graph_smoke.py` bị skip âm thầm dù `.env` có key hợp lệ:

```
tests/test_graph_smoke.py: ssssss
SKIPPED [5] No LLM API key configured
```

`pytest.mark.skipif(...)` đánh giá điều kiện ngay lúc import module test (dòng 15–24), còn
`.env` chỉ được nạp khi import `langgraph_agent_lab.llm` ở dòng 26 — muộn hơn một bước. Nguy
hiểm ở chỗ pytest trả **exit code 0** khi skip: CI xanh, `make test` xanh, nhưng sáu test
end-to-end quan trọng nhất chưa từng chạy. Sửa bằng `tests/conftest.py` gọi `load_env()`,
vì conftest được import trước khi collect.

## 6. Persistence / recovery evidence

`test_persistence_evidence.py` là bằng chứng, ba test đều pass:

- **SQLite checkpointer** ghi ra file thật, không phải in-memory.
- **State history / time travel** — `get_state_history()` trả lại các checkpoint theo
  `thread_id`, đọc lại được state ở từng superstep.
- **Crash-resume** — khôi phục đúng state sau khi mô phỏng crash.

Ba test này fail với `ModuleNotFoundError` cho tới khi chạy `pip install -e '.[sqlite]'`.
`pyproject.toml` có khai báo extra `sqlite` nhưng `make install` chỉ cài `.[dev]`, nên ai
clone repo về chạy `make install && make test` sẽ thấy 3 test đỏ mà không rõ vì sao.

Lưu ý: `resume_success` trong `metrics.json` vẫn là `false` vì `summarize_metrics()` hard-code
giá trị đó, chưa đọc từ run thật. Bằng chứng resume nằm ở test chứ chưa phản ánh vào metrics.

## 7. Extension work

**Dashboard `frontend/index.html`** — một file HTML, không build step, không dependency. Phân
công ghi Streamlit; tôi đổi sang HTML tĩnh vì thứ cần làm chỉ là đọc hai file JSON và vẽ lại,
không đáng thêm một dependency nặng và một process thứ hai. Gồm hàng KPI, biểu đồ phân bố
route, biểu đồ latency, bảng scenario. Bấm một dòng trong bảng thì transcript bên trái nhảy
theo.

Xử lý file thiếu ba lớp: `fetch` bọc `try/catch` và kiểm `res.ok`; validate hình dạng
(`Array.isArray(scenario_metrics) && length`) trước khi thay dữ liệu; chip trạng thái ở góc
phải cho biết đang xem `demo data` hay `outputs/metrics.json`, để không bao giờ nhìn số demo
mà tưởng số thật.

**Event timeline** — tôi chèn dòng trace vào giữa transcript thay vì làm panel riêng, đọc một
lượt là thấy cả câu chuyện:

```
[user]  Timeout failure while processing request
        classify · route=error · source=llm · 4874 ms
        retry · retry attempt 1 of 3 · attempt=1
        tool · failed · tool failed transiently · attempt=1
        evaluate · evaluation=needs_retry
        retry · retry attempt 2 of 3 · attempt=2
        tool · mock lookup succeeded · attempt=2
        evaluate · evaluation=success
[agent] ...
        finalize · attempt=2 · route=error
```

**`transcripts.py`** — chiếu `AgentState` sang transcript. Thuần projection, không bịa nội
dung: mọi thứ hiện trên UI đều truy được về một event graph đã emit. `run-scenarios` giờ ghi
thêm `outputs/transcripts.json`.

**`server.py` + `agent-lab serve`** — API cho chat trực tiếp: `POST /api/chat` chạy một query
qua graph, `POST /api/approve` resume thread đang dừng ở `approval`. Mỗi tin nhắn chạy trên
`thread_id` riêng để `attempt` của lần retry trước không rò sang câu hỏi sau. Đã verify luồng
`interrupt → approve → resume`. Phần UI cho chat trực tiếp chưa làm.

**Bug sửa ngoài phần mình:** `metric_from_state()` không bao giờ set `latency_ms` nên mọi
scenario ra 0 và biểu đồ latency chết, dù `docs/METRICS.md` liệt kê đây là field bắt buộc. Đã
sửa bằng cách cộng `latency_ms` của các event. Cần báo Người 3 để tránh conflict khi merge.

**Chưa làm:** JSON log có cấu trúc cho mỗi run. Dữ liệu đã có sẵn trong `state["events"]` và
`transcripts.py` đã biết đọc, chỉ còn ghi ra `logging` — ước tính ~40 dòng.

## 8. Improvement plan

Nếu có thêm một ngày, theo thứ tự:

1. **JSON log có cấu trúc** — mục duy nhất trong phân công còn thiếu hẳn, và dữ liệu đã sẵn.
2. **Tách latency LLM khỏi latency orchestration.** 57 giây của S06 gần như toàn bộ là thời
   gian chờ Gemini, nên `latency_ms` hiện không nói gì về graph.
3. **Chặn test skip trong CI** — assert số test tối thiểu, để lỗi ở mục 5.3 không tái diễn
   dưới dạng khác.
4. **Đưa `resume_success` thành số đo thật** thay vì hard-code `false`.
5. **Gộp `sqlite` vào extra `dev`** để `make install && make test` chạy sạch từ máy trắng.

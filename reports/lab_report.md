# Báo cáo Lab Ngày 08

## 1. Thông tin nhóm

- Tên nhóm: **3B2+1B1**
- Thành viên:

| Phân công | Name |
|---|---|
| Người 1 | Nguyễn Văn Tiến |
| Người 2 | Nguyễn Văn Minh |
| Người 3 | Huỳnh Hoàng Việt |
| Người 4 | Trần Thị Thanh Tâm |

- Repository/commit: `c24975d`
- Ngày thực hiện: 25/08/2026

## 2. Kiến trúc hệ thống

Hệ thống là một agent xử lý yêu cầu hỗ trợ được xây dựng bằng LangGraph. Quy trình
gồm bước tiếp nhận yêu cầu, phân loại bằng LLM, định tuyến có điều kiện, thực thi
công cụ, đánh giá kết quả, thử lại khi có lỗi, yêu cầu con người phê duyệt các hành
động rủi ro, chuyển yêu cầu không thể xử lý sang dead-letter và ghi nhận kết quả
cuối cùng. Mọi nhánh đều kết thúc qua `finalize -> END`, nhờ đó mỗi kịch bản đều có
đầy đủ lịch sử sự kiện để phục vụ kiểm tra và tính toán chỉ số.

Thiết kế các luồng chính:

| Route | Luồng dự kiến |
|---|---|
| `simple` | `intake -> classify -> answer -> finalize` |
| `tool` | `intake -> classify -> tool -> evaluate -> answer -> finalize` |
| `missing_info` | `intake -> classify -> clarify -> finalize` |
| `risky` | `intake -> classify -> risky_action -> approval -> tool -> ... -> finalize` |
| `error` | `intake -> classify -> retry -> tool -> evaluate`, sau đó chuyển đến `answer` hoặc `dead_letter` |

## 3. Lược đồ trạng thái

| Trường | Reducer | Mục đích |
|---|---|---|
| `thread_id` | ghi đè | Định danh ổn định dùng cho checkpoint và truy vết lần chạy. |
| `scenario_id` | ghi đè | Liên kết trạng thái khi chạy với chỉ số của kịch bản. |
| `query` | ghi đè | Lưu yêu cầu người dùng đã được chuẩn hóa. |
| `route` | ghi đè | Lưu route do bộ phân loại xác định. |
| `risk_level` | ghi đè | Xác định yêu cầu có cần phê duyệt hay không. |
| `attempt` | ghi đè | Theo dõi số lần thử lại có giới hạn. |
| `max_attempts` | ghi đè | Quy định số lần thử tối đa cho từng kịch bản. |
| `evaluation_result` | ghi đè | Quyết định thử lại hay trả lời sau khi chạy công cụ. |
| `pending_question` | ghi đè | Lưu câu hỏi làm rõ đối với yêu cầu chưa đầy đủ. |
| `proposed_action` | ghi đè | Mô tả hành động rủi ro trước khi xin phê duyệt. |
| `approval` | ghi đè | Ghi nhận quyết định của con người trong luồng HITL. |
| `final_answer` | ghi đè | Lưu phản hồi cuối cùng dành cho người dùng. |
| `messages` | nối thêm | Lưu dấu vết hội thoại và thông tin gỡ lỗi ngắn gọn. |
| `tool_results` | nối thêm | Lưu kết quả từng lần gọi công cụ để đánh giá và kiểm tra. |
| `errors` | nối thêm | Ghi lại ngữ cảnh lỗi và quá trình thử lại. |
| `events` | nối thêm | Cung cấp dữ liệu theo từng node cho metrics và báo cáo. |

## 4. Kết quả chạy kịch bản

| Chỉ số | Giá trị |
|---|---:|
| Tổng số kịch bản | 7 |
| Tỷ lệ thành công | 100,00% |
| Số node trung bình đã đi qua | 6,43 |
| Tổng số lần thử lại | 3 |
| Tổng số sự kiện phê duyệt/HITL | 2 |
| Khôi phục thành công | Có |

| Kịch bản | Route dự kiến | Route thực tế | Thành công | Số node | Thử lại | Ngắt chờ duyệt | Lỗi |
|---|---|---|---:|---:|---:|---:|---|
| `S01_simple` | `simple` | `simple` | Có | 4 | 0 | 0 | Không |
| `S02_tool` | `tool` | `tool` | Có | 6 | 0 | 0 | Không |
| `S03_missing` | `missing_info` | `missing_info` | Có | 4 | 0 | 0 | Không |
| `S04_risky` | `risky` | `risky` | Có | 8 | 0 | 1 | Không |
| `S05_error` | `error` | `error` | Có | 10 | 2 | 0 | Chưa có kết quả công cụ, sau đó dịch vụ thượng nguồn bị timeout; hệ thống thử lại trong giới hạn. |
| `S06_delete` | `risky` | `risky` | Có | 8 | 0 | 1 | Không |
| `S07_dead_letter` | `error` | `error` | Có | 5 | 1 | 0 | Hết số lần thử lại tối đa (max_attempts=1); yêu cầu được xử lý qua dead-letter. |

## 5. Tổng kết đánh giá

| Chỉ số | Giá trị |
|---|---:|
| Điểm đánh giá | 100/100 |
| Tỷ lệ điểm | 100,00% |

| Tiêu chí | Đạt | Điểm | Chi tiết |
|---|---:|---:|---|
| `route_accuracy` | Có | 30/30 | Route thực tế khớp route dự kiến, đạt 7/7 kịch bản. |
| `completion` | Có | 20/20 | Mỗi kịch bản đều tạo câu trả lời cuối hoặc câu hỏi làm rõ, đạt 7/7. |
| `approval_path` | Có | 15/15 | Các kịch bản rủi ro đều ghi nhận quyết định phê duyệt/HITL, đạt 2/2. |
| `retry_coverage` | Có | 10/10 | Các kịch bản lỗi đều đi qua node `retry` ít nhất một lần, đạt 2/2. |
| `bounded_retry` | Có | 10/10 | Số lần thử lại luôn nằm trong giới hạn đã cấu hình. |
| `metrics_coverage` | Có | 10/10 | Metrics chứa ID kịch bản, route dự kiến và route thực tế. |
| `persistence_resume` | Có | 5/5 | Metrics có bằng chứng về khôi phục và lịch sử trạng thái. |

## 6. Phân tích các tình huống lỗi

### 6.1. Lỗi công cụ hoặc dịch vụ thượng nguồn

Các kịch bản thuộc route `error` có thể gặp timeout, không nhận được kết quả công
cụ hoặc nhận kết quả không đạt yêu cầu. Agent chuyển qua node `retry` và chỉ thử
lại tối đa theo `max_attempts`. Nếu vẫn thất bại, luồng đi đến `dead_letter` rồi
`finalize`, bảo đảm không lặp vô hạn và người dùng vẫn nhận được phản hồi cuối.

Trong lần chạy gần nhất, `S05_error` đã thử lại hai lần do chưa có kết quả và dịch
vụ thượng nguồn bị timeout. Kịch bản vẫn hoàn tất đúng route.

### 6.2. Hành động rủi ro chưa được phê duyệt

Các yêu cầu hoàn tiền, xóa dữ liệu, hủy dịch vụ, gửi email hoặc gây tác động bên
ngoài không được thực thi trực tiếp. Agent tạo `proposed_action`, chuyển qua node
`approval` và chỉ gọi công cụ khi đã nhận quyết định chấp thuận. Nếu bị từ chối,
luồng chuyển đến `clarify` để người dùng bổ sung hoặc điều chỉnh yêu cầu.

Hai kịch bản rủi ro `S04_risky` và `S06_delete` đều đi qua bước phê duyệt trước khi
tiếp tục, đúng với yêu cầu an toàn của hệ thống.

### 6.3. Lỗi nhà cung cấp LLM

Khi chạy với model `gemini-2.5-flash`, hệ thống hoàn tất 7/7 kịch bản bằng LLM thực tế
mà không gặp lỗi timeout hay `429 RESOURCE_EXHAUSTED`. Cơ chế retry/backoff và fallback
vẫn được duy trì để bảo đảm đồ thị luôn hoàn tất an toàn nếu nhà cung cấp gặp sự cố.

Không có kịch bản nào thất bại trong bộ metrics gần nhất.

## 7. Bằng chứng persistence và recovery

Lịch sử trạng thái được ghi nhận cho từng `thread_id`. Bộ kiểm thử SQLite kiểm tra
checkpoint trên đĩa, truy xuất lịch sử trạng thái và khả năng tiếp tục xử lý sau
khi tiến trình bị gián đoạn. Kết quả metrics ghi nhận `resume_success = true`, cho
thấy graph có thể khôi phục và tiếp tục từ checkpoint thay vì chạy lại từ đầu.

## 8. Phần mở rộng đã thực hiện

Nhóm đã thực hiện các phần mở rộng sau:

- Sinh kết quả đánh giá xác định từ `MetricsReport` và ghi vào
  `outputs/evaluation.json`.
- Sinh báo cáo trực tiếp từ `outputs/metrics.json`, giúp kết quả kịch bản, điểm
  đánh giá và phân tích lỗi đồng bộ với lần chạy gần nhất.
- Tích hợp giao diện trực quan hóa kết quả đánh giá, route, retry, approval và
  trạng thái hoàn tất của từng kịch bản.
- Xuất lịch sử trạng thái `outputs/state_history.json` theo đúng cấu trúc `StateSnapshot`
  chuẩn của LangGraph (`get_state_history()`), phân tách rõ giữa audit reducer và state snapshot.

## 9. Kế hoạch cải tiến

Nếu có thêm thời gian, nhóm sẽ bổ sung độ trễ và trạng thái node thành các trường
bắt buộc trong event schema. Giao diện quan sát cũng sẽ được mở rộng để liên kết
`thread_id`, route, số lần thử lại, quyết định phê duyệt và kết quả cuối của từng
lần chạy. Ngoài ra, nhóm sẽ bổ sung cảnh báo quota, chính sách backoff cho LLM và
ảnh chụp hoặc log minh chứng cho quá trình khôi phục SQLite.

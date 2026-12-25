# Bàn giao Student 2 · 18/12/2026

Đợt kiểm thử trên nhánh Student 2 xác minh hai Resource Manager, recovery cục bộ, harness hai DB và giao tiếp với các adapter thật. Bản `develop` đã chạy thêm COMMIT, ABORT và gửi lại cùng key xuyên suốt ba module. Xem [hướng dẫn tích hợp](../../README.md), [báo cáo Student 2](TEST_REPORT.md) và [hợp đồng API](API_CONTRACT.md). [Handoff ban đầu](Codex_Handoff_Student2_2PC.md) là mốc trước khi thực hiện Bước 33.8.

## Đối chiếu đề gốc

`project_request.docx` yêu cầu hai database server độc lập có khóa cục bộ, tentative write, rollback, nhận quyết định 2PC và phục hồi sau crash. Tương ứng với Chương 1 mục 1.3.2 và Chương 8 mục 8.5 của giáo trình. Trạng thái ban đầu của checkout Student 2 gồm commit `660f483` và các thay đổi chưa commit ở bước 31–33.

| Phần | Bên phụ trách | Ranh giới |
|---|---|---|
| TP Monitor | Student 1 | Sinh GUID, BEGIN/END/ABORT toàn cục, thu phiếu, ghi quyết định và retry đến khi có ACK |
| Airline và Hotel | Student 2 | BEGIN và RESERVE cục bộ, kiểm tra sức chứa, lưu phiếu, COMMIT/ABORT, discovery và replay idempotent |
| Booking và chaos | Student 3 | Ghi journal theo idempotency key, chuyển cùng GUID cho hai RM, gọi END hoặc yêu cầu ABORT, tạo lỗi qua proxy |

## Luồng tích hợp theo source đã đọc

1. Client gọi `POST /api/transactions` của Coordinator. `TravelTransaction.Id` lấy từ `Guid.NewGuid()`. Client nhận `transactionId`.
2. Trên từng RM, Client gọi `/transactions/begin` rồi `/transactions/reserve` bằng `transaction_id`. Hai chặng có thể chạy song song. Nếu một chặng bị từ chối, gọi `POST /api/transactions/{id}/abort` tại Coordinator. Luồng bình thường gọi `POST /api/transactions/{id}/end` sau khi cả hai chặng đã ghi tạm.
3. Coordinator gửi `POST /api/2pc/prepare` với `transactionId` cho từng RM. Hai YES mới đủ điều kiện COMMIT. Nếu thiếu phiếu, lưu quyết định ABORT. Phân biệt NO đã ghi và NO_RESPONSE.
4. Theo `CoordinatorService.cs`, Coordinator lưu trạng thái quyết định và log trước thông báo, sau đó gửi `/api/2pc/commit` hoặc `/api/2pc/abort`. Sau khi ghi cục bộ nguyên tử, RM trả ACK với ID và trạng thái cuối. Nếu ACK bị mất, lặp cùng quyết định.
5. Sau restart, đối chiếu `GET /transactions?status=PREPARED` của từng RM với `GET /api/transactions/{id}` và `/api/transactions/{id}/logs` của Coordinator. Nếu chưa có quyết định, tiếp tục giữ chỗ. Nếu đã có, Coordinator phát lại quyết định đó. Không có worker tự finalize tại RM. ACTIVE cũng không tự hết hạn tại RM.

## Cập nhật tích hợp trên develop · 25/12/2026

Các ghi chú thiếu DbContext, lệch URL của proxy và yêu cầu checkout để reset DB thuộc đợt kiểm tra cũ. Trên bản sửa từ `d12f4d5`, Coordinator build được, có cấu hình đường dẫn dữ liệu riêng và kết nối với hai RM qua adapter camelCase. Client tiếp tục dùng snake_case để giữ chỗ. Kết quả và giới hạn kiểm thử nằm trong [báo cáo tích hợp](../../INTEGRATION_TESTS.md).

- Student 1 theo dõi log quyết định và hai ACK. S7 dừng Coordinator giữa lúc phát COMMIT rồi mở lại cùng DB.
- Student 2 đối chiếu `rm-state.json` với trạng thái từng RM. S4 cần giải phóng chỗ, S5 và S6 phải áp dụng COMMIT đúng một lần dù nhận lại quyết định.
- Student 3 dùng `config/merged-chaos.json`, kiểm tra đường dẫn 2PC, trace và số lần kích hoạt từng lỗi. S3b cố tình tắt chống trùng để chứng minh bộ kiểm tra phát hiện đặt trùng.

Chạy theo [README gốc](../../README.md). Không đưa DB, log cá nhân, venv hoặc cache vào Git. Không dùng `init_db.py` hay `seed_data.py` trên DB hiện có để chạy kịch bản tích hợp.

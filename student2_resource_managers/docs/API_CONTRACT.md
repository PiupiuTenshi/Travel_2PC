# API contract của Airline và Hotel

Cùng contract với base URL `http://127.0.0.1:8001` (airline) và `http://127.0.0.1:8002` (hotel). POST nhận `application/json`. `GET /openapi.json` mô tả route và validation. Các ví dụ bên dưới bổ sung response thực tế của những route chưa khai báo response model. ID ví dụ chỉ để minh họa.

## 1. Client ghi tạm và API gốc

Mọi POST bên dưới yêu cầu `{"transaction_id":"T"}`. Riêng RESERVE yêu cầu `{"transaction_id":"T","resource_id":"FL001","quantity":2}`. Chuỗi strict, bỏ khoảng trắng hai đầu, không rỗng. Quantity là số nguyên dương, không nhận `true`, `2.0` hoặc `"2"`. Cấm trường thừa. Trong luồng nhóm, thay T bằng đúng GUID do Coordinator cấp. Dùng cùng ID tại cả hai RM.

| POST | Ví dụ HTTP 200 của Airline |
|---|---|
| `/transactions/begin` | `{"service":"airline","transaction_id":"T","status":"ACTIVE","created":true}` |
| `/transactions/reserve` | `{"service":"airline","reservation_id":"T:FL001","transaction_id":"T","resource_id":"FL001","quantity":2,"status":"PENDING","created":true}` |
| `/transactions/prepare` | `{"service":"airline","transaction_id":"T","status":"PREPARED","vote":"YES","already_prepared":false}` |
| `/transactions/commit` | `{"service":"airline","transaction_id":"T","status":"COMMITTED","confirmed_reservations":1,"already_committed":false}` |
| `/transactions/abort` | `{"service":"airline","transaction_id":"U","status":"ABORTED","cancelled_reservations":1,"already_aborted":false}` |

Số reservation là số dòng, không phải tổng ghế/phòng. Các ví dụ COMMIT và ABORT thuộc hai giao dịch riêng.

- BEGIN lặp trả trạng thái hiện tại với `created:false`, kể cả trạng thái cuối. ABORT trước BEGIN tạo bản ghi ABORTED với `cancelled_reservations:0` để chặn bản tin đến muộn.
- RESERVE chỉ chấp nhận ACTIVE. Lặp cùng ID, resource và quantity trả cùng reservation với `created:false`. Đổi số lượng của cùng cặp trả 409. Resource khác tạo dòng mới nếu đủ chỗ. Sau PREPARE, cả RESERVE lặp cũng bị từ chối.
- PREPARE lặp khi PREPARED trả YES với `already_prepared:true`. Phải đọc `vote` trong body. HTTP 200 có thể là NO.
- Quyết định lặp hợp lệ trả `{"service":"airline","transaction_id":"T","status":"COMMITTED","already_committed":true}` hoặc `{"service":"airline","transaction_id":"U","status":"ABORTED","already_aborted":true}`. Không có bộ đếm ở lần lặp.

Các response PREPARE đặc biệt, mỗi dòng là một ví dụ độc lập.

```jsonl
{"service":"hotel","transaction_id":"X","status":"ABORTED","vote":"NO","reason":"Transaction does not exist","already_aborted":false}
{"service":"hotel","transaction_id":"Y","status":"ABORTED","vote":"NO","reason":"No PENDING reservation","already_aborted":false}
{"service":"hotel","transaction_id":"X","status":"ABORTED","vote":"NO","reason":"Transaction already aborted","already_aborted":true}
{"service":"hotel","transaction_id":"Z","status":"COMMITTED","vote":"YES","already_committed":true}
```

Một NO mới chỉ được trả sau khi lưu ABORTED thành công. Sau COMMITTED, YES xác nhận kết quả cũ, không mở lại transaction hay cho phép tái sử dụng ID. Trace hiển thị `VOTE_COMMIT (already COMMITTED)` khi nhận lại YES kèm COMMITTED.

## 2. Giao tiếp với ParticipantHttpClient của Student 1

Trong cấu hình `merged-chaos.json`, Coordinator gửi qua cổng 18101 và 18102. Proxy chuyển nguyên yêu cầu tới 8001 và 8002. Bộ kiểm thử dùng `/api/2pc/*` để gây lỗi giữa Coordinator thật và RM. Mock dùng `/transactions/*`. BEGIN và RESERVE từ Client vẫn đi theo mục 1. Trace đọc trường `vote` trong HTTP 200, tách NO khỏi timeout và lỗi HTTP 5xx.

Ba endpoint riêng ánh xạ vào cùng `TransactionManager`. Payload trùng tên trường camelCase mà .NET gửi. Chỉ nhận đúng một trường `transactionId` theo dạng GUID 8-4-4-4-12 chữ thường có dấu gạch nối. Khóa SQLite phân biệt hoa thường. Client phải chuyển nguyên chuỗi từ BEGIN cho hai RM. Không trộn hai kiểu JSON.

```json
{"transactionId":"58b7c5fd-e75f-4813-8113-561b41f09ad6"}
```

| POST | Ví dụ HTTP 200 |
|---|---|
| `/api/2pc/prepare` | `{"transactionId":"58b7c5fd-e75f-4813-8113-561b41f09ad6","vote":"YES","status":"PREPARED"}` |
| `/api/2pc/prepare` khi đã hủy | `{"transactionId":"b6521280-d8c4-4666-a443-cda27aabe2c0","vote":"NO","status":"ABORTED"}` |
| `/api/2pc/commit` | `{"transactionId":"58b7c5fd-e75f-4813-8113-561b41f09ad6","status":"COMMITTED"}` |
| `/api/2pc/abort` | `{"transactionId":"b6521280-d8c4-4666-a443-cda27aabe2c0","status":"ABORTED"}` |

PREPARE sau COMMIT trả cùng ID, `"vote":"YES","status":"COMMITTED"`. Adapter không trả `service`, `reason` hay cờ lặp. Mã C# hiện kiểm tra ID và vote ở pha 1, ID và status ở pha 2. ACK lặp có cùng hình dạng. Hai giao diện dùng chung dữ liệu. Không cần gọi pha 1 hoặc pha 2 hai lần qua cả hai URL.

## 3. Tra cứu và phát hiện giao dịch chờ

| GET | Response HTTP 200 |
|---|---|
| `/` | `{"service":"Airline Resource Manager","message":"Airline Server is running"}` |
| `/health` | `{"service":"hotel","status":"healthy"}`. Đây là liveness, không kiểm tra ghi DB |
| `/transactions/{transaction_id}` | `{"service":"airline","transaction_id":"T","status":"PREPARED","created_at":"2026-12-18 08:00:00","updated_at":"2026-12-18 08:00:01"}` |
| `/transactions` | Trả toàn bộ, sắp theo `created_at` rồi `transaction_id` |
| `/transactions?status=PREPARED` | `{"service":"airline","transactions":[{"transaction_id":"T","status":"PREPARED","created_at":"2026-12-18 08:00:00","updated_at":"2026-12-18 08:00:01"}],"count":1}` |
| `/resources` | Danh sách theo `resource_id`. Ví dụ dưới đây dùng DB chỉ có một resource |

```json
{
  "service": "airline",
  "resources": [
    {"resource_id":"FL001","resource_name":"Flight Hanoi - HCMC","total_capacity":10,"pending_capacity":3,"confirmed_capacity":2,"available_capacity":5}
  ],
  "count": 1
}
```

`status` chỉ nhận `ACTIVE`, `PREPARED`, `COMMITTED`, `ABORTED` viết hoa. Danh sách rỗng trả mảng rỗng và `count:0`. Thời gian do SQLite CURRENT_TIMESTAMP ghi theo UTC. Discovery chỉ đọc. Khi phát hiện PREPARED, đối chiếu ID với log của Coordinator, chờ phát lại quyết định đã ghi. Không suy ra ABORT từ 404, mất kết nối hay thời gian chờ.

## 4. Lỗi và retry

| HTTP / sự kiện | Ví dụ hoặc dấu hiệu | Xử lý |
|---|---|---|
| 404 | `{"detail":"Transaction does not exist"}` khi GET ID lạ | Kiểm tra đúng RM và ID |
| 409 | `{"detail":"Insufficient capacity: requested=8, available=7"}` | RESERVE không tạo dòng. Client yêu cầu Coordinator hủy nếu thiếu một chặng |
| 409 | `{"detail":"Conflicting reservation already exists"}` hoặc `{"detail":"Transaction is not ACTIVE"}` | Kiểm tra lại payload hoặc đọc trạng thái |
| 409 | `{"detail":"Transaction does not exist"}` khi COMMIT ID lạ hoặc `{"detail":"Cannot ABORT a COMMITTED transaction"}` | Không coi là ACK. Đối chiếu log, không đảo quyết định |
| 422 | `{"detail":[{"type":"int_type","loc":["body","quantity"],"msg":"Input should be a valid integer","input":"2"}]}` | Sửa dữ liệu. Bộ lọc sai có `loc` là `["query","status"]` |
| 500 | Lỗi SQLite có thể trả text `Internal Server Error` | Không có phiếu hay ACK hợp lệ |
| Timeout, ngắt kết nối, mất ACK | Không biết thao tác đã ghi hay chưa | Gửi lại cùng ID, cùng nội dung. Không tạo ID mới để thay thế một giao dịch chưa rõ kết quả |

Coordinator chỉ chọn COMMIT khi đã thu đủ YES. Thiếu phản hồi ở pha 1 có thể dẫn đến GLOBAL_ABORT dù một RM đã lưu PREPARED. Sau khi ghi quyết định, phải phát lại **chính quyết định đó** cho tới khi có ACK hợp lệ. Thời gian chờ SQLite 10 giây có thể dài hơn timeout HTTP C# 2 giây. Mất kết nối không đảm bảo thao tác trên server đã dừng.

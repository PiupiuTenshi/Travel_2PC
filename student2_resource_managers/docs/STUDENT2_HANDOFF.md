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

## Điểm tích hợp cần nhóm xác nhận

**Student 1** · [Sang](https://github.com/PiupiuTenshi/Travel_2PC/tree/99463c0bf462ef51523b15a91cc95aacdfca882e) và develop tại `99463c0`.

- Bản sao tạm của `Travel.Coordinator` restore thành công, build lỗi CS0234/CS0246 ở `Program.cs` và `Services/CoordinatorService.cs`. Git thiếu namespace `Travel.Coordinator.Data` và định nghĩa `CoordinatorDbContext`. Cũng chưa thấy định nghĩa `SqliteDurabilityInterceptor` mà Program đăng ký. Student 1 cần cung cấp bản build đủ source. Không có thay đổi nào vào Coordinator.
- `ParticipantHttpClient.cs` dùng camelCase và `/api/2pc/*`. RM bổ sung adapter, giữ nguyên `/transactions/*` cho API đã bàn giao. Cần thống nhất dùng GUID chữ thường nguyên vẹn, có chấp nhận YES kèm COMMITTED khi PREPARE đến muộn hay cần xử lý riêng tại Coordinator. Bản C# đã đọc chỉ xét ID và vote.
- `appsettings.json` mặc định trỏ 5101/5102. Để kết nối trực tiếp với RM, đặt hai biến dưới đây trong terminal Coordinator **chỉ khi các địa chỉ đó là server tích hợp cô lập**. Nếu chạy qua proxy, thay bằng URL listener của proxy.

```powershell
$env:Participants__Airline = 'http://127.0.0.1:8001/'
$env:Participants__Hotel = 'http://127.0.0.1:8002/'
```

- Source đặt timeout 2 giây, ACTIVE TTL 120 giây, quét retry 5 giây và backoff 2, 4, 8, 16 rồi tối đa 30 giây. Cần xác nhận thực nghiệm durable log, recovery và retry khi chạy được bản đầy đủ. Không đổi URL hay thời gian chờ trong source nhóm.

**Student 3** · [student3](https://github.com/PiupiuTenshi/Travel_2PC/tree/44a674d16533f1ab0ef618f28af42c9d7bc69832/student3_client_chaos) tại `44a674d`.

- `Sv2ResourceManagerAdapter` gửi đúng BEGIN/RESERVE. Token thuộc journal Client. Không thêm token vào request RM. Cùng token cần tiếp tục cùng giao dịch theo journal, đặc biệt khi mất phản hồi END. Chưa chạy toàn bộ `BookingClient` hoặc xác minh chống tính phí trùng.
- `scenarios/catalog.py` nhắm `/transactions/prepare` và `/transactions/commit`, trong khi C# gửi `/api/2pc/prepare` và `/api/2pc/commit`. Student 3 cần xác nhận rule và cách ghi trace cho path thực tế, kiểm tra rule đã fired, xử lý NO trong body HTTP 200. Proxy thử nghiệm riêng đã làm mất response RESERVE.
- `config/real.example.json` bật `reset_db=true`. Chỉ dùng bản sao dùng một lần, không trỏ `sv2_dir` vào repo đang giữ DB. Không dùng DB hay cổng server chính cho chaos.

## Khi nhận đủ module

Chạy quy trình trên dữ liệu mới, kiểm tra cùng ID trong journal, log quyết định, hai ACK và hai DB. Phải quan sát cả hai CONFIRMED cho happy path, không còn PENDING khi ABORT, và retry sau mất ACK hoặc restart không nhân đôi. Thử ngắt Coordinator sau quyết định bền vững nhưng trước khi đủ ACK, khởi động lại và kiểm tra hội tụ. Các mục này đang chờ tích hợp nhóm.

Gói Student 2 cần chứa `airline/`, `hotel/`, `common/`, scripts init/seed, `tests/`, `pytest.ini`, `requirements.txt`, README và tài liệu. Không đưa DB thật, thư mục môi trường, file cache hay dữ liệu test vào gói nộp. Repo hiện đã track một số tệp này từ trước. `.gitignore` chỉ ngăn phát sinh tệp mới. Không reset hoặc tự xóa lịch sử.

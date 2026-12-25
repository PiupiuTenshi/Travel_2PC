# Kiểm thử tích hợp Travel 2PC · 25/12/2026

Bản chạy trên Windows, Python 3.12 và .NET SDK 10, từ `develop` tại `d12f4d5` kèm các thay đổi cục bộ trong đợt đồng bộ. Các ca dùng SQLite riêng. Mỗi lần khởi động lại trong một ca tiếp tục dùng các file của ca đó.

## Kết quả

| Phạm vi | Kết quả trên máy kiểm thử |
|---|---|
| Build và setup | Build Release, kiểm tra pip, restore và publish thành công với hai venv đã có |
| Coordinator | `./scripts/Test-Coordinator.ps1 -BasePort 26110` đạt suite All với participant mock |
| Airline và Hotel | 45/45, gồm 8 test phát hiện giao dịch sau recovery ở Bước 33.8. Hai cảnh báo deprecation từ FastAPI về OpenTelemetry và TestClient |
| Booking Client và Chaos Injector | 83/83 test pytest |
| Tích hợp thật | `./scripts/Test-Integrated.ps1` đạt 11/11 ở lượt `20261225-204528-736861` |
| Đối chiếu mock | `./scripts/Test-Integrated.ps1 -Mock` đạt 11/11 ở lượt `20261225-204747-220170` |
| Chạy demo | Cả hai script Start, đặt chỗ qua CLI và Stop đã chạy thành công. Đã kiểm tra gửi lại cùng key, xung đột cùng key, hết phòng và giải phóng cổng |

## Bằng chứng từ dịch vụ thật

Đọc lại 11 bộ DB bằng SQLite ở chế độ chỉ đọc sau khi các tiến trình đã dừng. Tổng cộng **61 giao dịch**, gồm **38 COMMITTED** và **23 ABORTED**. Cả ba DB khớp ID và trạng thái. Mỗi ID có đúng một quyết định trong TransactionLogs, theo sau là ACK_AIRLINE và ACK_HOTEL. Cả hai cờ ACK đều đã đặt. Kiểm tra integrity và foreign key đạt trên cả 33 file. Không còn giữ chỗ PENDING hay giao dịch PREPARED, không vượt sức chứa. Mã SHA-256 của hai DB ở checkout Student 2 giữ nguyên.

| Ca | Quan sát |
|---|---|
| S1 | Một giao dịch COMMITTED, xác nhận cả ghế và phòng |
| S2 | Có 1 ROOM_SUITE. Lần đầu thành công, lần sau bị Hotel từ chối và Airline hủy giữ ghế |
| S3 | Mất phản hồi END một lần. Client thử lại và giữ nguyên một giao dịch |
| S3b | Tắt idempotency tạo hai COMMIT. Bộ kiểm tra phát hiện đúng vi phạm `no_duplicate_booking` như đối chứng yêu cầu |
| S4 | PREPARE của Hotel trễ 3 giây. Coordinator ghi NO_RESPONSE và quyết định ABORT. Trace nhận phiếu NO đến muộn |
| S5 | Hotel áp dụng COMMIT, mất ACK. Coordinator trả COMMIT_DECIDED, ghi RETRY_SCHEDULED và nhận ACK sau khi gửi lại |
| S6 | Hotel bỏ phiếu YES rồi bị dừng. Lần gửi COMMIT đầu thất bại. Hotel chạy lại và xác nhận khi Coordinator phát lại |
| S7 | Dừng Coordinator khi COMMIT chưa đến Airline. Sau restart vẫn cùng quyết định, phát lại COMMIT, đủ hai ACK. Client retry hai lần |
| S8 | 20 khách tranh 5 ghế và 100 phòng. Đúng 5 COMMITTED và 15 ABORTED |
| S9 | Mô phỏng lỗi Client sau khi giữ chỗ bằng ngoại lệ. Client mở lại journal, tiếp tục cùng ID, lần tiếp theo dùng cache |
| S10 | 100 ghế và 100 phòng. Trong 30 yêu cầu có 24 COMMITTED, 6 ABORTED, 0 UNKNOWN. Có 4 lần trễ PREPARE, 2 lỗi PREPARE, 4 lỗi RESERVE, 7 lần mất ACK COMMIT và 4 lần mất phản hồi END |

Số lần lỗi và tỷ lệ COMMIT ở S10 có thể thay đổi theo lịch xử lý đồng thời. Điều kiện đạt gồm đủ năm rule đã kích hoạt, đủ 30 kết quả cuối, hệ thống ổn định và các bất biến đều đúng. S3b là ca duy nhất yêu cầu vi phạm có chủ đích.

## Cách kiểm tra lại

Chạy các lệnh trong [README](README.md) từ thư mục gốc. Trong `student3_client_chaos/runtime/`, mở `reports/<lượt>/report.md` hoặc `results.json`. Đối chiếu log quyết định theo ID với `runs/<lượt>/<ca>/trace.txt`, `rm-state.json` và thư mục `logs/`. Báo cáo rút gọn trace của S8 và S10, file trace riêng lưu đầy đủ. Các file runtime chỉ lưu trên máy chạy.

Chống trùng phụ thuộc vào journal và key của Client. Không suy rộng kết quả sang việc mất journal hoặc nhiều máy dùng journal độc lập. Không có thử nghiệm trên máy trình bày khác. Docker Compose hiện dùng participant mock. Bản tích hợp thật được chạy bằng PowerShell với `config/merged-chaos.json`.

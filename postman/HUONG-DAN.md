# Travel 2PC · Demo bằng Postman Desktop

## Chuẩn bị

1. Trên máy đã thiết lập dự án, đóng các phiên Start-Integrated, Start-Chaos-Demo hoặc Docker của Travel đang dùng cổng 5000, 8001, 8002, 18100–18102. Trên máy mới, chạy scripts/Setup-Integrated.ps1 theo README trước lần đầu.
2. Nhấp đúp **postman/Start-Demo.cmd**, giữ cửa sổ mở. Khi thấy địa chỉ 127.0.0.1:18299, mở Postman Desktop.
3. Chọn **Import → Files** và chọn **Travel-2PC.postman_collection.json**. Không cần tạo Environment. Nếu có biến demoUrl trùng tên, chọn No environment.
4. Đặt **Settings → General → Request timeout in ms** thành **180000** nếu đang đặt thời gian ngắn. Gửi **00 · Kiểm tra trình demo** để xem 11 đường dẫn. Bước này chỉ kiểm tra trình chạy.
5. Mở **01 · Demo 2PC**. Chọn từng request → **Send** → **Visualize** trong vùng phản hồi. Xem **Test Results** để xác nhận các điều kiện. Chờ hoàn tất trước khi gửi tiếp.
6. Để kiểm tra cả bộ, chọn **Run collection → Run manually**, 1 iteration, giữ thứ tự mặc định. Khi thuyết trình, gửi riêng từng request để xem biểu đồ và log.
7. Sau khi hoàn tất, đóng cửa sổ Start-Demo. Nếu bị timeout, đợi cửa sổ báo kết quả trước khi gửi lại. Mỗi lần Send khởi tạo một lần chạy độc lập.

## Kịch bản và bằng chứng

| Mã | Tình huống | Cần chỉ ra |
|---|---|---|
| S1 | Đặt vé và phòng thành công | Cả hai bên bỏ phiếu YES. Kiểm tra COMMITTED và hai ACK. |
| S2 | Hết phòng, trả lại ghế | Lượt đầu lấy phòng cuối. Lượt sau thất bại lúc giữ phòng, ghế được giải phóng. |
| S3 | Mất phản hồi END, có khóa chống trùng | Client thử lại với cùng khóa. Chỉ một giao dịch được commit. |
| S3b | Đối chứng khi bỏ khóa chống trùng | Hai giao dịch cùng commit. PASS khi phát hiện vi phạm no_duplicate_booking. |
| S4 | Hotel phản hồi PREPARE quá chậm | Quá thời hạn chờ phiếu, Coordinator quyết định ABORT. |
| S5 | Mất ACK sau COMMIT | Tìm COMMIT_DECIDED và RETRY_SCHEDULED trong log. Gửi lại quyết định đến khi đủ ACK. |
| S6 | Hotel dừng sau khi bỏ phiếu YES | Hotel khởi động lại và nhận COMMIT. Kiểm tra không đặt trùng. |
| S7 | Coordinator dừng sau khi ghi COMMIT | Sau khi khởi động lại, Coordinator đọc log và gửi tiếp quyết định cũ. |
| S8 | 20 khách tranh 5 ghế | Đúng 5 giao dịch thành công và 15 giao dịch bị hủy. |
| S9 | Client dừng trước END | Client mới dùng nhật ký để tiếp tục đúng giao dịch. Lần tiếp theo đọc từ bộ nhớ đệm. |
| S10 | 30 lượt đặt với 5 loại lỗi | Không còn kết quả UNKNOWN, không giữ chỗ treo, không đặt trùng hoặc bán vượt. |

## Cách trình bày

- Bắt đầu bằng S1. Giữ chỗ ở cả hai bên, thu phiếu trong PREPARE, ghi quyết định bền vững rồi gửi COMMIT. Mở nhật ký để chỉ ra DECISION_COMMIT đứng trước ACK_AIRLINE và ACK_HOTEL.
- So sánh S2 và S4. S2 có DECISION_ABORT_CLIENT do hết phòng ở bước reserve. S4 đã vào PREPARING và có Hotel=NO_RESPONSE.
- So sánh S4 và S5. Trước quyết định, thiếu phiếu có thể dẫn đến ABORT. Sau khi ghi COMMIT, thiếu ACK chỉ dẫn đến gửi lại quyết định.
- Mở S7 và phần trình tự thông điệp để chứng minh Coordinator phục hồi. Kết bằng S8 để minh họa kiểm soát tồn kho khi có cạnh tranh.
- Nếu được hỏi về đặt trùng, chạy S3 rồi S3b. Đếm mã giao dịch trong nhật ký, vì một yêu cầu nghiệp vụ có thể tạo hai giao dịch. S3b PASS khi bộ kiểm thử bắt đúng lỗi cố tình tạo. Tính nguyên tử của từng giao dịch và chống lặp yêu cầu là hai bảo đảm riêng.
- S10 bật năm quy tắc gây lỗi theo xác suất. Xem notes trong JSON để biết số lần từng lỗi thực sự xảy ra. Không ấn định tỷ lệ commit.

## Phạm vi

Các đường dẫn /run/... thuộc trình chạy demo nội bộ trên 127.0.0.1, dùng cấu hình config/merged-chaos.json. Trình chạy gọi bộ scenarios có sẵn, tự mở và đóng các tiến trình thật, tạo dữ liệu riêng cho mỗi lần chạy. Không phải API nghiệp vụ của Coordinator. Không mở cổng này ra mạng.

HTTP 200 cho biết đã có kết quả. **passed** cho biết đạt tiêu chí kịch bản. **bookings** là kết quả phía client, **coordinator_logs** là lịch sử từng giao dịch. Mở đường dẫn **report** trong JSON để đọc báo cáo hoặc **run_dir** để xem trace.txt và rm-state.json. S8 và S10 chỉ trả phần đầu trace trong Postman.

Nếu không kết nối được, kiểm tra cửa sổ Start-Demo và cổng 18299. Nếu có HTTP 200 nhưng FAIL, xem error và expectations trước khi chạy lại.

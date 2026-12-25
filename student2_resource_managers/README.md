# Track B · Student 2 · Airline & Hotel Resource Managers

Hai dịch vụ FastAPI giữ chỗ, bỏ phiếu và áp dụng quyết định 2PC trên hai tệp SQLite riêng. Xem [API contract](docs/API_CONTRACT.md), [kết quả kiểm thử](docs/TEST_REPORT.md) và [bàn giao tích hợp](docs/STUDENT2_HANDOFF.md).

**Chạy demo an toàn** bằng `tests/demo.py` hoặc `pytest`. Cả hai tạo DB tạm và dùng cổng localhost do hệ điều hành cấp. Không chạy `init_db.py`, `seed_data.py` hoặc cấu hình chaos có `reset_db=true` trên checkout chứa dữ liệu cần giữ.

Khi kiểm thử cả nhóm, chạy `./scripts/Test-Integrated.ps1` ở [thư mục gốc](../README.md). Harness đặt biến `TRAVEL_RM_DB` riêng cho mỗi tiến trình rồi khởi động lại với chính đường dẫn đó khi thử recovery. Nếu không đặt biến, hai entrypoint vẫn dùng `data/airline.db` và `data/hotel.db`. Biến này chỉ áp dụng cho entrypoint dịch vụ. Các script init và seed thủ công có đường dẫn riêng.

## Môi trường Windows PowerShell

Chạy từ thư mục chứa README. Dùng Python 3.12. Có thể dùng venv của Student 2 đã tạo theo hướng dẫn ở [README gốc](../README.md) hoặc tạo venv riêng theo ví dụ dưới đây.

```powershell
py -3.12 -m venv .venv-rm
$py = (Resolve-Path .\.venv-rm\Scripts\python.exe).Path
& $py -m pip install -r requirements.txt
```

[Báo cáo trên nhánh Student 2](docs/TEST_REPORT.md) lưu kết quả trước khi tích hợp. Chạy Python ở chế độ mặc định để các kiểm thử có thể dùng `assert`.

## Kiểm thử và demo

```powershell
& $py -m pytest -v
& $py -m pytest -q tests/test_recovery_discovery.py
& $py -m pytest -vs tests/test_two_participants.py
& $py tests/demo.py
```

`pytest.ini` thu thập cả các script cũ có hàm `main`, `run_test` hoặc `run_tests`. Kịch bản hai participant chạy Uvicorn thật, tự tạo ID mới và mô phỏng quyết định Coordinator trong test. Quan sát `happy`, `no`, `lost_yes`, `offline_commit`, `offline_abort`, `lost_commit_ack` và `lost_abort_ack`. Muốn theo dõi riêng một ca, thêm `-k offline_commit`.

### Quan sát giữ chỗ và rollback

Giữ cửa sổ `demo.py` mở. Sao chép hai dòng gán `$air` và `$hotel` mà demo in ra vào PowerShell thứ hai. Chỉ dùng **hai URL tạm** này. Có thể mở `"$air/docs"` và `"$hotel/docs"` trên trình duyệt.

Ví dụ sau đóng vai người kiểm thử, chọn ABORT cho cả hai để quan sát giải phóng chỗ. Khi tích hợp, chỉ Coordinator được quyết định kết quả.

```powershell
$id = [guid]::NewGuid().ToString()
function Send-RmDemoRequest($url, $body) {
    Invoke-RestMethod -Method Post -Uri $url -ContentType 'application/json' -Body ($body | ConvertTo-Json) -ErrorAction Stop
}
foreach ($rm in @($air, $hotel)) {
    Send-RmDemoRequest "$rm/transactions/begin" @{transaction_id=$id}
}
Send-RmDemoRequest "$air/transactions/reserve" @{transaction_id=$id; resource_id='FL001'; quantity=3}
Send-RmDemoRequest "$hotel/transactions/reserve" @{transaction_id=$id; resource_id='ROOM_STANDARD'; quantity=1}
foreach ($rm in @($air, $hotel)) {
    Send-RmDemoRequest "$rm/api/2pc/prepare" @{transactionId=$id}
    Invoke-RestMethod "$rm/transactions?status=PREPARED"
}
foreach ($rm in @($air, $hotel)) {
    Send-RmDemoRequest "$rm/api/2pc/abort" @{transactionId=$id}
    (Invoke-RestMethod "$rm/resources").resources
}
```

Mỗi RM trả `ACTIVE`, rồi `PENDING`, sau đó `YES` với `PREPARED`. Truy vấn cho thấy một ID chờ. Sau ABORT, `FL001` có lại 10 ghế, `ROOM_STANDARD` có lại 5 phòng. Nhấn Enter trong cửa sổ demo để dừng hai tiến trình và bỏ DB tạm. Muốn xem COMMIT sau sự cố, chạy test `offline_commit` ở trên.

## Chạy hai dịch vụ lâu dài

Hai module `airline.main` và `hotel.main` lần lượt dùng `data/airline.db` và `data/hotel.db` bên cạnh mã nguồn. Chỉ trên **bản cài mới chưa có cả hai tệp**, tạo schema bằng `& $py init_db.py` rồi nạp danh mục bằng `& $py seed_data.py`. Không chạy hai lệnh này khi khởi động lại. Không xóa hoặc thay tệp SQLite hay journal để xử lý giao dịch treo.

Mở hai terminal tại root với cùng môi trường Python. Nếu dùng `.venv-rm` như trên, chạy mỗi lệnh ở một terminal riêng.

```powershell
.\.venv-rm\Scripts\python.exe -m uvicorn airline.main:app --host 127.0.0.1 --port 8001
.\.venv-rm\Scripts\python.exe -m uvicorn hotel.main:app --host 127.0.0.1 --port 8002
```

Đọc `GET /health`, `GET /resources` và `GET /transactions?status=PREPARED` trên từng cổng. Swagger ở `/docs`, OpenAPI ở `/openapi.json`. Chỉ dùng trên localhost trong môi trường tin cậy. Các endpoint chưa có xác thực.

## Trạng thái và lưu trữ

| Trạng thái trước | Sự kiện | Kết quả cục bộ |
|---|---|---|
| Chưa có | BEGIN | ACTIVE |
| Chưa có | ABORT hoặc PREPARE | ABORTED lưu bền vững. PREPARE trả NO |
| ACTIVE | RESERVE hợp lệ | ACTIVE với reservation PENDING |
| ACTIVE | PREPARE có PENDING | PREPARED, YES sau khi ghi thành công |
| ACTIVE | PREPARE thiếu PENDING | ABORTED, NO sau khi ghi thành công |
| PREPARED | GLOBAL_COMMIT | COMMITTED, tất cả PENDING thành CONFIRMED |
| ACTIVE hoặc PREPARED | GLOBAL_ABORT | ABORTED, tất cả PENDING thành CANCELLED |
| COMMITTED hoặc ABORTED | Quyết định lặp | Giữ nguyên. Quyết định ngược trả 409 |

- `common/schema.sql` định nghĩa `resources` (ID, tên, tổng sức chứa), `transactions` (ID, trạng thái, thời gian tạo/cập nhật) và `reservations` (ID, hai khóa ngoại, số lượng dương, trạng thái, thời gian tạo). Cặp transaction/resource là duy nhất. Có index theo resource/status và theo transaction.
- `common/transaction_manager.py` mở connection theo thao tác, bật foreign keys, dùng `BEGIN IMMEDIATE` trước khi đọc và ghi. SQLite tuần tự hóa writer trong **một tệp** giữa các thread/process. Không giữ transaction SQLite mở trong lúc chờ mạng. Khóa logic sau YES là bản ghi PENDING bền vững.
- Số còn lại bằng tổng trừ PENDING và CONFIRMED. CANCELLED không chiếm chỗ. `GET /resources` là ảnh chụp tại lúc đọc. RESERVE kiểm tra lại trong cùng giao dịch với INSERT.
- Khi quyết định đến, thay đổi reservation và transaction trong cùng local commit. SQLite hoàn tác phần chưa commit khi mở lại sau crash. Tùy chọn journal và synchronous quan sát được ghi trong báo cáo. Không thay schema hoặc chuyển WAL mode.
- Khi restart, RM đọc trạng thái đã lưu. PREPARED vẫn giữ chỗ vô thời hạn nếu chưa nhận quyết định. Đây là tính blocking của 2PC. Không tự hủy theo timeout. Trường hợp một RM đã COMMITTED và RM kia vẫn PREPARED cần phát lại cùng GLOBAL_COMMIT.
- HTTP dùng `vote_prepare`. Hàm Python cũ `prepare_transaction` chỉ dành cho luồng legacy. Nó ném `ValueError` khi chưa có PENDING hoặc đã kết thúc và không tạo phiếu NO. Không dùng ngoại lệ đó làm kết quả bỏ phiếu.

Phạm vi môn học, các vai trò và các điểm cần xác nhận với nhóm nằm trong [bàn giao](docs/STUDENT2_HANDOFF.md).

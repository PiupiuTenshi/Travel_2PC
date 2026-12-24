# Báo cáo kiểm thử Student 2 · 18/12/2026

**45/45 mục pytest đạt**, exit 0, không skip, 1 cảnh báo. Hai lần chạy toàn bộ sau thay đổi cuối của suite mất 37,87 và 41,00 giây. Có thể xem output gốc đã rút gọn đường dẫn cục bộ bằng `git show origin/student2:docs/pytest-output.txt`. Các script cũ có nhiều assertion trong một hàm, tính mỗi hàm là một mục. Không cộng số case in ra trong script vào tổng.

## Môi trường và lệnh đã chạy

Windows 11, CPython 3.12.14, SQLite 3.53.1, pytest 9.2.0, FastAPI 0.162.2, Starlette 1.10.0, Pydantic 2.14.3, Uvicorn 0.54.0, httpx 0.28.1. `requirements.txt` ghi các phiên bản đã dùng. Chưa thử tải lại các gói trong một venv sạch.

`.venv/Scripts/python.exe` không tìm thấy interpreter nền Python312 trong `pyvenv.cfg`. Đã dùng Python 3.12 có sẵn với package của repo. Chỉ dùng cách sau trên máy có runtime tương ứng, trong PowerShell riêng ở root. Với venv hoạt động, dùng lệnh trong [README](../README.md).

```powershell
$py = "$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe"
$env:PYTHONPATH = (Resolve-Path .venv/Lib/site-packages).Path
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
& $py -m pytest -q tests/test_recovery_discovery.py
& $py -m pytest -vs tests/test_local_safety.py tests/test_crash_during_commit.py
& $py -m pytest -v --tb=short
```

Starlette cảnh báo TestClient dùng httpx sắp bị loại bỏ. Không thay dependency để ẩn warning. Không chạy Python với tối ưu hóa bỏ assert.

## Kết quả theo checklist

| Mục | Số đạt | Kỳ vọng và quan sát |
|---|---:|---|
| A · `test_recovery_discovery.py` | 8 | Sau reopen có đủ 4 trạng thái, filter từng trạng thái trả đúng 1 ID, INVALID trả 422. COMMIT qua HTTP làm PREPARED rỗng. FL001 từ pending/confirmed/available 3/2/5 thành 0/5/5 |
| A · 16 script cũ | 16 | State machine, model, API, durable vote, capacity, hai thread đặt 7/10, prepare legacy, commit, abort, reopen, availability, isolation, crash. Chỉ 1 thread đặt thành công. Hai DB cập nhật độc lập |
| B · `test_local_safety.py` | 10 | 6 process đồng bộ bằng Barrier đặt 3/10, đúng 3 thành công, 3 từ chối. BEGIN/RESERVE trùng chỉ tạo một lần, xung đột số lượng bị chặn. Race và lỗi ghi có kết quả hợp lệ |
| C · `test_contract.py` | 3 | Trước khi thêm adapter cả 3 fail do thiếu route C# và 404. Sau sửa, hai OpenAPI có 13 đường dẫn nghiệp vụ mỗi bên, payload sai bị chặn, YES/NO và ACK lặp đúng ID |
| D · `test_two_participants.py` | 7 | 2 Uvicorn với DB riêng. Quyết định do harness cung cấp. Kết quả sau restart và retry bên dưới |
| E · `test_entrypoints.py` | 1 | Sao chép riêng mã nguồn vào thư mục trống, init và seed ở đó. Import hai app thật, xác nhận DB tách biệt, health, Swagger, danh mục và danh sách giao dịch rỗng |

Trước regression đã thay đường dẫn của `test_capacity`, `test_prepare`, `test_recovery` và `test_distributed_isolation` bằng DB tạm. `test_concurrency` nay báo lỗi bằng assertion. `pytest.ini` thu thập cả entrypoint cũ. Baseline sau cô lập đạt 24/24 gồm 8 discovery và 16 script.

### Crash và tính nhất quán

- Process thoát mã 99 sau YES. Reopen vẫn PREPARED và PENDING. Cả COMMIT và ABORT sau restart cùng retry đều đạt. Test HTTP kill tiến trình Uvicorn do test tạo, khởi động lại từ cùng DB.
- Trace callback thoát mã 98 sau hai UPDATE nhưng trước SQLite COMMIT cho cả hai nhánh. Reopen vẫn PREPARED với 3 PENDING. Retry xác nhận hoặc hoàn chỗ đúng một lần.
- SQLite tạm dùng `journal_mode=delete`, `synchronous=2`, `foreign_keys=1`, `busy_timeout=10000` ms. Kiểm tra đóng connection, `integrity_check`, `foreign_key_check`, trạng thái reservation theo transaction và giới hạn capacity. Trigger từ chối ghi phiếu ở cả hai nhánh trả HTTP 500 và giữ ACTIVE.
- Race giữa PREPARE, COMMIT, ABORT trên một RM kiểm tra rằng chỉ một trạng thái cuối tồn tại. Các quyết định xung đột là đầu vào thử độ bền cục bộ, không phải hành vi của Coordinator hợp lệ.

### Hai participant qua HTTP

| Tình huống | Đầu vào | Kết quả đã kiểm tra |
|---|---|---|
| happy | YES/YES | Cả hai COMMITTED, mỗi bên một dòng CONFIRMED số lượng 2 |
| no | Hotel thiếu chỗ, YES/NO | Cả hai ABORTED, Airline trả chỗ, Hotel không tạo dòng |
| offline_commit | Hotel tắt sau YES | Airline COMMITTED, Hotel còn PREPARED và giữ 2 phòng khi mở lại. Phát lại COMMIT thành công |
| offline_abort | Airline NO, Hotel YES rồi tắt | Hotel chờ quyết định sau restart, nhận ABORT và trả chỗ |
| lost_commit_ack, lost_abort_ack | Hotel thoát mã 96 sau local commit, trước khi gửi ACK | Bản ghi đã ở trạng thái cuối. Quyết định lặp không tạo dòng mới hoặc đảo trạng thái |
| lost_yes | Hotel lưu YES rồi mất phản hồi | Harness thiếu YES nên chọn ABORT. Hotel vẫn chờ khi mở lại, nhận ABORT mới trả chỗ |

Mỗi ca kiểm tra lại cả hai DB sau quyết định lặp và PREPARE muộn. Demo PowerShell trong README cũng đã chạy trên hai URL tạm, cả hai PREPARED rồi ABORTED, tiến trình demo thoát 0.

## Kiểm tra ngoài pytest

Với .NET SDK 10.0.203 và hai bản source ở các commit ghi trong [bàn giao](STUDENT2_HANDOFF.md), truyền hai thư mục gốc chứa lần lượt `Travel.Coordinator` và `student3_client_chaos`.

```powershell
& $py tests/check_peer_contracts.py C:\work\Sang C:\work\student3
```

Hai đường dẫn trên là ví dụ. Khi chạy đã dùng bản trích xuất Git trong thư mục tạm. Test build một chương trình kiểm tra với `ParticipantHttpClient.cs` nguyên gốc. Kết quả build 0 warning, 0 error. Với từng RM, `Sv2ResourceManagerAdapter` qua `ChaosProxy` bị timeout khi mất phản hồi RESERVE. Retry giữ đúng một dòng PENDING. Lớp C# đọc đúng YES/NO và xác nhận COMMIT/ABORT lặp. Cả hai kiểm tra đạt riêng, ngoài 45 mục pytest.

Build dự án Coordinator đầy đủ bằng `dotnet build Travel.Coordinator/Travel.Coordinator.csproj -p:NuGetAudit=false` **thất bại**, 4 lỗi CS0234/CS0246. Chưa chạy E2E với BookingClient và Coordinator, chưa chứng minh phục hồi quyết định toàn cục, mất điện hay hỏng đĩa.

## Bảo toàn dữ liệu

`Get-FileHash data/*` trước và sau kiểm thử cho cùng SHA-256. Không chạy init/seed hoặc gửi giao dịch thử vào dịch vụ dùng DB thật.

| Tệp | SHA-256 |
|---|---|
| airline.db | `85930969EB8C4F73AC9885334D44581101C168EAA997B7CC0C3C2A9EAE46772B` |
| hotel.db | `05FEADF094471B971E375885EE8599F557FD526977ACF5748BB1E6B0C974526D` |

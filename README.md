# Travel2PC · Track B

Ứng dụng đặt vé máy bay và phòng khách sạn theo giao thức Two-Phase Commit. **Student 1** điều phối trên .NET 10, **Student 2** cung cấp hai Resource Manager FastAPI với SQLite riêng, và **Student 3** gửi yêu cầu đặt chỗ, quản lý idempotency và cung cấp công cụ thử sự cố.

Travel booking demo for the Two-Phase Commit protocol. The merged branch includes the .NET 10 Coordinator, two FastAPI resource managers, and the Python booking client.

| Module | Thư mục / Directory | Vai trò / Role |
|---|---|---|
| Student 1 | [Travel.Coordinator](Travel.Coordinator/) | BEGIN, END, ABORT, ghi quyết định trước khi gửi, phát lại quyết định qua recovery |
| Student 2 | [student2_resource_managers](student2_resource_managers/) | Giữ chỗ, khóa và phục hồi SQLite của Airline và Hotel |
| Student 3 | [student3_client_chaos](student3_client_chaos/) | Client đặt chỗ, journal chống trùng và harness kiểm thử |
| Coordinator test fixtures | [Travel.Participant.Mock](Travel.Participant.Mock/) | Mock dùng riêng cho các script kiểm thử Coordinator và Docker Compose hiện có |

## 1. Cài môi trường / Setup

Chạy từ thư mục gốc của repo trên PowerShell. Dùng .NET SDK 10 và Python 3.12. Hai module Python pin phiên bản khác nhau nên cần hai venv. Để kiểm tra Python, chạy `python --version` và dùng trình thông dịch Python 3.12 khi tạo venv.

~~~powershell
./scripts/Setup-Integrated.ps1
~~~

Script tạo hai venv, kiểm tra dependency, restore và publish Coordinator qua thư mục tạm để tránh MSB3094 khi đường dẫn repo chứa dấu nháy đơn. Dùng `-Python 'C:\Python312\python.exe'` nếu Python 3.12 không phải mặc định. Khi đã cài đủ dependency và restore, có thể dùng `-SkipInstall` để publish lại. Dừng demo trước khi publish.

## 2. Chạy tích hợp / Run the integrated system

### Kịch bản tự động

Từ root, chạy từng lệnh riêng khi các dịch vụ demo đã dừng. Mỗi ca tự tạo dữ liệu, khởi động và dừng tiến trình riêng.

~~~powershell
./scripts/Test-Integrated.ps1                       # 11 ca với Coordinator .NET và hai RM FastAPI
./scripts/Test-Integrated.ps1 -Cases S4,S5,S6,S7,S10
./scripts/Test-Integrated.ps1 -Mock                 # 11 ca đối chiếu với mock Python
~~~

Mở `student3_client_chaos/runtime/reports/<lượt>/report.md` và `results.json`. Thư mục `runtime/runs/<lượt>/<ca>/` lưu `trace.txt`, `rm-state.json`, logs, journal và SQLite. S3b là đối chứng, phải phát hiện đặt trùng khi tắt idempotency. Xem [kết quả và tiêu chí kiểm thử](INTEGRATION_TESTS.md).

### Demo trực tiếp trên DB riêng

Chạy **một** lệnh dưới đây trong terminal 1. Mỗi lần khởi động tạo thư mục mới dưới `student3_client_chaos/runtime/live/`. Không cần init hoặc seed thủ công. Chờ terminal in đường dẫn journal.

~~~powershell
./scripts/Start-Integrated.ps1     # trực tiếp, dịch vụ ở 5000, 8001, 8002
# Hoặc chạy qua proxy để quan sát và gây lỗi
./scripts/Start-Chaos-Demo.ps1     # thêm proxy 18100, 18101, 18102 và control API 18199
~~~

Trong terminal 2 từ root, giữ cùng key, nội dung và journal để thử gửi lại. Dùng `merged-chaos.json` nếu đã chọn proxy.

~~~powershell
Push-Location ./student3_client_chaos
$py = './.venv/Scripts/python.exe'
$config = './config/merged-local.json'  # hoặc './config/merged-chaos.json'
$run = Get-ChildItem ./runtime/live -Directory | Where-Object { Test-Path (Join-Path $_.FullName 'running') } | Sort-Object Name -Descending | Select-Object -First 1
$journal = Join-Path $run.FullName 'client_journal.db'
$key = [guid]::NewGuid().ToString()
& $py -m travel_client --config $config --journal $journal book --key $key --flight FL001 --room ROOM_STANDARD
& $py -m travel_client --config $config --journal $journal book --key $key --flight FL001 --room ROOM_STANDARD
& $py -m travel_client --config $config --journal $journal book --key 'full' --flight FL001 --room ROOM_STANDARD --rooms 100
Pop-Location
~~~

Khi còn chỗ, lần đầu trả COMMITTED. Lần hai dùng lại ID cũ và hiện `transactions made: 0`. Lần yêu cầu 100 phòng trả ABORTED. Mở <http://127.0.0.1:5000/> để xem Coordinator hoặc dùng `GET /transactions/{id}` trên cổng từng RM. Trong chế độ proxy, xem `http://127.0.0.1:18199/trace`. Dừng từ root ở terminal 2 bằng `./scripts/Stop-Integrated.ps1` hoặc Ctrl+C trong terminal 1. Script dừng gửi tín hiệu qua file trong thư mục demo và giữ nguyên dữ liệu để đối chiếu.

### Chạy thủ công với dữ liệu lưu qua nhiều buổi

Chỉ dùng các bước dưới đây nếu cần tự quản lý dữ liệu lâu dài. Không dùng cổng của demo hoặc chạy bộ chaos cùng lúc.

Trên bản cài mới, kiểm tra hai file `student2_resource_managers/data/airline.db` và `student2_resource_managers/data/hotel.db`. Nếu cả hai chưa tồn tại, khởi tạo schema và thêm dữ liệu mẫu một lần. Khi chạy lại, dùng hai database đã có để giữ dữ liệu đặt chỗ.

On a fresh setup with neither database present, run initialization and seeding once. On subsequent runs, keep the existing databases.

~~~powershell
Push-Location ./student2_resource_managers
& ./.venv/Scripts/python.exe init_db.py
& ./.venv/Scripts/python.exe seed_data.py
Pop-Location
~~~

Mở ba terminal PowerShell ở thư mục gốc. Mỗi terminal chạy một dịch vụ và giữ cửa sổ mở. Stop any older demo process occupying these ports before starting.

**Terminal 1 · Airline**

~~~powershell
Set-Location ./student2_resource_managers
& ./.venv/Scripts/python.exe -m uvicorn airline.main:app --host 127.0.0.1 --port 8001
~~~

**Terminal 2 · Hotel**

~~~powershell
Set-Location ./student2_resource_managers
& ./.venv/Scripts/python.exe -m uvicorn hotel.main:app --host 127.0.0.1 --port 8002
~~~

**Terminal 3 · Coordinator**

~~~powershell
$env:ASPNETCORE_ENVIRONMENT = 'Development'
$env:Participants__Airline = 'http://127.0.0.1:8001/'
$env:Participants__Hotel = 'http://127.0.0.1:8002/'
Set-Location ./.travel2pc-local/coordinator
dotnet ./Travel.Coordinator.dll --urls http://127.0.0.1:5000
~~~

Coordinator ghi SQLite ở `.travel2pc-local/coordinator/data/coordinator.db`. Cách publish ở trên dành một thư mục dữ liệu riêng cho bản chạy với Resource Manager thật. Trang chẩn đoán là <http://127.0.0.1:5000/> và API health lần lượt ở `/health` của các cổng `5000`, `8001`, `8002`.

### Tạo booking và quan sát kết quả / Book a trip and check the result

Mở terminal thứ tư ở thư mục gốc. Giữ nguyên `--key`, thông tin chuyến đi và file journal khi chạy lại để kiểm tra idempotency.

~~~powershell
Set-Location ./student3_client_chaos
$py = './.venv/Scripts/python.exe'
$config = './config/merged-local.json'
$journal = '../.travel2pc-local/client-journal.db'
$key = [guid]::NewGuid().ToString()

& $py -m travel_client --config $config --journal $journal book --key $key --flight FL001 --room ROOM_STANDARD
& $py -m travel_client --config $config --journal $journal book --key $key --flight FL001 --room ROOM_STANDARD
~~~

Lần đầu dự kiến trả `COMMITTED` khi còn đủ chỗ. Lần hai phải trả cùng Transaction ID và `transactions made: 0`. Để kiểm tra từ chối, dùng key mới và yêu cầu `--rooms 100`. Client dự kiến trả `ABORTED` và giữ chỗ chuyến bay được giải phóng.

~~~powershell
$abortKey = [guid]::NewGuid().ToString()
& $py -m travel_client --config $config --journal $journal book --key $abortKey --flight FL001 --room ROOM_STANDARD --rooms 100
~~~

Sao chép ID từ output để xem trạng thái, ACK và log:

~~~powershell
$id = Read-Host 'Transaction ID'
Invoke-RestMethod "http://127.0.0.1:5000/api/transactions/$id"
Invoke-RestMethod "http://127.0.0.1:5000/api/transactions/$id/logs"
Invoke-RestMethod "http://127.0.0.1:8001/transactions/$id"
Invoke-RestMethod "http://127.0.0.1:8002/transactions/$id"
~~~

The client calls Coordinator BEGIN, stages both reservations through the Resource Managers, then calls END. Repeat the same request with the same key and journal to confirm that the client reuses the original transaction.

## 3. Kiểm thử từng module / Module tests

| Kiểm thử | Lệnh |
|---|---|
| Coordinator với mock và crash/restart cô lập | Từ thư mục gốc chạy `./scripts/Test-Coordinator.ps1` |
| Menu từng ca Coordinator | Từ thư mục gốc chạy `./scripts/Test-Interactive.ps1`. Ca dùng dịch vụ đang chạy cần bản mock ở các cổng `5000`, `5101`, `5102` |
| Student 2 | Trong `student2_resource_managers`, chạy `& ./.venv/Scripts/python.exe -m pytest -q` |
| Student 3 | Trong `student3_client_chaos`, chạy `& ./.venv/Scripts/python.exe -m pytest -q` |

Docker Compose ở thư mục gốc vẫn phục vụ demo **Coordinator + mock**. Dùng các lệnh ở mục 2 để khởi động hai Resource Manager thật và client. Nếu PowerShell báo script từ ZIP chưa được ký, PowerShell có thể gỡ dấu tải về cho các script đã xem qua bằng `Get-ChildItem ./scripts -Filter '*.ps1' -File | Unblock-File`.

## 4. Rủi ro tích hợp / Integration risks

| Rủi ro | Cách xử lý khi chạy thử |
|---|---|
| **Lịch sử Student 2 độc lập.** Nhánh gốc theo dõi cả venv, cache và database mẫu. | Các tệp runtime được bỏ khỏi cây file `develop`. Chúng vẫn tồn tại trong lịch sử cũ của `student2`. Tạo hai venv và database mới cho lần chạy đầu. |
| **Cấu hình sai cổng hoặc chạy trùng demo mock.** | Bộ tích hợp dùng `5000 / 8001 / 8002`. Coordinator phải trỏ đến đúng hai Resource Manager thật thay cho mock `5101 / 5102`. |
| **Bỏ qua bước giữ chỗ.** | Resource Manager thật cần booking đã được giữ trước PREPARE. Dùng `travel_client book` cho luồng tích hợp. Nút BEGIN → END của trang chẩn đoán tự nó chưa giữ ghế/phòng. |
| **Cách ly DB.** | Harness từ chối `reset_db=true`. Mỗi ca có `Coordinator__DataDirectory` riêng và mỗi RM có `TRAVEL_RM_DB` riêng. Khi phục hồi trong cùng ca, tiến trình mở lại đúng file của mình. |
| **Idempotency gắn với journal của client.** | Giữ cùng file journal và key khi thử gửi lại. Coordinator hiện tạo ID mới mỗi lần nhận BEGIN và chưa nhận key server-side. |
| **Restart chỉ hiệu quả khi còn đúng dữ liệu và đúng địa chỉ.** | Giữ DB của Coordinator và cả hai RM. Thiếu ACK sau quyết định sẽ được gửi lại khi bên tham gia có thể phản hồi. S5–S7 kiểm tra mất ACK, khởi động lại Hotel và khởi động lại Coordinator sau quyết định COMMIT. |

Tài liệu theo module: [Student 2](student2_resource_managers/README.md) · [Student 3](student3_client_chaos/README.md).

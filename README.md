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

From the repository root, use .NET SDK 10 and Python 3.12. Install each Python module into its own virtual environment.

~~~powershell
dotnet restore ./Travel2PC_Recovery_Demo.sln
dotnet publish ./Travel.Coordinator/Travel.Coordinator.csproj -c Release -o ./.travel2pc-local/coordinator

python -m venv ./student2_resource_managers/.venv
& ./student2_resource_managers/.venv/Scripts/python.exe -m pip install -r ./student2_resource_managers/requirements.txt
python -m venv ./student3_client_chaos/.venv
& ./student3_client_chaos/.venv/Scripts/python.exe -m pip install -r ./student3_client_chaos/requirements.txt
~~~

## 2. Chạy tích hợp / Run the integrated system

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
| **Dữ liệu bị reset khi chạy harness chaos.** | `config/merged-local.json` kết nối trực tiếp tới dịch vụ. Mẫu `config/real.example.json` có `reset_db: true` và dành cho một bản checkout/DB dùng riêng cho test. |
| **Idempotency gắn với journal của client.** | Giữ cùng file journal và key khi thử gửi lại. Coordinator hiện tạo ID mới mỗi lần nhận BEGIN và chưa nhận key server-side. |
| **Restart chỉ hiệu quả khi còn đúng dữ liệu và đúng địa chỉ.** | Giữ DB của Coordinator và cả hai RM. Thiếu ACK sau quyết định sẽ được gửi lại khi bên tham gia có thể phản hồi. Luồng tích hợp COMMIT, ABORT và gửi lại cùng key đã được chạy với DB tạm. Chưa xác minh toàn bộ kịch bản chaos trên ba module thật. |

Tài liệu theo module: [Student 2](student2_resource_managers/README.md) · [Student 3](student3_client_chaos/README.md).


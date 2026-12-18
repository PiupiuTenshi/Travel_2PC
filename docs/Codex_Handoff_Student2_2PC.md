# HANDOFF CHO CODEX — STUDENT 2 | DISTRIBUTED TRAVEL RESERVATION SYSTEM (2PC)

> **Kết quả sau tiếp nhận** · Xem [bàn giao Student 2](STUDENT2_HANDOFF.md), [báo cáo kiểm thử](TEST_REPORT.md) và [API contract](API_CONTRACT.md). Nội dung dưới đây giữ nguyên mốc yêu cầu trước khi chạy Bước 33.8.

**Ngày cập nhật:** 18/12/2026  
**Môn học:** Distributed Systems (Các hệ thống phân tán)  
**Đề tài:** Track B — Distributed Travel Reservation System with Two-Phase Commit (2PC)  
**Mục đích:** Cho Codex tiếp nhận repository hiện tại, tự thực hiện các phần còn lại của Student 2, kiểm thử và bàn giao đầy đủ. Không làm lại từ đầu.

> Đọc toàn bộ tài liệu trước khi sửa code. Đây là ngữ cảnh được cập nhật sau các lần kiểm thử thực tế của người dùng. Tài liệu không thay thế việc đọc source code, Git status và yêu cầu đề tài gốc. Mã nguồn thực tế trong repository là nguồn xác nhận cuối cùng về implementation.

## 1. Nhiệm vụ trực tiếp dành cho Codex

Bạn là coding agent hỗ trợ tôi hoàn thành phần **Student 2 — Resource Managers** của dự án môn Distributed Systems. Hãy tiếp tục từ trạng thái hiện tại và thực sự đọc, chỉnh sửa, chạy kiểm thử trên repository mà tôi cung cấp; không chỉ đưa hướng dẫn chung hoặc code mẫu.

- Giai đoạn đầu: audit repository, xác định những gì thực sự đã có, chạy baseline test an toàn, lập checklist các hạng mục còn thiếu so với tài liệu này.
- Giai đoạn tiếp theo: triển khai những phần còn thiếu trong phạm vi Student 2, sửa lỗi nhỏ có căn cứ, bổ sung kiểm thử và tài liệu cần thiết.
- Chủ động thực hiện các tác vụ hợp lý, chia thành các thay đổi nhỏ có thể kiểm chứng. Không cần chờ tôi xác nhận từng bước kỹ thuật thông thường như trong cuộc hội thoại hướng dẫn cũ.
- Chỉ hỏi tôi khi thiếu yêu cầu ảnh hưởng đến thiết kế/giao tiếp giữa các thành viên, không truy cập được repository/đề bài, có thay đổi nguy hiểm hoặc có xung đột cần quyết định.
- Nếu có AGENTS.md hay instruction của repository, đọc và tuân thủ. Báo cáo bằng tiếng Việt, giữ các thuật ngữ chuyên môn và identifier bằng tiếng Anh.
- Hoàn tất bằng báo cáo thực tế: files đã thay đổi, test đã chạy và kết quả, cách chạy/demo, những điểm còn phụ thuộc Student 1/3. Không đánh dấu hoàn thành mục chưa có bằng chứng.

## 2. Đề bài và giới hạn trách nhiệm

Mục tiêu toàn hệ thống: khách hàng đặt một chuyến đi gồm vé máy bay và phòng khách sạn ở hai cơ sở dữ liệu độc lập. Transaction Processing (TP) Monitor điều phối Two-Phase Commit. Kết quả nguyên tử toàn cục phải là cả hai COMMIT hoặc cả hai ABORT; sau khi có quyết định COMMIT bền vững, một participant tạm thời offline có thể chưa thực hiện COMMIT nhưng phải hoàn tất khi phục hồi và nhận lại quyết định.

| Thành viên | Trách nhiệm |
|---|---|
| Student 1 | TP Monitor / 2PC Coordinator; BEGIN_TRANSACTION, END_TRANSACTION, ABORT_TRANSACTION; VOTE_REQUEST, GLOBAL_COMMIT/GLOBAL_ABORT; write-ahead recovery log; quyết định và phục hồi toàn cục. Coordinator đang được xây dựng bằng C#. |
| **Student 2 (tôi)** | **Hai Resource Manager Airline và Hotel độc lập**, transaction state machine, local concurrency control/locking, tentative writes, rollback, durable prepare votes, commit/abort, idempotency của participant, phục hồi participant sau crash và API tích hợp Coordinator. |
| Student 3 | Transactional RPC Client, concurrent client requests, idempotency token cấp client chống xử lý/charge trùng khi retry, Chaos Injector mô phỏng timeout/crash. |

**Phạm vi Codex được giao:** hoàn thành Student 2. Không tự ý viết lại Coordinator C# hay Client/Chaos Injector của nhóm. Có thể xây test harness hoặc mock coordinator/client chỉ để kiểm thử Resource Manager; phải ghi rõ đó là harness, không phải deliverable của Student 1/3. Có thể đọc code các thành viên khác nếu tôi cấp quyền để thống nhất API, nhưng không chỉnh sửa phần của họ nếu chưa được yêu cầu. Không tự nhận dự án đã đảm bảo atomicity toàn cục nếu chưa kiểm thử với Coordinator thật.

Đề bài nguyên văn từng được cung cấp trong file `Tên-đề-tài,-yêu-cầu-đề-tài.txt` (tài liệu này chỉ giữ bản tóm tắt đã biết). Nếu file gốc có ở repo/workspace, hãy đọc và đối chiếu. Nếu có khác biệt quan trọng hoặc yêu cầu mới, hỏi tôi trước khi thay đổi thiết kế. Giáo trình tham khảo của môn là *Distributed Systems: Principles and Paradigms*, 2nd edition.

## 3. Môi trường và repo

- Windows 10/11; VS Code; PowerShell; Python 3.12; virtual environment `.venv`.
- Root trên máy tôi:
  `C:\Mingxin's documents\School\Distributed Systems\Projects\student2-resource-managers`
- Package đã cài: FastAPI, Uvicorn, pytest, httpx. Kiểm tra versions/dependencies thực tế; không nâng cấp hàng loạt hoặc đổi framework để xử lý warning không ảnh hưởng chức năng.
- Airline: `http://127.0.0.1:8001`; Hotel: `http://127.0.0.1:8002`; Swagger `/docs`. Giao tiếp REST/JSON. Chỉ localhost/dev; chưa có authentication.
- Nếu Codex chạy ở môi trường khác, dùng đúng checkout được cung cấp, đường dẫn tương đối và kỹ thuật tương thích Windows; không giả định có quyền truy cập ổ C:.

Cấu trúc đã biết (có thể có file mới hơn, hãy kiểm tra):

```text
student2-resource-managers/
├── airline/main.py
├── hotel/main.py
├── common/
│   ├── schema.sql
│   ├── transaction_manager.py
│   ├── models.py
│   └── api_router.py
├── data/
│   ├── airline.db
│   └── hotel.db
├── tests/
│   ├── test_capacity.py
│   ├── test_concurrency.py
│   ├── test_prepare.py
│   ├── test_recovery.py
│   ├── test_commit.py
│   ├── test_abort.py
│   ├── test_state_machine.py
│   ├── test_models.py
│   ├── test_api_router.py
│   ├── test_durable_vote.py
│   ├── test_resource_availability.py
│   ├── test_process_crash_recovery.py
│   ├── test_process_crash_abort.py
│   ├── test_crash_during_commit.py
│   ├── test_http_crash_recovery.py
│   └── test_recovery_discovery.py  # vừa được hướng dẫn tạo, CHƯA xác nhận file/test
├── init_db.py
├── seed_data.py
└── check_reservation.py
```

**Bảo vệ dữ liệu và công việc đang có:** trước khi sửa, xem `git status`, diff và instruction của repo (nếu có Git). Không reset, checkout đè, clean, xóa file untracked, ghi đè công việc của tôi, tự commit/push, hoặc làm mất lịch sử. Không tự động reset/seed lại hai DB thật. Không chạy test cũ ghi vào DB thật trước khi kiểm tra code. Tạo database tạm bằng `tempfile.TemporaryDirectory`, dùng schema và seed riêng cho test. Nếu cần backup/di chuyển DB đang chạy hoặc sửa schema, giải thích và xin ý kiến khi việc đó ảnh hưởng dữ liệu thật. Không dùng lại ID giao dịch thật cho test ghi. Không tạo transaction trên hệ thống thật để demo nếu chưa được yêu cầu.

## 4. Kiến trúc và dữ liệu đã triển khai

Hai participant dùng chung implementation Python nhưng **mỗi server có SQLite database riêng**.

Schema hiện có:
- `resources(resource_id PK, resource_name, total_capacity INTEGER CHECK >= 0)`.
- `transactions(transaction_id PK, status CHECK IN (ACTIVE, PREPARED, COMMITTED, ABORTED), created_at, updated_at)`.
- `reservations(reservation_id PK, transaction_id FK, resource_id FK, quantity INTEGER CHECK > 0, status CHECK IN (PENDING, CONFIRMED, CANCELLED), created_at, UNIQUE(transaction_id, resource_id))`.
- Index theo `reservations(resource_id,status)` và `reservations(transaction_id)`. Foreign keys bật tại mỗi SQLite connection. Kiểm tra schema thực tế trước khi thay đổi.

| Airline resource_id | Tên | capacity |
|---|---|---:|
| FL001 | Flight Hanoi - HCMC | 10 |
| FL002 | Flight HCMC - Da Nang | 8 |
| FL003 | Flight Da Nang - Hanoi | 12 |

| Hotel resource_id | Tên | capacity |
|---|---|---:|
| ROOM_STANDARD | Standard Room | 5 |
| ROOM_DELUXE | Deluxe Room | 3 |
| ROOM_SUITE | Suite Room | 2 |

DB thật vẫn có giao dịch từ test trước. Tại lần kiểm tra gần nhất Airline có TX001 PREPARED (giữ 3 ghế FL001), FL001 có 2 ghế CONFIRMED và 5 ghế AVAILABLE; FL002 còn 8, FL003 còn 12. Hotel có 2 phòng STANDARD CONFIRMED và còn 3, DELUXE còn 3, SUITE còn 2. Đây là snapshot cũ, không phải dữ liệu bắt buộc sau này. **Không xóa hoặc tự ABORT TX001**. Hãy giữ nguyên các ID và dữ liệu đang tồn tại. Không giả định snapshots vẫn còn chính xác.

## 5. Transaction semantics hiện có — phải bảo toàn

`common/transaction_manager.py`: `TransactionManager(db_path)`.

- `get_connection()` là context manager; dùng `closing(sqlite3.connect(self.db_path, timeout=10.0))`, `row_factory = sqlite3.Row`, `PRAGMA foreign_keys = ON`, `with conn:` để commit/rollback và luôn đóng connection.
- `begin_transaction(transaction_id)`: tạo ACTIVE nếu mới; lặp cùng ID trả trạng thái hiện tại (không hồi sinh ABORTED/COMMITTED).
- `reserve_resource(transaction_id, resource_id, quantity)`: chỉ ACTIVE; validate số nguyên dương; capacity = tổng PENDING + CONFIRMED; dùng `BEGIN IMMEDIATE` để serialize kiểm tra capacity + ghi tentative reservation; reservation_id dạng transaction_id:resource_id. Lặp cùng yêu cầu idempotent; kiểm tra chính xác contract khi cùng ID nhưng resource/quantity khác. Lỗi conflict/validation không làm thay đổi dữ liệu. PENDING giữ chỗ kể cả khi PREPARED.
- `prepare_transaction()` là phương thức legacy (các test cũ vẫn dùng): ACTIVE có PENDING → PREPARED, lặp idempotent; không PENDING hoặc trạng thái không hợp lệ gây ValueError. Không để hai implementation tạo đường đi mâu thuẫn với protocol thực. Nếu muốn hợp nhất/factor lại, chỉ làm khi bảo toàn hoặc chủ đích cập nhật và test contract, không xóa legacy tùy tiện.
- `vote_prepare(transaction_id)` là phương thức chính của HTTP 2PC, đã được triển khai ở bước 31:
  - unknown transaction: ghi ABORTED tombstone, commit, trả NO;
  - ACTIVE không có PENDING: ghi ABORTED, commit, trả NO;
  - ACTIVE có PENDING: ghi PREPARED, commit, trả YES;
  - PREPARED: trả YES khi lặp;
  - ABORTED: trả NO khi lặp;
  - COMMITTED: hiện đang trả status COMMITTED, vote YES, already_committed=True (chỉ xác nhận đã commit, không phải PREPARED mới; **cần thống nhất với Student 1**, không tự thay đổi ngữ nghĩa).
  - Database exception không được biến thành Vote NO nếu chưa lưu quyết định NO; timeout/lỗi mạng không tự động tương đương một phiếu NO bền vững.
- `commit_transaction(transaction_id)`: chỉ PREPARED mới áp dụng COMMIT; chuyển PENDING → CONFIRMED và PREPARED → COMMITTED atomically trong cùng SQLite transaction. Lặp với COMMITTED idempotent; ACTIVE/ABORTED không commit được.
- `abort_transaction(transaction_id)`: ACTIVE/PREPARED → ABORTED, PENDING → CANCELLED trong cùng SQLite transaction; lặp ABORTED idempotent; COMMITTED không thể ABORT. ABORT trước BEGIN tạo tombstone ABORTED ngăn BEGIN đến muộn.
- `get_transaction(transaction_id)`, `list_transactions(status=None)` đọc state; `status=None` giữ contract cũ, filter đúng bốn trạng thái; status không hợp lệ gây ValueError.
- `list_resources_with_availability()`: đọc resource và SUM PENDING/CONFIRMED bằng một truy vấn SQL với LEFT JOIN, từng resource có resource_id, resource_name, total_capacity, pending_capacity, confirmed_capacity, available_capacity = total_capacity - pending_capacity - confirmed_capacity. CANCELLED không chiếm tài nguyên. Đây chỉ là snapshot phục vụ đọc; không thay thế kiểm tra capacity atomic tại RESERVE.
- Không tự động ABORT PREPARED vì timeout, restart, mất network, hay Coordinator chưa trả lời. Phải giữ resource hold đến khi biết quyết định authoritative. Với ACTIVE (chưa YES) có thể tiếp tục hoặc abort theo chính sách protocol đã thống nhất, không tự ý áp dụng policy lên database thật.
- Final state là bất biến. Duplicate/delayed messages không được làm giảm final state, cấp thêm tài nguyên ngoài ý muốn, commit/abort hai lần hoặc gây overbooking.

## 6. API hiện tại

`common/models.py`: strict Pydantic validation.
- NonEmptyString: chuỗi strict, trim, tối thiểu 1 ký tự.
- TransactionRequest: transaction_id, cấm field thừa.
- ReserveRequest: transaction_id, resource_id, quantity strict integer > 0, cấm field thừa.

`common/api_router.py`: `create_transaction_router(transaction_manager, service_name)` dùng chung cho Airline/Hotel. Endpoint hiện có:

| Method | Path | Request |
|---|---|---|
| POST | /transactions/begin | transaction_id |
| POST | /transactions/reserve | transaction_id, resource_id, quantity |
| POST | /transactions/prepare | transaction_id; gọi tm.vote_prepare |
| POST | /transactions/commit | transaction_id |
| POST | /transactions/abort | transaction_id |
| GET | /transactions | tùy chọn query status=ACTIVE/PREPARED/COMMITTED/ABORTED |
| GET | /transactions/{transaction_id} | path ID |
| GET | /resources | danh sách total/pending/confirmed/available |
| GET | /health | health check |
| GET | / | service metadata |

API thêm `service` trong response. PREPARE thành công về nghiệp vụ trả HTTP 200 và `vote` YES/NO rõ ràng; NO không phải HTTP error. HTTP 409 cho lỗi operation/state; 422 cho validation lỗi, kể cả query status không hợp lệ; 404 khi GET transaction không tồn tại. Response field và kiểu dữ liệu chính xác phải đối chiếu code/OpenAPI trước khi lập contract. Không dùng mã HTTP 200 một mình để suy ra YES. Không biến lỗi SQLite/transport thành NO một cách vô điều kiện.

Airline từng bị duplicate `GET /resources` và đã xóa endpoint trùng ở bước 32.2. Hiện cả Airline và Hotel gọi chung `list_resources_with_availability()`. Kiểm tra route uniqueness để tránh tái phát.

## 7. Tiến độ xác nhận từ người dùng

### Trước bước 31 (đã hoàn thành)
- Bước 1–18: môi trường, DB/schema/seed, 2 FastAPI server độc lập, BEGIN và RESERVE.
- 19 capacity test PASS; 20 concurrency test PASS: 2 thread cùng đặt 7/10 chỉ một thành công, không overbooking.
- 21 PREPARE cũ và idempotency PASS.
- 22 restart persistence PASS: TX001 vẫn PREPARED và PENDING 3 sau restart; lúc đó chưa test crash process.
- 23 COMMIT PASS; 24 ABORT và tombstone PASS.
- 25 State Machine 10/10; 26 models 12/12; 27 API Router 10/10; 28/29 Airline/Hotel HTTP smoke PASS.
- 30 Distributed Isolation 10/10: Airline BEGIN/RESERVE/PREPARE/ABORT không làm đổi Hotel DB và ngược lại; final consistency PASS. Đây là isolation giữa participants, không phải atomicity toàn cục.

### Bước 31 — Durable NO Vote | HOÀN THÀNH
- 31.2 thêm vote_prepare (đã nhận diện đúng trong class).
- 31.3 API Router gọi tm.vote_prepare.
- test_durable_vote.py: 12/12 PASS, gồm unknown tombstone, late BEGIN, ACTIVE không reservation, repeated NO, late RESERVE, persist NO, COMMIT bị từ chối sau NO, YES, repeated YES, late PREPARE sau COMMITTED, HTTP 200 NO, final consistency.
- Regression: test_state_machine.py 10/10 PASS và test_api_router.py 10/10 PASS sau thay đổi.
- Một lần đầu lỗi AttributeError do Python chưa nhận diện phương thức; kiểm tra lại cho thấy đúng source file, hasattr=True và test chạy lại PASS. Không cần xử lý lại nếu repo đúng.

### Bước 32 — Resource Availability | HOÀN THÀNH
- Xóa duplicate Airline GET /resources.
- list_resources_with_availability() dùng chung; Airline/Hotel GET /resources đều HTTP 200, response chứa các capacity đúng.
- test_resource_availability.py: 10/10 PASS qua INITIAL, RESERVE, PREPARE, COMMIT, ACTIVE/PREPARED ABORT, Vote NO, resource isolation.

### Bước 33 — Process Crash Recovery / Recovery Discovery | GẦN HOÀN THÀNH PHẦN CỤC BỘ
| Test / hạng mục | Kết quả đã xác nhận |
|---|---|
| test_process_crash_recovery.py | 6/6 PASS: subprocess os._exit(99) sau YES; reopen DB; PREPARED/PENDING durable; resource hold; repeated prepare; commit sau restart; duplicate commit |
| test_process_crash_abort.py | 6/6 PASS: process crash sau YES; restart; GLOBAL_ABORT; capacity release; duplicate abort; late prepare NO và commit rejected |
| test_crash_during_commit.py | 5/5 PASS: subclass test chèn sqlite trace callback, process os._exit(98) trước local COMMIT sau 2 UPDATE; atomic rollback, retry commit |
| test_http_crash_recovery.py | 6/6 PASS: FastAPI/Uvicorn test participant dùng router thật, DB tạm, HTTP thực, process.kill(), restart, PREPARED durable, COMMIT/retry |
| Tổng crash tests | 23/23 PASS |
| list_transactions(status=None) | ĐÃ TRIỂN KHAI; đọc DB thật lọc PREPARED thấy TX001 |
| API GET /transactions?status=PREPARED | ĐÃ TRIỂN KHAI; HTTP 200 count 1 TX001; INVALID → 422 |
| test_recovery_discovery.py (Bước 33.8) | CHỈ VỪA ĐƯỢC HƯỚNG DẪN. CHƯA CÓ XÁC NHẬN ĐÃ TẠO FILE HAY CHẠY TEST. |

Thông tin quan trọng: crash tests trên không chứng minh khả năng phục hồi khi mất điện/hỏng đĩa, không phải test Coordinator C# thật, và HTTP crash test khởi động test server trên cổng khả dụng chứ không kill server chính thức 8001/8002. Recovery cục bộ giữ được trạng thái; quyết định toàn cục và truyền lại quyết định vẫn phụ thuộc Coordinator. Không tuyên bố quá mức.

Warning đã quan sát khi dùng TestClient: StarletteDeprecationWarning về httpx. Tests vẫn PASS; không tự cài httpx2 hay nâng toàn bộ dependency chỉ vì warning. Nếu cần xử lý, xác định tương thích phiên bản, test và báo rõ.

## 8. Checklist phần còn lại — thực hiện theo thứ tự

### A. Xác minh repo và kết thúc Bước 33.8
- Đọc repo thực tế, đặc biệt schema, transaction_manager, models, api_router, main files, tests và Git trạng thái. Đối chiếu các bước PASS, không sinh lại các file đã có.
- Kiểm tra `tests/test_recovery_discovery.py`: nếu có, review rồi chạy. Nếu chưa có, tạo test mới với DB tạm, một transaction cho mỗi trạng thái ACTIVE/PREPARED/COMMITTED/ABORTED. Reopen database và tạo FastAPI test app bằng router thật. Kiểm thử 8 trường hợp: GET all = 4, filter từng 4 trạng thái = đúng 1 ID tương ứng, invalid HTTP 422, COMMIT TX_PREPARED qua API rồi GET PREPARED trả danh sách rỗng, final capacity với FL001 tổng 10, PREPARED 3 + COMMITTED 2 sau COMMIT phải confirmed=5, pending=0, available=5. Không tự quyết định commit khi restart; request test mô phỏng Coordinator.
- Sau khi PASS, chạy regression các test đã có, tránh đụng DB thật. Một số file là executable scripts (có `if __name__ == "__main__"`), pytest collection có thể không chạy chúng. Kiểm tra từng file và chạy đúng entrypoint. Các lệnh mẫu PowerShell khi .venv active:
  ```powershell
  python tests/test_recovery_discovery.py
  python tests/test_state_machine.py
  python tests/test_api_router.py
  python tests/test_durable_vote.py
  python tests/test_resource_availability.py
  python tests/test_process_crash_recovery.py
  python tests/test_process_crash_abort.py
  python tests/test_crash_during_commit.py
  python tests/test_http_crash_recovery.py
  ```
  Nếu test nào cần server đang chạy hoặc ghi DB mặc định, chuyển/thiết lập test fixture cô lập phù hợp trước khi chạy. Kiểm tra cả exit status và assertions, không chỉ text "PASS".

### B. Audit và hoàn thiện correctness của Student 2
- Review local locking, transaction boundaries, connection cleanup, race giữa concurrent BEGIN/RESERVE/PREPARE/COMMIT/ABORT, duplicate/delayed requests, conflicts cùng transaction ID, reservation quantity idempotency, no resurrection sau final state.
- Kiểm tra khả năng chống overbooking với nhiều process cùng SQLite DB (không chỉ thread), dùng barrier/synchronization hoặc số lượng thử hợp lý và DB tạm; không dựa vào timing mong manh.
- Bổ sung các regression test còn thiếu có giá trị: prepare/abort/commit race chỉ chấp nhận kết quả tương thích với state machine; crash trong local ABORT trước local COMMIT nếu chưa có; mất phản hồi sau quyết định đã persist (retry phải idempotent); server restart giữ PREPARED và ABORT/retry qua HTTP nếu chưa có. Test fail trước fix khi thực tế có bug; không sửa vô mục đích.
- Kiểm tra SQLite transaction/durability cấu hình thực tế (foreign_keys, timeout, atomic updates, journal/synchronous nếu liên quan). Không đổi WAL mode/PRAGMA/locking hoặc schema tùy tiện. Không dùng in-memory lock làm cơ chế duy nhất chống concurrency giữa process.
- Đảm bảo tính nhất quán: sum PENDING + CONFIRMED <= capacity; không có PENDING ở final transactions; COMMITTED reservations là CONFIRMED, ABORTED reservations CANCELLED; kiểm tra foreign keys và integrity nếu phù hợp.
- Không "fix" 2PC blocking bằng việc auto abort PREPARED. Không thêm background worker tự quyết định toàn cục. Nếu muốn startup recovery log/discovery, chỉ đọc và thông báo những trạng thái tồn đọng, không tự ý finalize. Nếu cần endpoint coordinator decision query/reconciliation, thống nhất contract trước.
- Không đổi ngữ nghĩa API đã PASS chỉ để refactor; giữ compatibility và tài liệu hóa lý do thay đổi thực sự cần thiết.

### C. API contract và Recovery giữa các thành viên
- Tạo tài liệu API contract dựa trên implementation/OpenAPI thực tế: base addresses, API endpoint, request schema, response JSON examples cho từng trạng thái/loại lỗi, retry/idempotency, timeout, PREPARE NO bền vững, COMMITTED late PREPARE, unknown/late messages, recovery discovery GET /transactions?status=PREPARED.
- Cần xác nhận Student 1: cách sinh transaction ID toàn cục (duy nhất và giống nhau giữa participants), thứ tự BEGIN/RESERVE/PREPARE/FINAL decision, expected responses/casing, cách đọc vote/status/flags, participant URLs, timeouts/retry, coordinator durable log, cách retransmit hoặc cung cấp query quyết định khi participant restart. NO nghiệp vụ khác transport error; coordinator không được quyết định COMMIT khi thiếu YES và không được đảo quyết định đã durable.
- Cần xác nhận Student 3: client payload/idempotency token được xử lý cấp Coordinator/Client như thế nào, retry và chaos injection targets, không trộn lẫn token client với participant transaction resolution nếu contract không yêu cầu.
- **Nếu chưa có source hoặc contract thật của Student 1/3:** hoàn thiện contract đề xuất có đánh dấu pending, test bằng harness độc lập và liệt kê cụ thể câu hỏi/điểm chờ. Không tự bịa endpoint C#, Coordinator URL hoặc token schema, không tuyên bố tích hợp thật thành công. Không dùng nhận định này để bỏ qua các tác vụ Student 2 có thể hoàn thành.
- Nếu đã có quyền đọc Coordinator/Client thật, kiểm tra mismatch với API hiện có; chỉ điều chỉnh phạm vi Student 2 phù hợp contract thống nhất hoặc hỏi về mismatch. Có thể chạy tích hợp khi repo và chương trình thật đã sẵn sàng.

### D. Integration tests và demo
- Dùng 2 DB tạm độc lập Airline/Hotel, chạy 2 HTTP participant hoặc fixture có router thật, mock coordinator nhẹ cho kiểm thử participant, không thay thế deliverable của Student 1.
- Happy path: cùng transaction_id, reserve ở mỗi participant, YES/YES, final COMMIT, mỗi DB CONFIRMED chính xác.
- NO path: một participant thiếu capacity/không reservation → NO bền vững, gửi ABORT hai participant, không còn PENDING, giải phóng capacity.
- Failure paths: timeout/lost response, duplicate/delayed messages, participant offline sau PREPARE hoặc sau durable local COMMIT; restart và nhận lại quyết định; theo dõi trạng thái in-doubt; không commit một participant rồi abort participant còn lại, test convergence sau retry trong điều kiện coordinator có quyết định authoritative. Phân biệt local recovery, test harness và test đầy đủ với Coordinator thật.
- Nếu có Coordinator/Client thực sự: ưu tiên end-to-end theo contract và fault injector của Student 3 (chỉ trong môi trường test). Không mặc định các module này đã hoàn thành hoặc có thể chạy ngay.
- Thu thập output test thực, có lệnh tái hiện, số lượng test và kết quả. Test failure phải được phân tích, không che bằng cách bỏ assertion/skip vô lý.

### E. Tài liệu và bàn giao Student 2
- README/run instructions phù hợp Windows PowerShell, Python 3.12, .venv, cài dependencies từ manifest nếu đã có, cách chạy 2 server trên 2 terminal (điều chỉnh đúng module/entrypoint thực tế); ví dụ thường dùng:
  ```powershell
  python -m uvicorn airline.main:app --host 127.0.0.1 --port 8001
  python -m uvicorn hotel.main:app --host 127.0.0.1 --port 8002
  ```
  Chỉ dùng lệnh init/seed cho môi trường mới/DB test, không reset DB thật. Nếu thiếu dependency manifest, bổ sung dựa trên version đã kiểm thử, không tự nâng package.
- Tài liệu state machine, 2PC participant happy/failure/recovery sequence, database schema, capacity calculation, locking, atomicity/durability, limitations (2PC blocking, Coordinator dependency, SQLite local, localhost/dev no authentication).
- Cách gọi API /docs, curl hoặc PowerShell Invoke-RestMethod với IDs mới trong môi trường test và expected responses; bảng mapping trách nhiệm Student 1/2/3 và hướng tích hợp.
- Test report ghi đúng test đã chạy, date/environment, expected/actual, pass/fail; không báo cáo số test từ bản handoff là kết quả mới nếu chưa chạy. Không cần làm lại giao diện frontend hoặc phát triển thêm tính năng ngoài đề bài.
- Cuối cùng tóm tắt các thay đổi với file paths, test commands, kết quả, các thiết kế cần tôi xác nhận (đặc biệt COMMITTED + late PREPARE và Coordinator API), việc còn chờ thành viên khác, hướng dẫn demo và cách bàn giao.

## 9. Definition of Done

Student 2 có thể được coi là sẵn sàng bàn giao riêng khi:
- Airline và Hotel chạy độc lập, dùng DB riêng; API và schema phù hợp, không có route trùng.
- Local concurrency/capacity, tentative writes, durable YES/NO, idempotent COMMIT/ABORT, final-state invariants đều được test.
- Crash/restart khôi phục được trạng thái, dữ liệu chưa commit được rollback, PREPARED giữ tài nguyên và có thể discovery, retry quyết định đúng khi Coordinator gửi lại.
- Bộ test chạy được từ repo, có tài liệu test/contract/readme và không làm biến đổi DB thật.
- Những phần tích hợp chưa xác nhận được ghi rõ là pending; **chỉ tuyên bố end-to-end 2PC đã hoàn thành khi chạy thành công Coordinator/Client thật hoặc nói rõ mức độ harness nếu chỉ mô phỏng**.

## 10. Lệnh bắt đầu dành cho Codex

Hãy bắt đầu ngay bằng audit repository, xác minh Bước 33.8 và baseline test an toàn, sau đó làm hết các công việc Student 2 còn thiếu theo checklist. Đừng bắt tôi làm lại từng thao tác thủ công nếu bạn có quyền trực tiếp chỉnh sửa/chạy code. Nếu có blocker thật, ghi rõ thiếu cái gì, phần nào vẫn có thể thực hiện, và hỏi duy nhất thông tin cần để tiếp tục. Hãy giữ nguyên đề tài, phạm vi Student 2 và dữ liệu hiện tại.


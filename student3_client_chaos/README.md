# Student 3 – Transactional RPC Client & Chaos Injector (Track B: Travel 2PC)

Phần việc của Sinh viên 3 trong đồ án *Distributed Travel Reservation System with Two-Phase Commit*:

1. **Booking client**: gửi yêu cầu đặt "vé máy bay + phòng khách sạn" đồng thời, dùng
   **idempotency key** và journal cục bộ để tiếp tục giao dịch đã biết ID khi retry.
2. **Chaos injector**: chèn lỗi mạng (trễ, mất request, mất reply, lỗi HTTP) và **crash tiến trình thật**
   (Coordinator hoặc Resource Manager) ngay giữa giao dịch 2PC.
3. **Bộ kịch bản + bộ kiểm tra bất biến**: chạy tự động S1–S10, kiểm tra hệ thống có giữ được tính
   nguyên tử hay không, rồi xuất báo cáo Markdown/JSON kèm trace thông điệp 2PC.

Bản tích hợp dùng Python 3.12, .NET 10 và hai môi trường Python riêng. Xem [hướng dẫn ở root](../README.md).

---

## 1. Chạy nhanh

```powershell
cd Travel_2PC/student3_client_chaos
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt

.\.venv\Scripts\python -m pytest                     # kiểm thử Student 3
.\.venv\Scripts\python -m scenarios list             # danh sách kịch bản
.\.venv\Scripts\python -m scenarios run all          # chạy S1..S10 (~80 s), in PASS/FAIL
.\.venv\Scripts\python -m scenarios run S3 S3b -v    # chạy vài kịch bản, in trace thông điệp
```

Báo cáo nằm ở `runtime/reports/<thời-điểm>/report.md` (+ `results.json`); log và database của từng
lần chạy nằm ở `runtime/runs/<thời-điểm>/<kịch-bản>/`.

Mặc định mọi thứ chạy với **mock** của Coordinator (SV1) và RM (SV2) có trong `mock_services/`, viết đúng
theo API và schema của hai bạn, nên phần SV3 phát triển và demo được độc lập. Muốn chạy với hệ thống thật
thì xem [mục 7](#7-chạy-với-hệ-thống-thật-của-sv1--sv2).

### Demo với mock (3 terminal)

```powershell
# Terminal 1: bật Coordinator + 2 RM + chaos proxy + control API, chờ Ctrl+C
.\.venv\Scripts\python -m scenarios up

# Terminal 2: xem trace 2PC theo thời gian thực
.\.venv\Scripts\python -m chaos_injector trace --follow

# Terminal 3: gây lỗi rồi đặt chỗ
.\.venv\Scripts\python -m chaos_injector add drop_response --target coordinator --method POST --path "/api/transactions/*/end" --hold-ms 4000
.\.venv\Scripts\python -m travel_client book --key trip-1 --timeout 3 -v   # mất reply END -> retry -> COMMITTED, 1 transaction
.\.venv\Scripts\python -m travel_client book --key trip-1                  # trả lời ngay từ journal, không gọi mạng
.\.venv\Scripts\python -m chaos_injector add crash_after_reply --target hotel --path /transactions/prepare --restart-after-ms 1500
.\.venv\Scripts\python -m travel_client book --key trip-2 --flight FL002 --room ROOM_DELUXE
.\.venv\Scripts\python -m chaos_injector kill airline          # / start airline / restart coordinator
.\.venv\Scripts\python -m travel_client load -n 30 -c 10       # 30 booking, 10 cái chạy đồng thời
.\.venv\Scripts\python -m travel_client journal                # client đang nhớ những gì
```

---

## 2. Kiến trúc

```
                         ┌──────────────── chaos proxy (một listener cho mỗi dịch vụ) ────────────────┐
 travel_client ──HTTP──▶ │ :18100 → Coordinator :18000   (BEGIN / END / ABORT / STATUS)              │
 (AP – X/Open DTP)       │ :18101 → Airline RM  :18001   (begin / reserve  +  prepare/commit/abort)  │
                         │ :18102 → Hotel RM    :18002                                               │
 Coordinator ──HTTP────▶ │   (Coordinator cũng gọi RM qua :18101/:18102 → thấy cả VOTE_REQUEST,     │
                         │    GLOBAL_COMMIT, ...)                                                    │
                         │  RuleEngine: delay | error | drop_request | drop_response | crash_*      │
                         │  Trace: đặt tên mỗi HTTP call theo thông điệp 2PC                         │
                         └───────────────────────────────────────────────────────────────────────────┘
 ProcessController: khởi động / kill -9 (taskkill /F /T) / restart từng dịch vụ như tiến trình thật
 InvariantChecker: đọc thẳng SQLite của 2 RM + hỏi Coordinator (đi đường riêng, không qua proxy)
```

Vai trò theo X/Open DTP (Lect05, slide 12–13): client là **Application Program**, Coordinator là
**Transaction Manager**, Airline/Hotel là **Resource Manager**. Client gọi TM để BEGIN/END/ABORT và gọi
trực tiếp RM để `begin` + `reserve`; còn PREPARE/COMMIT/ABORT là việc của Coordinator.

| Thư mục | Nội dung |
|---|---|
| `travel_client/` | thư viện client: `booking.py` (luồng đặt chỗ), `journal.py` (WAL phía client), `retry.py` (backoff + jitter), `transport.py` (phân loại lỗi), `adapters.py` (API của SV1/SV2), `load.py` (tải đồng thời), `__main__.py` (CLI) |
| `chaos_injector/` | `proxy.py`, `rules.py`, `trace.py`, `processes.py`, `harness.py` (gom tất cả + control API), `__main__.py` (CLI) |
| `scenarios/` | `catalog.py` (S1–S10), `invariants.py`, `context.py` (vòng đời một kịch bản), `report.py`, `__main__.py` |
| `mock_services/` | Coordinator và RM giả lập, chỉ dùng để phát triển và test |
| `config/` | `mock.json` (mặc định), `merged-local.json` (client trực tiếp), `merged-chaos.json` (tích hợp qua proxy) |
| `tests/` | unit test (pytest) |

---

## 3. Booking client: idempotency như một write-ahead log

`BookingClient.book_trip(request, idempotency_key)` đặt vé + phòng theo kiểu "tất cả hoặc không".
Mỗi bước được **ghi vào journal (SQLite, `synchronous=FULL`) trước khi gửi**, giống quy tắc WAL của
Coordinator (Fig. 8-20):

```
NEW → BEGIN_SENT → ACTIVE(tx_id) → RESERVED → END_SENT → DONE(outcome)
                                  ↘ (RM từ chối / không với tới được) → ABORT_SENT → DONE(ABORTED)
```

* **Cùng key ⇒ cùng transaction.** Gọi lại một key đã `DONE` thì trả kết quả từ journal (không gọi mạng).
  Nếu key chưa xong (client crash, timeout) thì client **tiếp tục đúng `tx_id` cũ**: hỏi trạng thái
  Coordinator (`STATUS_QUERY`), rồi làm tiếp từ bước đã ghi.
* **Đã qua `END_SENT` thì không bao giờ BEGIN lại**: 2PC có thể đã chạy, nên chỉ được hỏi/gửi lại END
  cho đúng transaction đó (Sec. 8.3.2, lost reply).
* Coordinator trả **404** cho một transaction client đã tạo: nếu **chưa gửi END** thì transaction chắc chắn
  chưa commit, client làm lại từ đầu một cách an toàn. Nếu **đã gửi END** thì có thể nó đã commit trước khi
  Coordinator mất bản ghi, nên client **không** BEGIN lại mà báo `UNKNOWN` để đối soát. Đặt chỗ trùng là
  lỗi nặng hơn trả lời "chưa biết".
* Dùng một key cho **yêu cầu khác** (vd. đổi số ghế) thì bị từ chối (`IdempotencyConflictError`): key được
  so bằng fingerprint SHA-256 của nội dung yêu cầu.
* Crash sau `BEGIN_SENT` nhưng trước khi biết `tx_id` sẽ để lại một transaction ACTIVE mồ côi (orphan) ở
  Coordinator. Nó chưa giữ chỗ nào và sẽ hết hạn nhờ ACTIVE TTL của SV1, nên client BEGIN lại là an toàn.

**Phân loại lỗi** (`transport.py`): timeout/mất kết nối/5xx/429 là `TransientError`, được retry với
*capped exponential backoff + full jitter* (`retry.py`, mặc định tối đa 8 lần, tổng 30 s); HTTP 409/4xx là
`RejectedError` (RM từ chối, ví dụ hết chỗ), không retry mà ABORT; 404 là `NotFoundError`. Hết lần retry
thì kết quả là `UNKNOWN`, journal vẫn giữ bước hiện tại để lần gọi sau làm tiếp.

**Chế độ `--naive`** (`idempotent=False`) là nhóm đối chứng: gặp lỗi là BEGIN lại từ đầu. Kịch bản S3b
dùng nó để chứng minh khách bị đặt chỗ 2 lần khi thiếu idempotency.

---

## 4. Chaos injector

Một **rule** gồm: `action`, `target` (`coordinator` | `airline` | `hotel` | `*`), `method`, `path`
(glob, vd. `/api/transactions/*/end`), `skip` (bỏ qua N lần khớp đầu), `times` (số lần kích hoạt,
`inf` = mãi mãi), `probability` (theo seed nên tái lập được), cùng các tham số riêng của từng action.

| action | Mô phỏng | Mô hình lỗi (Lect05 slide 19) |
|---|---|---|
| `delay` | giữ request `delay_ms` rồi mới chuyển; nếu bên gọi đã bỏ cuộc thì trace ghi "arrived LATE" | timing failure |
| `error` | trả ngay HTTP `status` (vd. 503) mà không chuyển đi | response failure |
| `drop_request` | request không tới đích; giữ kết nối `hold_ms` rồi 504 | omission (gửi) |
| `drop_response` | request **đã được xử lý** nhưng reply bị mất | omission (nhận), lost reply |
| `crash_before` | kill tiến trình `crash` trước khi chuyển request | crash-recovery |
| `crash_after_apply` | đích xử lý xong rồi bị kill, reply mất | crash-recovery |
| `crash_after_reply` | reply về tới nơi rồi đích mới bị kill (vd. RM vừa vote YES) | crash-recovery |

Crash là **kill cứng cả cây tiến trình** (`taskkill /F /T` trên Windows, `SIGKILL` trên Linux), nên chỉ những
gì đã ghi xuống đĩa mới còn. `restart_after_ms` cho tiến trình khởi động lại, đọc log/DB và tự phục hồi.

Trace đặt tên mỗi HTTP call theo thông điệp trong giáo trình: `BEGIN_TRANSACTION`, `END_TRANSACTION`,
`VOTE_REQUEST`, `VOTE_COMMIT`/`VOTE_ABORT`, `GLOBAL_COMMIT`, `GLOBAL_ABORT`, ... kèm thời gian xử lý và lỗi
đã chèn, ví dụ (S6):

```
+0.418s  coordinator->hotel     VOTE_REQUEST    tx=acc09cde  303ms -> 200 VOTE_COMMIT  [CHAOS: crash hotel right after replying, restart after 1500 ms]
+0.721s  ** CRASH hotel (process killed)
+0.744s  coordinator->hotel     GLOBAL_COMMIT   tx=acc09cde 2071ms -> 200 COMMITTED (arrived LATE, caller had given up)
+2.879s  ** RESTART hotel (recovered from its durable log)
+3.268s  coordinator->hotel     GLOBAL_COMMIT   tx=acc09cde    3ms -> 200 COMMITTED
```

Rule có thể cài từ code (`harness.add_rule(...)`), qua control API (`GET/POST/DELETE /rules`, `/trace`,
`/services/{name}/{kill|start|restart}` trên cổng 18199) hoặc qua CLI `python -m chaos_injector`.

---

## 5. Kịch bản

Mỗi kịch bản chạy trên **database mới hoàn toàn**: cài rule, đặt chỗ, chờ proxy rảnh và hệ thống ổn định
(không còn giữ chỗ, không còn transaction đang chờ quyết định), rồi kiểm tra bất biến.

| ID | Lỗi được chèn | Kết quả mong đợi | Lý thuyết |
|---|---|---|---|
| S1 | không có | COMMITTED, đúng 1 transaction | Fig. 1-10, Fig. 8-18 |
| S2 | Hotel hết phòng suite (409) | khách 2 ABORTED, ghế máy bay giữ tạm được nhả (CANCELLED) | atomicity, ABORT_TRANSACTION |
| S3 | mất reply của END | client retry END cho **đúng tx cũ** → COMMITTED, chỉ 1 transaction | Sec. 8.3.2 lost reply, idempotency |
| S3b | như S3, client **không** idempotent | 2 transaction cùng COMMITTED, bất biến `no_duplicate_booking` **phải** vỡ | nhóm đối chứng |
| S4 | VOTE_REQUEST tới Hotel trễ 3 s (> timeout 2 s) | GLOBAL_ABORT; PREPARE tới muộn bị RM từ chối | Fig. 8-18 WAIT timeout |
| S5 | mất ACK của GLOBAL_COMMIT | Coordinator gửi lại, RM trả "đã commit" (idempotent) | Sec. 8.5.1 |
| S6 | Hotel bị kill ngay sau khi vote YES | Hotel khởi động lại vẫn PREPARED, nhận GLOBAL_COMMIT | Fig. 8-19/8-21, READY |
| S7 | Coordinator bị kill sau khi đã ghi quyết định COMMIT | khởi động lại, gửi lại quyết định đã ghi log | Fig. 8-20, slide 32 |
| S8 | 20 khách tranh 5 ghế cuối | đúng 5 COMMITTED, 15 ABORTED, không bán vượt | isolation |
| S9 | client chết sau khi giữ chỗ (trước END) | client mới cùng key làm tiếp tx cũ → COMMITTED, 0 tx mới | WAL phía client |
| S10 | 30 booking + 5 loại lỗi ngẫu nhiên (seed 2026) | mọi booking có kết quả cuối, mọi bất biến đúng | tổng hợp |

S10 dùng seed 2026 với chuỗi ngẫu nhiên riêng cho từng rule. Thứ tự request đồng thời và số lần retry có thể thay đổi. Phải có đủ 30 kết quả cuối và cả năm rule đều đã kích hoạt. S6 và S7 còn phải có lịch sử start → kill → start đúng tiến trình. Mỗi giao dịch cần một quyết định trước hai ACK. Hệ thống chưa ổn định hoặc thiếu bằng chứng sẽ bị đánh dấu FAIL.

### Bất biến (`scenarios/invariants.py`)

| Tên | Ý nghĩa |
|---|---|
| `atomicity` | không transaction nào COMMITTED ở một RM mà không COMMITTED ở RM kia |
| `coordinator_agreement` | kết quả ở RM không trái với quyết định của Coordinator |
| `client_agreement` | điều client báo cho khách (COMMITTED/ABORTED) đúng với thực tế ở RM |
| `no_duplicate_booking` | một idempotency key có nhiều nhất 1 transaction được commit |
| `no_overbooking` | PENDING + CONFIRMED ≤ capacity với mọi tài nguyên |
| `reservation_agreement` | COMMIT phải có CONFIRMED ở cả hai RM, ABORT chỉ được có CANCELLED nếu đã giữ chỗ |
| `locks_released` | sau khi ổn định: không còn PENDING, PREPARED hay quyết định chưa gửi xong |

---

## 6. Giả định về API (adapter)

API của hai bạn được cô lập trong `travel_client/adapters.py` và được chọn qua `api_profiles` trong config,
nên nếu SV1/SV2 đổi API thì chỉ cần thêm một profile mới.

* **Coordinator `sv1-v1`**: `POST /api/transactions` → `{transactionId, status, ...}`;
  `POST /api/transactions/{id}/end`, `/abort` (409 nếu đã quyết COMMIT); `GET /api/transactions/{id}`
  (404 nếu không có); trạng thái `ACTIVE, PREPARING, COMMIT_DECIDED, ABORT_DECIDED, COMMITTED, ABORTED`.
* **Resource Manager `sv2-v1`** nhận BEGIN và RESERVE từ Client ở `/transactions/begin` và `/transactions/reserve` với `transaction_id`. Coordinator thật gửi `transactionId` tới `/api/2pc/{prepare,commit,abort}`. Mock dùng `/transactions/{prepare,commit,abort}`. Xem [API của RM](../student2_resource_managers/docs/API_CONTRACT.md).
* PREPARE có thể trả YES hoặc NO trong HTTP 200. Trace phân biệt `VOTE_COMMIT`, `VOTE_ABORT`, `NO_RESPONSE` và lỗi HTTP. Nếu COMMIT hoặc ABORT trả trạng thái cuối tương ứng, trace ghi ACK.

---

## 7. Chạy với hệ thống thật của SV1 + SV2

Chạy `./scripts/Setup-Integrated.ps1` từ root, sau đó vào `student3_client_chaos` và chạy một trong các lệnh sau.

~~~powershell
& ./.venv/Scripts/python.exe -m scenarios run all --config config/merged-chaos.json
& ./.venv/Scripts/python.exe -m scenarios run S4 S5 S6 S7 S10 --config config/merged-chaos.json -v
& ./.venv/Scripts/python.exe -m scenarios up --config config/merged-chaos.json
~~~

Khi dùng `up`, mở terminal khác trong cùng thư mục. Để thử S6, chạy `& ./.venv/Scripts/python.exe -m chaos_injector add crash_after_reply --target hotel --path /api/2pc/prepare --restart-after-ms 1500`. Gửi booking qua `--config config/merged-chaos.json` với `--journal` trỏ tới đường dẫn do `up` in ra. Dừng demo trước khi chạy các ca tự động.

Proxy nghe tại 18100, 18101 và 18102 rồi chuyển yêu cầu đến 5000, 8001 và 8002. Mỗi lần chạy dùng thư mục riêng. `rm-state.json` lưu sức chứa trước và sau, trạng thái giao dịch và các giữ chỗ. `trace.txt` lưu đủ thông điệp kể cả khi báo cáo rút gọn S8, S10. Harness từ chối `reset_db=true`. Mẫu `real.example.json` chỉ dành cho checkout riêng có hỗ trợ các biến môi trường DB mới.

---

## 8. Lưu ý khi chạy trên Windows

* **Git Bash tự đổi đường dẫn**: `--path /transactions/prepare` biến thành `D:/.../Git/transactions/prepare`.
  Rule sẽ báo lỗi rõ ràng; hãy dùng PowerShell hoặc đặt `MSYS_NO_PATHCONV=1` trước lệnh.
* Kết nối tới một cổng localhost đã đóng mất khoảng **2 s** mới bị từ chối (Windows thử lại SYN), nên một
  dịch vụ vừa bị kill trông giống timeout hơn là "connection refused". Trace sẽ ghi `NO_RESPONSE (late reply: ...)` khi
  thông điệp tới nơi sau khi bên gọi đã bỏ cuộc.
* Trước khi khởi động, harness kiểm tra các cổng dịch vụ (18000–18002 với mock, 5000 và 8001–8002 với bản tích hợp), 18100–18102 qua proxy và 18199 với `up` qua proxy còn trống.
  Nếu một tiến trình cũ vẫn còn sống, nó dừng lại và báo lỗi thay vì chạy nhầm với database cũ.
* Dừng `scenarios up` bằng **Ctrl+C** để harness tắt sạch các tiến trình con.

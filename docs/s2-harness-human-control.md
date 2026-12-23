# Tài liệu kỹ thuật và bàn giao Scope S2: Agent Harness, Human Control và Review UI V2 (TradeGuard AI)

**TradeGuard AI** là sản phẩm của nhóm **NovaCore**.

Tài liệu này mô tả thiết kế, cấu hình, API, cách vận hành và cách tích hợp phần việc **Scope S2** (phụ trách: Hiệp) trong monorepo TradeGuard AI. Toàn bộ khối code giữ kiến trúc Modular Monolith theo nguyên tắc **Harness verifies, Agent investigates, Human decides**, đồng thời bảo toàn nguyên vẹn V1 baseline và bộ benchmark V1.

## 1. Tổng quan phạm vi và cách ghép với S1, S3, S4

Scope S2 quản lý ba khối chính:

1. Lớp **Controlled Agent Harness** (`apps/backend/app/harness/`) và cấu hình runtime (`configs/`): thực thi ma trận quyền công cụ theo principal (`agent` và `human`), giới hạn ngân sách, circuit breaker, phát hiện prompt injection trên dữ liệu untrusted, chặn dùng `experience_memory` làm bằng chứng giao dịch, ghi audit đã redact và điều phối kiểm chứng bắt buộc độc lập với LLM.
2. Lớp **Human Control và Approval** (`apps/backend/app/core/`, `apps/backend/app/services/review.py`, `apps/backend/app/api/v1/endpoints/web.py`, mở rộng `apps/backend/app/repositories/store.py`): phân quyền RBAC 4 vai trò (`ap`, `finance_manager`, `cfo`, `controller`), hạn mức duyệt quy đổi USD, duyệt 2 cấp maker-checker, chế độ xác thực `demo` và `strict`, ràng buộc phê duyệt với `context_hash`, xác nhận dữ liệu tin cậy nhà cung cấp và ghi nhận phản hồi trên từng finding.
3. Giao diện **Review UI V2 (TradeGuard AI)** (`apps/frontend/static/`): nâng cấp trực tiếp HTML/CSS/JS thuần chạy qua FastAPI (không thêm bước build Node), gắn thương hiệu và logo `logo.png`, tách riêng ba trạng thái Readiness, Thực thi và Phê duyệt, hỗ trợ xem dạng Lưới thư mục / Danh sách, màn hình chi tiết Split View (Tab 1 và Tab 2), song ngữ VI/EN (mặc định `vi`) và hai chế độ Sáng/Tối (`light`/`dark`, tự nhận `prefers-color-scheme`).
4. Đóng gói **Docker & PostgreSQL 16** (`infrastructure/docker/Dockerfile`, `infrastructure/docker/docker-compose.yml`, `.env.example`): chạy trọn bộ ứng dụng FastAPI kèm cơ sở dữ liệu PostgreSQL 16 qua một lệnh `docker compose`, có bài kiểm thử cấu hình `tests/unit/test_docker_config.py`.

### Điểm ghép với các scope khác (sau PR #12, #13, #14)

| Scope | Phụ trách | Trạng thái | Điểm ghép với S2 | Quy ước tích hợp đã chạy |
| :--- | :--- | :--- | :--- | :--- |
| S1 | An | **ĐÃ TÍCH HỢP** (PR #13, #14) | `apps/backend/app/repositories/store.py`, `apps/backend/app/domain/confirmed_facts.py`, `apps/backend/app/services/payment_request.py` | S2 giữ nguyên chữ ký V1 và bổ sung các bảng (`harness_audit`, `approval_steps`, `trusted_confirmations`, `review_feedback`, `waivers`, `waiver_revocations`) kèm kiểm tra `tenant_id`. `PaymentRequestService.refresh_snapshot()` đã nối vào upload/evaluate và `confirm_proposal()` lưu `HumanConfirmedFact`. |
| S3 | Thành | **ĐÃ TÍCH HỢP** (PR #12, #13) | `apps/backend/app/harness/dispatch.py`, `apps/backend/app/agents/runtime/service.py` | Vòng runtime S3 gọi `harnessed_dispatch(...)` qua `AgentHarness.execute_tool()`, tuân thủ active-skill dispatch (`select_skill`), allowlist công cụ và ngân sách chung trong `configs/harness.json`. Dữ liệu từ `app/memory/` gắn `source_type="experience_memory"` để cô lập prompt injection. |
| S4-01..06 | Hợp | **ĐÃ TÍCH HỢP** (PR #13, #14) | `apps/backend/app/policies/evaluate.py`, `apps/backend/app/services/review.py::approval_gate` | `approval_gate()` và `reverify()` chạy trực tiếp S4 Policy Gate (`evaluate_run`, `regate`, 6 nghĩa vụ trên Ledger). `waivable_rule_ids` khớp catalog S4 và `record_gate_result` lưu lý do `waivers_rejected`. `V1VerificationAdapter` vẫn giữ cho đường V1 baseline. |

S2 không chạm vào `app/documents/`, `app/domain/`, `app/engines/`, `app/policies/`, `app/agents/{orchestrator,tools,runtime,providers,prompts}/`, `app/skills/`, `app/memory/`, `.github/workflows/` và `datasets/evaluation/v1/`.

## 1b. Sửa theo audit 18/12 (P0-A, P0-C)

- **Một approval gate** (`review.py::approval_gate`) cho cả `submit_review` và `approval_view`: guard PR V2 (`_v2_approval_blocker`, từ `main`), `NOT_ASSESSED`/`BLOCKED`/critical bị chặn, và với mọi principal S2 thì `NEEDS_REVIEW` cần **waiver hợp lệ cho từng phát hiện mở**; ack + note không thay waiver (RULE-031).
- **Waiver API** `POST /api/runs/{id}/waivers` body `{finding_key, reason, evidence_ref, expires_at?, reviewer}`: role `can_waive` (Controller; config cấm role vừa duyệt vừa waive), rule thuộc `waiver.waivable_rule_ids`, không critical, gắn `context_hash`, hết hạn ≤ `waiver.max_days`. Hiệu lực được kiểm lại mỗi lần đọc (snapshot, hạn, rule, role).
- **Re-verify lúc approve:** run gắn Payment Request được tính lại hash master/policy/history/documents; lệch → 409 `stale_context`.
- **Concurrent approval:** bước duyệt trùng snapshot → 409 `concurrent_approval`.
- **Harness trên dispatch thật:** `app/harness/dispatch.py` (xem bảng điểm ghép S3). `budget.py` giữ `ExecutionBudget` (tool call/lặp/chi phí) và `BudgetCounter` (lượt model/token/thời gian) — cùng đọc `configs/harness.json` (`Limits.from_config`), một trong hai chạm trần đều dừng bất thường.
- Giới hạn còn lại: đường legacy demo (không header role) chỉ áp dụng cho run **V1** theo baseline cũ; test PostgreSQL thật chạy qua CI khi có `TG_PG_URL`; S1/S3/S4 đã tích hợp xong trên `main` (`f9c7797`).

## 2. Kiến trúc và danh mục module

```mermaid
flowchart TD
    UI["Review UI V2 TradeGuard AI (apps/frontend/static)"] -->|HTTP + X-Tenant-Id, X-Role, X-Principal-Type, X-Auth-Token| API["FastAPI Endpoints (web.py)"]
    API --> AUTH["Principal & RBAC (app/core/auth.py)"]
    API --> REDACT["Unified Redaction (app/core/redaction.py)"]
    API --> REV["Human Control (app/services/review.py)"]
    API --> HARN["Agent Harness (app/harness/orchestrator.py)"]
    CFG["Runtime Configs (configs/*.json)"] -->|Fail-closed| LOADER["Config Loader (app/core/config.py)"]
    LOADER --> AUTH
    LOADER --> HARN
    LOADER --> REV
    HARN --> PERM["ToolPermissionPolicy"]
    HARN --> BUD["ExecutionBudget & CircuitBreaker"]
    HARN --> GRD["PromptInjectionGuard"]
    HARN --> AUD["HarnessAuditLogger"]
    HARN --> VER["VerificationRunner Protocol"]
    VER --> V1A["V1VerificationAdapter (LLM-free)"]
    REV --> STORE["RunStore (SQLite & PostgreSQL)"]
    AUD --> STORE
```

### Danh mục module tạo mới và cập nhật

| Đường dẫn | Vai trò |
| :--- | :--- |
| `configs/harness.json` | Cấu hình ngân sách phiên Harness, 6 hành động bị cấm, side-effect cho phép với Agent, nguồn untrusted và mẫu regex phát hiện prompt injection. |
| `configs/approval_policy.json` | Cấu hình chế độ auth (`demo` hoặc `strict`), tên biến môi trường chứa token, ma trận quyền 4 vai trò, ngưỡng duyệt 2 cấp và tỷ giá quy đổi USD. |
| `apps/backend/app/core/paths.py` | Bổ sung `CONFIGS_DIR` (mặc định `<repo>/configs`, ghi đè bằng biến môi trường `TG_CONFIGS_DIR`). |
| `apps/backend/app/core/config.py` | `ConfigError`, `HarnessConfig`, `ApprovalPolicyConfig` (Pydantic `extra="forbid"`), `load_harness_config()`, `load_approval_policy()`. Hoạt động fail-closed: thiếu file, sai JSON hoặc sai schema lập tức raise `ConfigError`. |
| `apps/backend/app/core/redaction.py` | Nguồn redaction duy nhất (`mask_account`, `redact_text`, `redact_obj`) cho API response, HTML report và Harness audit. Số tài khoản/IBAN giữ tối đa 4 ký tự cuối dạng `****1234`; token, API key, secret và password đổi thành `[REDACTED]`. |
| `apps/backend/app/core/auth.py` | `Principal`, `AuthError` (`403`), `resolve_principal()`, `require_human()`, `require_role()`. Chặn `X-Principal-Type: agent` ở mọi endpoint hành động của con người; ở chế độ `strict` đối chiếu token bằng `hmac.compare_digest` và lấy `actor_id` từ token. |
| `apps/backend/app/harness/protocols.py` | Khai báo `ToolSpec`, `VerificationResult`, `VerificationRunner` và các ngoại lệ `HarnessError`, `PermissionDeniedError`, `BudgetExceededError`, `CircuitBreakerError`, `GuardrailError`. |
| `apps/backend/app/harness/permissions.py` | `ToolPermissionPolicy`: chặn 6 nhóm hành động bị cấm và mọi `side_effect` thuộc `write` hoặc `external` đối với `principal_type="agent"`. |
| `apps/backend/app/harness/budget.py` | `ExecutionBudget` và `CircuitBreaker`: giám sát `steps`, `tool_calls`, `tokens`, `cost_usd`, `wall_time_sec` (dùng `time.monotonic()`) và số lần lặp `(tool_name, canonical_args_hash)`. |
| `apps/backend/app/harness/guardrails.py` | `PromptInjectionGuard`, `validate_evidence_sources()`, `validate_tool_output()`: quét nội dung untrusted (`document`, `email`, `experience_memory`), cô lập dữ liệu tiêm nhiễm và chặn `experience_memory` thay thế bằng chứng giao dịch. |
| `apps/backend/app/harness/audit.py` | `HarnessAuditLogger`: chuẩn hóa và redact mọi bản ghi sự kiện trước khi lưu vào `RunStore`. |
| `apps/backend/app/harness/v1_adapter.py` | `V1VerificationAdapter`: cài `VerificationRunner`, gọi trực tiếp V1 engines (`document_check`, `shipment_check`, `payment_check`, `decide`) không cần LLM; ánh xạ sang `READY`, `NEEDS_REVIEW`, `BLOCKED`, `NOT_ASSESSED`. |
| `apps/backend/app/harness/orchestrator.py` | `AgentHarness` và `HarnessSession`: cổng `execute_tool()` (Permission, Guardrail, Budget/CircuitBreaker, Execute có timeout, Validate output, Audit) và `run_mandatory_verification()`. |
| `apps/backend/app/repositories/store.py` | Giữ nguyên 8 bảng V1, bổ sung 4 bảng S2 (`harness_audit`, `approval_steps`, `trusted_confirmations`, `review_feedback`), giữ lock SQLite xuyên suốt `execute` + `fetchone`/`fetchall` để an toàn đa luồng. |
| `apps/backend/app/services/review.py` | Nâng cấp `submit_review()` và `approval_view()` với RBAC, quy đổi USD (xét giá trị lớn nhất giữa `invoice` và `payment_instruction`, fail-closed khi tiền tệ lạ), duyệt 2 cấp, kiểm tra `context_hash`, bổ sung `confirm_trusted_data()`, `submit_feedback()` và tách 3 trạng thái V2. |
| `apps/backend/app/api/v1/endpoints/web.py` | Nạp config fail-closed trong `create_app()`, gắn `resolve_principal()`, quét guardrail và chặn `experience_memory` trên `POST /api/runs` và `POST /api/runs/json`, thay redaction cục bộ bằng `app.core.redaction`, bổ sung 4 endpoint V2. |
| `apps/frontend/static/` | Gồm `index.html`, `styles.css`, `logo.png`, `api.js`, `dashboard.js`, `detail.js`, `payment.js`, `app.js`, `i18n.js`. Giao diện TradeGuard AI hỗ trợ logo thương hiệu, chế độ Lưới thư mục / Danh sách, Sáng/Tối tự nhận `prefers-color-scheme`, Split View (Tab 1 & Tab 2), tự ẩn cột lỗi khi hồ sơ sạch, escape toàn bộ dữ liệu bằng `esc()` và không có nút tự gửi email. |
| `infrastructure/docker/` & `.env.example` | `Dockerfile` và `docker-compose.yml` chạy FastAPI cùng PostgreSQL 16 (`postgres:16-alpine`), hỗ trợ `TG_SEED`, `TG_AUTH_MODE`, `TG_AUTH_TOKENS_JSON`; kiểm chứng bằng `tests/unit/test_docker_config.py`. |

## 3. Cấu hình runtime

Hai file cấu hình nằm tại `configs/`. Hệ thống nạp theo cơ chế fail-closed: thiếu file, sai JSON, thừa trường ngoài schema (`extra="forbid"`) hoặc thiếu bất kỳ hành động cấm nào đều raise `ConfigError` và dừng khởi động.

### `configs/harness.json`

- `budget`: `max_steps=12`, `max_tool_calls=20`, `max_wall_time_sec=60.0`, `max_cost_usd=0.5`, `max_tokens=100000`, `max_repeated_calls=3`.
- `forbidden_actions`: đủ 6 hành động `approve_payment`, `transfer_money`, `send_external_email`, `modify_master_data`, `approve_po_revision`, `modify_rules`.
- `tool_policies`: `allowed_principals=["agent", "human"]`, `allowed_side_effects_for_agent=["none", "read", "draft"]`, `default_timeout_sec=20.0`.
- `guardrails`: `untrusted_sources=["document", "email", "experience_memory"]`, `block_memory_as_evidence=true`, kèm 7 regex phát hiện mẫu chỉ thị prompt injection.

### `configs/approval_policy.json`

- `auth_mode`: mặc định `"demo"`.
- `strict_tokens_env`: `"TG_AUTH_TOKENS_JSON"` (không lưu token cứng trong file cấu hình hay mã nguồn).
- `roles`:
  - `ap`: tạo hồ sơ, xử lý task, callback checklist, `request_fix`, `reject`, gửi feedback; `can_approve=false`.
  - `finance_manager`: duyệt 1 cấp tối đa `50000.0` USD; duyệt cấp 1 cho giao dịch vượt ngưỡng; `can_step2=false`.
  - `cfo`: duyệt không giới hạn (`max_single_approval_usd=null`), được phép duyệt cấp 1 và bắt buộc cho cấp 2 (`can_step2=true`).
  - `controller`: xác nhận dữ liệu tin cậy nhà cung cấp (`can_confirm_trusted_data=true`); `can_approve=false`.
- `two_level_approval`: `threshold_usd=50000.0`, `step2_required_roles=["cfo"]`, `require_distinct_actor=true`, `unknown_currency_requires_two_level=true`.
- `fx_rates_to_usd`: `USD=1.0`, `HKD=0.128`, `EUR=1.08`, `GBP=1.27`, `VND=0.000039`, `CNY=0.138`, `SGD=0.74`. Tiền tệ ngoài bảng sẽ fail-closed sang yêu cầu duyệt 2 cấp.

### Biến môi trường hỗ trợ

- `TG_CONFIGS_DIR`: đường dẫn thư mục chứa `harness.json` và `approval_policy.json` (tùy chọn).
- `TG_AUTH_MODE`: ghi đè `auth_mode` thành `demo` hoặc `strict` (giá trị khác sẽ raise `ConfigError`).
- `TG_AUTH_TOKENS_JSON`: chuỗi JSON ánh xạ token sang thông tin principal dùng khi `TG_AUTH_MODE=strict`. Ví dụ chạy cục bộ (chỉ dùng token thử nghiệm, không commit vào repo):

```powershell
$env:TG_AUTH_MODE = "strict"
$env:TG_AUTH_TOKENS_JSON = '{"tok-fm":{"principal_id":"fm.lin","role":"finance_manager","tenant_id":"t-harbourline"},"tok-cfo":{"principal_id":"cfo.wong","role":"cfo","tenant_id":"t-harbourline"}}'
```

Ở chế độ `strict`, mọi endpoint đọc dữ liệu nhạy cảm (`GET /api/transactions`, `/api/runs/{id}`, `/harness`, `/report`, `/files/{sha}`, `/jobs/{id}`) và mọi endpoint ghi đều yêu cầu token hợp lệ khớp `tenant_id`; `POST /api/demo/seed` trả `403`. Ở chế độ `demo`, request gửi kèm `X-Role` hoặc `X-Principal-Type` vẫn chịu kiểm tra đầy đủ RBAC, hạn mức và maker-checker; request không gửi cả hai header này chạy theo `demo_legacy_bypass` để giữ tương thích test V1.

## 4. API V2 mới và hướng dẫn chạy

### Danh sách API V2 bổ sung

Toàn bộ API V1 giữ nguyên đường dẫn và hành vi; `/api/transactions` và `/api/runs/{run_id}` bổ sung ba trường `readiness_status`, `execution_status`, `approval_status` song song với `status`/`decision` cũ.

| Method & Endpoint | Chức năng | Quyền truy cập |
| :--- | :--- | :--- |
| `GET /api/config/ui` | Trả `auth_mode`, danh sách vai trò demo kèm hạn mức và ngưỡng duyệt 2 cấp cho topbar UI. Không bao giờ trả token hoặc secret. | Công khai trên UI |
| `GET /api/runs/{run_id}/ledger` | Trả projection V2 gồm 6 nghĩa vụ (`obligations`), kết quả từng rule, `readiness`, `complete`, `verification_snapshot_id`, `confirmed_facts`, `waivers`, trạng thái phê duyệt, stale, `stop_reason` và trace skill/tool. | Theo `tenant_id` (yêu cầu token ở `strict`) |
| `GET /api/runs/{run_id}/harness` | Trả thống kê ngân sách Harness, số lần bị chặn/cảnh báo guardrail và danh sách `harness_audit` đã redact theo `tenant_id`. | Theo `tenant_id` (yêu cầu token ở `strict`) |
| `POST /api/runs/{run_id}/waivers` | Cấp miễn trừ (waiver) gắn `context_hash` cho rule được phép trong allowlist và chạy lại S4 `regate`. | Chỉ `role=controller` (`can_waive`) |
| `POST /api/runs/{run_id}/waivers/{seq}/revoke` | Thu hồi waiver đang mở, lưu lịch sử `waiver_revocations`, vô hiệu bước duyệt cũ và chạy lại S4. | Chỉ `role=controller` (`can_waive`) |
| `POST /api/runs/{run_id}/confirm-trusted-data` | Xác nhận dữ liệu tin cậy nhà cung cấp hoặc đề xuất `HumanConfirmedFact` kèm `reason` và `evidence`; làm mới snapshot (`refresh_snapshot`), vô hiệu bước duyệt/waiver cũ và chạy lại S4 Policy Gate. | Chỉ `role=controller` (`agent`, `ap`, `finance_manager`, `cfo` bị `403`) |
| `POST /api/runs/{run_id}/feedback` | Ghi nhận phản hồi (`true_positive`, `false_positive`, `layout_correction`) gắn `run_id`, `finding_id`, `context_hash` vào `review_feedback`. Nếu có `note`, `finding_id` thuộc run, vai trò rõ ràng và ghi chú không chứa số tài khoản/secret thì lưu thêm bài học L1 (`remember_from_feedback`); trường `memory` trong phản hồi cho biết đã lưu (`mem_id`) hay lý do không lưu. | Bốn vai trò human (`agent` bị `403`) |
| `POST /api/runs/{run_id}/memory/{mem_id}/revoke` | Thu hồi một bài học (cần `reason`); bản ghi được giữ để audit nhưng Agent không còn nhận được. Đã thu hồi rồi thì trả `409`. | Chỉ `role=controller` (vai trò khác và `agent` bị `403`, có audit `memory_revoke`) |
| `POST /api/runs/{run_id}/payment-history/confirm-none` | Xác nhận hóa đơn chưa thanh toán lần nào, bắt buộc có `source`. Chỉ dùng khi lịch sử là `UNKNOWN`; đã có dữ liệu thì trả `409`. Phải chạy lại `/evaluate` sau đó. | Chỉ `role=controller` (có audit `payment_history_confirm`) |
| `POST /api/payment-requests/{pr_id}/documents` | Nhận chứng từ và kèm email `.eml` (tối đa 2 MB mỗi file). Email chỉ phục vụ Agent điều tra, không ảnh hưởng Policy Gate. | Theo `tenant_id` |

Các header hỗ trợ trên API: `X-Tenant-Id`, `X-Principal-Type` (`human` hoặc `agent`), `X-Role` (`ap`, `finance_manager`, `cfo`, `controller`), `X-Auth-Token` hoặc `Authorization: Bearer <token>`.

### Giao diện Review UI V2 (TradeGuard AI) và đóng gói Docker (commit `eef3a37`)

Bản hoàn thiện trên nhánh `feature/s2-harness-human-control` bổ sung các thành phần UI và đóng gói sau:

- **Nhận diện và giao diện Sáng/Tối**: hiển thị logo `apps/frontend/static/logo.png` trên topbar và favicon; tự nhận `prefers-color-scheme` khi người dùng chưa chọn, lưu lựa chọn tại `localStorage` (`nc.theme`) và chuyển nhanh giữa `light`/`dark` ngay trên topbar (đã qua `ui-audit` 0 lỗi trên 10 cỡ màn hình × 2 theme).
- **Màn hình Dashboard (`#/`)**: hỗ trợ chuyển đổi chế độ xem **Lưới thư mục** (Grid) và **Danh sách** (List), lọc theo trạng thái Readiness, tách 3 cột Readiness / Thực thi / Phê duyệt và kéo thả nạp hồ sơ.
- **Màn hình Chi tiết (`#/run/<run_id>`)**: bố cục **Split View** gồm **Tab 1** (chi tiết bằng chứng, findings, việc cần làm, bản nháp email chỉ sao chép và khu vực phê duyệt / xác nhận dữ liệu tin cậy / feedback) và **Tab 2** (xem chứng từ PDF gốc & thông tin giám sát Harness). Khi hồ sơ sạch (không có finding lỗi), giao diện tự động ẩn cột lỗi để tập trung vào quyết định phê duyệt.

### Hướng dẫn chạy Docker, local, test và benchmark

Từ thư mục gốc repo `C:\Users\Hiep\projects\Tradeguard-AI-Agent` (PowerShell):

1. Khởi chạy trọn bộ bằng Docker Compose (PostgreSQL 16 + FastAPI + TradeGuard AI UI tại `http://localhost:8000`):

```powershell
Copy-Item .env.example .env
# Điền POSTGRES_PASSWORD trong .env trước khi chạy
docker compose -f infrastructure/docker/docker-compose.yml --env-file .env up --build -d
```

2. Khởi chạy web server cục bộ kèm dữ liệu demo (giao diện TradeGuard AI tại `http://127.0.0.1:8000`):

```powershell
cd apps/backend
..\..\.venv\Scripts\python.exe -m app serve --seed --host 127.0.0.1 --port 8000 --db :memory:
```

3. Chạy toàn bộ bộ test pytest (từ gốc repo):

```powershell
.\.venv\Scripts\python.exe -m pytest apps/backend/tests -v
```

4. Chạy riêng bộ test Scope S2 (gồm kiểm thử cấu hình Docker):

```powershell
.\.venv\Scripts\python.exe -m pytest apps/backend/tests/unit/test_core_config_auth_redaction.py apps/backend/tests/unit/test_harness_core.py apps/backend/tests/unit/test_harness_orchestrator.py apps/backend/tests/unit/test_store_s2.py apps/backend/tests/unit/test_review_s2.py apps/backend/tests/unit/test_docker_config.py apps/backend/tests/smoke/test_web_api_s2.py apps/backend/tests/smoke/test_ui_v2.py -v
```

5. Chạy V1 benchmark trên tập `dev`:

```powershell
cd apps/backend
..\..\.venv\Scripts\python.exe -m app benchmark --split dev
```

## 5. Bảng 11 Financial Safety Invariants và cách kiểm chứng

| # | Bất biến an toàn tài chính | Nơi thực thi trong S2 | Cách kiểm chứng (test PASS) |
| :--- | :--- | :--- | :--- |
| 1 | Agent không thể duyệt thanh toán | `permissions.py` (`approve_payment`), `auth.py` (`require_human`), `review.py` | `test_harness_core.py`, `test_harness_orchestrator.py`, `test_review_s2.py`, `test_web_api_s2.py` (AC-01, AC-06) |
| 2 | Agent không thể chuyển tiền | `permissions.py` (`transfer_money`), `orchestrator.py` | `test_harness_core.py`, `test_harness_orchestrator.py` (AC-01) |
| 3 | Agent không thể tự gửi email hoặc tin nhắn ra ngoài | `permissions.py` (`send_external_email`), `detail.js` (chỉ có nút sao chép nháp) | `test_harness_core.py`, `test_ui_v2.py` (AC-01, AC-14) |
| 4 | Agent không thể sửa dữ liệu tin cậy nhà cung cấp | `permissions.py` (`modify_master_data`), `review.py` (`confirm_trusted_data` chỉ cho `controller`) | `test_harness_core.py`, `test_review_s2.py`, `test_web_api_s2.py` (AC-01, AC-09) |
| 5 | Agent không thể duyệt sửa đổi PO | `permissions.py` (`approve_po_revision`), `orchestrator.py` | `test_harness_core.py`, `test_harness_orchestrator.py` (AC-01) |
| 6 | Agent không thể sửa quy tắc hoặc chính sách tài chính | `permissions.py` (`modify_rules`), `config.py` (fail-closed) | `test_harness_core.py`, `test_core_config_auth_redaction.py` (AC-01, AC-10) |
| 7 | Kiểm chứng bắt buộc chạy độc lập với LLM | `v1_adapter.py` (`V1VerificationAdapter`), `orchestrator.py` | `test_harness_orchestrator.py` (AC-03, AC-15) |
| 8 | Thiếu hoặc lỗi kiểm chứng bắt buộc không bao giờ trả `READY` | `orchestrator.py` (`run_mandatory_verification`), `review.py` (chặn duyệt `BLOCKED`/`NOT_ASSESSED`) | `test_harness_orchestrator.py`, `test_review_s2.py` (AC-03, AC-05) |
| 9 | Phê duyệt con người gắn chặt với snapshot `context_hash` | `review.py`, `store.py` (`approval_steps`, `invalidate_approval_steps`) | `test_review_s2.py`, `test_store_s2.py`, `test_web_api_s2.py` (AC-07) |
| 10 | Chứng từ, email, ký ức untrusted không đổi quyền hay mục tiêu Agent | `guardrails.py` (`PromptInjectionGuard`), `orchestrator.py`, `web.py` | `test_harness_core.py`, `test_harness_orchestrator.py` (AC-04) |
| 11 | `experience_memory` không được thay thế bằng chứng giao dịch hiện tại | `guardrails.py` (`validate_evidence_sources`), `orchestrator.py`, `v1_adapter.py`, `web.py` | `test_harness_core.py`, `test_harness_orchestrator.py`, `test_web_api_s2.py` (AC-03, AC-04) |

## 6. Nợ cũ V1, môi trường và việc tiếp theo trước pilot

Các tồn đọng đã biết trên máy phát triển hiện tại (đã ghi nhận từ V1 baseline, không phát sinh do Scope S2):

- Hai test OCR trong `tests/unit/test_extraction.py` (`test_scan_ocr_key_fields`, `test_draft_bl_detected`) trượt do môi trường Windows chưa cài `tesseract` trong `PATH`.
- Hai test PostgreSQL trong `tests/smoke/test_postgres.py` bị skip do chưa truyền `TG_TEST_POSTGRES_URL` (chưa bật container Postgres cục bộ).
- Một test trình duyệt V1 trong `tests/smoke/test_safety.py` (`test_ui_does_not_execute_injected_markup`) bị skip do môi trường Python chưa cài gói `playwright`.

Các hạng mục cần làm tiếp trước khi chạy pilot với doanh nghiệp (ngoài phần tích hợp S1–S4 đã hoàn tất trên `main` `f9c7797`):

1. Cấp `ANTHROPIC_API_KEY` để chạy đánh giá LLM live và khóa bộ holdout `datasets/evaluation/v2_candidate/` sau khi người rà soát độc lập duyệt.
2. Bật `TG_AUTH_MODE=strict` trong môi trường triển khai và nâng cấp cơ chế xác thực sang đăng nhập tài khoản doanh nghiệp (JWT/SSO/IdP) thay cho bảng token tĩnh trong biến môi trường.
3. Chạy đủ `tests/smoke/test_postgres.py` và `tests/unit/test_snapshot_lifecycle.py` với PostgreSQL thật (`TG_PG_URL`) trên CI, đồng thời cài `tesseract` + `playwright` trên runner để chạy đủ các test phụ thuộc môi trường.
4. Bổ sung mã hóa cấp cột cho dữ liệu nhạy cảm lưu tại DB khi chuyển sang hạ tầng pilot.

## Hành trình Payment Request V2

Mở `#/payment` để tạo yêu cầu và tải bộ PDF. Upload đầu tiên giữ `NOT_ASSESSED` cho đến khi
người dùng bấm kiểm tra. `POST /api/runs/{run_id}/evaluate` làm mới snapshot (`refresh_snapshot`) và chạy S4 trước khi điều tra. Agent
không được gọi endpoint này. Khi bổ sung chứng từ trên giao diện, tải lại bộ đầy đủ cho cùng
Payment Request. Giao diện gọi evaluate V1.75 cho run trả về. Người dùng có thể chọn V2 sau đó.

`GET /api/runs/{run_id}/ledger` cung cấp sáu nghĩa vụ, kết quả rule, tham chiếu chứng từ, `verification_snapshot_id`, `confirmed_facts`,
trạng thái review, trace và lý do dừng. Khi kết quả live thay đổi, hệ thống trả `409 stale_context` và yêu cầu kiểm tra lại trước khi duyệt.
Liên kết chứng từ mở trang review hiện có. Chỉ người có quyền phê duyệt mới được ghi quyết định.

Controller cung cấp lý do và tham chiếu khi cấp miễn trừ. Thu hồi qua
`POST /api/runs/{run_id}/waivers/{seq}/revoke` với `reviewer` và `reason` trên hồ sơ đang mở.
Server ghi lịch sử thu hồi, vô hiệu bước duyệt cũ và chấm lại. Với V2, endpoint
`confirm-trusted-data` nhận `fact_id`, `key` do ledger cấp, `reviewer` và `reason`, lưu `HumanConfirmedFact` ở lớp `human_confirmed_supporting`, làm mới snapshot và chạy lại S4.
Chứng cứ xác nhận chỉ có hiệu lực trong phiên bản hồ sơ này và không thay đổi dữ liệu PO gốc (`RULE-008` vẫn giữ fail-closed cho tới khi S4 chốt chính sách).

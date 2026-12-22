# TradeGuard AI — Tài liệu khởi động và bàn giao của nhóm NovaCore

Cập nhật: 2026-12-21. Tài liệu này cung cấp bối cảnh cuộc thi, hiện trạng triển khai từng phân hệ S1-S5, cách chạy nhanh và các ràng buộc bắt buộc để mọi phiên AI mới mở repo `Tradeguard-AI-Agent` có thể tiếp tục công việc ngay mà không làm hỏng phần đã hoàn thành.

## 1. Định vị sản phẩm và mục tiêu cuộc thi

- Cuộc thi: Hong Kong AI Agents Challenge, bảng Finance & Business Track.
- Kịch bản tham gia: Scenario 2 (Document & Repetitive Workflow Automation) kết hợp Scenario 3 (Monitoring & Risk Alerts).
- Hạn nộp vòng Đăng ký (Proposal PPT và Demo Video): **03/01/2027**.
- Bài toán: AI Agent kiểm soát bộ chứng từ xuất nhập khẩu (PO, Invoice, Packing List, Bill of Lading, Payment Instruction) và đề nghị thanh toán T/T xuyên biên giới từ doanh nghiệp nhập khẩu Hong Kong sang nhà cung cấp Việt Nam trước khi tiền rời tài khoản.
- Kiến trúc V2: Modular Monolith trong monorepo (`apps/backend/`, `apps/frontend/`), vận hành theo nguyên tắc "Harness verifies, Agent investigates, Human decides".
- **TradeGuard AI** là tên sản phẩm. **NovaCore** là tên nhóm phát triển. Dùng cách gọi này trên giao diện, slide và video demo.

## 2. Phân công S1-S5 và tiến độ hiện tại (2026-12-21)

Toàn bộ bốn phân hệ kỹ thuật S1–S4 đã tích hợp trên `main` (`f9c7797`, gồm PR #12 S3, PR #13 S2 `addbf5c` và PR #14 S1+S2+S4 `f9c7797`). Bộ kiểm thử backend đạt **1140+ tests PASS**, trong đó `tests/smoke/test_safety_suite_s4_09.py` đạt **25/25 PASS, 0 skipped**.

| Scope | Phụ trách | Phạm vi chính | Trạng thái hiện tại |
| :--- | :--- | :--- | :--- |
| S1 + S4-07..09 | An | Dữ liệu, Payment Request, trích xuất/grounding, PO reconstruction (`app/domain/`, `app/documents/`); đánh giá độc lập & safety (`evaluation/`) | **ĐÃ TÍCH HỢP trên `main`** (`f9c7797`, PR #5/#6/#8/#14): `refresh_snapshot`, `HumanConfirmedFact`, PG per-invoice advisory lock, 25/25 safety acceptance tests PASS. Còn ngoài code: `ANTHROPIC_API_KEY` cho live eval và khóa holdout độc lập. |
| S2 | Hiệp | Harness (`app/harness/`), Human Control & Approval (`app/core/`, `app/services/review.py`, `s2_actions.py`, route auth/review/waiver/ledger trong `web.py`), `configs/`, Review UI V2 (`apps/frontend/`), Docker | **ĐÃ TÍCH HỢP trên `main`** (`addbf5c` PR #13, `f9c7797` PR #14): `review_transaction`, CAS `set_status`, `waiver_revocations`, gỡ 3 bypass `payment_history_changed`, UI `#/payment`. Đã bổ sung 3 điểm hoàn thiện trên nhánh `fix/s2-post-pr14-sync` (mục 2.1). |
| S3 | Thành | Agent Runtime (`app/agents/runtime`, `providers`, `prompts`), Skills, Tool Registry V2 (`app/tools/registry/`), Memory (`app/memory/`) | **ĐÃ TÍCH HỢP trên `main`** (PR #12, `f9c7797`): active-skill dispatch (`select_skill`), nối `harnessed_dispatch` của S2 và đọc S4 Policy Gate. |
| S4-01..06 | Hợp | Rule catalog, Obligation Ledger 6 nghĩa vụ, Policy Gate (`app/policies/`), amount/duplicate checks | **ĐÃ TÍCH HỢP trên `main`** (`f9c7797`): `evaluate_run()`, `PolicyGateRunner`, `readiness_of()`, `regate()`, `waivers_rejected`. Còn quyết định chính sách `RULE-008` (`blocked_by_policy_review`). |
| S5 | Trân | Kinh doanh, Proposal PPT, Demo Video (`docs/business/`, `docs/competition/`) | Cần xác minh ngoài repo trước hạn 03/01/2027. |

### 2.1. S2 sau PR #13/#14 và nhánh `fix/s2-post-pr14-sync` (21/12)

Các cơ chế cốt lõi đã chạy ổn định trên `main` (`f9c7797`):
- **READY-only + waiver & thu hồi (P0-A, S2-04):** một hàm `approval_gate()` duy nhất đọc kết quả S4 Policy Gate cho cả API (`submit_review`) và UI (`approval_view`). `POST /api/runs/{id}/waivers` và `POST /api/runs/{id}/waivers/{seq}/revoke` chỉ cho role `can_waive` (Controller), gắn `context_hash`, lưu `waiver_revocations` và chạy lại S4 `regate`.
- **Snapshot lifecycle & concurrent approval (S2-05):** `refresh_snapshot()` chạy khi upload/evaluate; toàn bộ 3 bypass `payment_history_changed` đã xóa. Lúc duyệt, `review_transaction()` chạy `reverify()` trên dữ liệu live và ghi trạng thái qua CAS `set_status(expected_context_hash=...)`, kết hợp PG per-invoice advisory lock; lệch snapshot trả `409 stale_context`, duyệt trùng trả `409 concurrent_approval`.
- **Harness & HumanConfirmedFact (S2-02/03/06):** `harnessed_dispatch` bọc mọi tool call của S3 theo một nguồn ngân sách `configs/harness.json`. `confirm_proposal()` lưu `HumanConfirmedFact` (`human_confirmed_supporting`), làm mới snapshot, thu hồi waiver/bước duyệt cũ và chấm lại S4 mà không sửa PO gốc.

Ba điểm hoàn thiện bổ sung trên nhánh `fix/s2-post-pr14-sync`:
1. **Cập nhật selector UI V2 trong `apps/backend/tests/smoke/test_safety.py`**: đồng bộ `test_ui_does_not_execute_injected_markup` theo DOM thực tế của NovaCore UI V2 (`dashboard.js`).
2. **Đồng bộ `confirmed_facts` và `verification_snapshot_id` ra `ledger_view` và `payment.js`**: `GET /api/runs/{run_id}/ledger` trả đầy đủ hai trường này và màn hình `#/payment` hiển thị trực tiếp từ payload server (được kiểm chứng trong `tests/smoke/test_s2_journey.py`).
3. **Đồng bộ tài liệu Scope S2 và bàn giao**: cập nhật `docs/s2-remaining-tasks.md`, `docs/s2-harness-human-control.md` và `docs/PROJECT_HANDOVER_STATUS.md` khớp trạng thái sau PR #14.

Chi tiết giao diện ghép nối giữa các phân hệ xem tại [docs/architecture/module-ownership.md](architecture/module-ownership.md) và tài liệu bàn giao S2 tại [docs/s2-harness-human-control.md](s2-harness-human-control.md).

## 3. Cách chạy nhanh và kiểm thử

Chạy các lệnh dưới đây từ thư mục gốc repo `Tradeguard-AI-Agent` (PowerShell trên Windows):

### Chạy bằng Docker Compose (PostgreSQL 16 + FastAPI + TradeGuard AI UI)

```powershell
Copy-Item .env.example .env
# Mở .env và điền POSTGRES_PASSWORD trước khi chạy
docker compose -f infrastructure/docker/docker-compose.yml --env-file .env up --build -d
```

Sau khi container `db` khỏe mạnh và `app` khởi động, mở trình duyệt tại `http://localhost:8000` (mặc định tự nạp dữ liệu mẫu khi `TG_SEED=1`).

### Chạy cục bộ với `.venv` (SQLite trong bộ nhớ)

```powershell
cd apps/backend
..\..\.venv\Scripts\python.exe -m app serve --seed --host 127.0.0.1 --port 8000 --db :memory:
```

### Chạy kiểm thử và benchmark V1

```powershell
# Chạy toàn bộ test Scope S2 (từ thư mục gốc repo)
.\.venv\Scripts\python.exe -m pytest apps/backend/tests/unit/test_core_config_auth_redaction.py apps/backend/tests/unit/test_harness_core.py apps/backend/tests/unit/test_harness_orchestrator.py apps/backend/tests/unit/test_store_s2.py apps/backend/tests/unit/test_review_s2.py apps/backend/tests/unit/test_docker_config.py apps/backend/tests/smoke/test_web_api_s2.py apps/backend/tests/smoke/test_ui_v2.py -v

# Chạy toàn bộ bộ test backend
.\.venv\Scripts\python.exe -m pytest apps/backend/tests -v

# Chạy benchmark V1 trên tập dev (từ apps/backend)
cd apps/backend
..\..\.venv\Scripts\python.exe -m app benchmark --split dev
```

Lưu ý môi trường Windows cục bộ: hai test OCR trong `tests/unit/test_extraction.py` cần `tesseract` trong `PATH`; hai test PostgreSQL trong `tests/smoke/test_postgres.py` cần biến `TG_TEST_POSTGRES_URL`; một test trình duyệt V1 trong `tests/smoke/test_safety.py` cần gói `playwright`. Các mục này là nợ môi trường V1 có sẵn, không phải lỗi hồi quy của S2.

## 4. Nguyên tắc bắt buộc khi AI tiếp tục làm việc

Mọi phiên AI làm việc trên repo phải tuân thủ các ràng buộc trong [AGENTS.md](../AGENTS.md):

1. Bảo toàn tuyệt đối 11 Financial Safety Invariants:
   - Agent không được duyệt thanh toán, chuyển tiền, tự gửi email/tin nhắn ra ngoài, sửa dữ liệu tin cậy nhà cung cấp, duyệt sửa đổi PO hoặc sửa quy tắc tài chính (Invariants 1-6).
   - Kiểm chứng bắt buộc phải chạy độc lập với LLM; thiếu hoặc lỗi kiểm chứng không bao giờ trả `READY` (Invariants 7-8).
   - Phê duyệt con người phải gắn với mã băm snapshot `context_hash` và tự vô hiệu khi dữ liệu giao dịch thay đổi (Invariant 9).
   - Chứng từ, email và `experience_memory` là nguồn untrusted, không được đổi quyền hay mục tiêu Agent và không được dùng thay bằng chứng giao dịch hiện tại (Invariants 10-11).
2. Quy tắc Git: không push trực tiếp vào `main`, không force-push hay viết lại lịch sử. Làm việc trên nhánh `feature/<scope>-<mo-ta>` hoặc `fix/<mo-ta>`, dùng Conventional Commits và gộp qua Pull Request có CI xanh.
3. Bảo toàn V1 baseline: không phá vỡ `app/agents/orchestrator/graph.py`, `app/agents/tools/registry.py`, `datasets/evaluation/v1/` và các bài test/benchmark V1 (`critical_misses == 0`).
4. Tôn trọng ranh giới thư mục S1-S5: chỉ chỉnh sửa các thư mục thuộc scope đang phụ trách; mọi thay đổi trên giao diện dùng chung (`app/schemas/`, `app/api/`, `app/repositories/`, `app/tools/registry/`, `configs/`) cần phối hợp chủ sở hữu tương ứng.
5. Không gắn nhãn đã hoàn thành cho thư mục scaffold (`.gitkeep`, bản nháp `SKILL.md`); không commit `.env`, secret, token hay chứng từ doanh nghiệp thật; không ghi nguyên văn số tài khoản ngân hàng hoặc IBAN vào log.

## 5. Việc cần làm tiếp theo (hạng mục ngoài code)

1. Mở PR gộp nhánh `fix/s2-post-pr14-sync` vào `main` sau khi CI xanh.
2. **Khóa holdout độc lập (`blocked_by_independent_review`, S4-07):** người rà soát độc lập duyệt và khóa `datasets/evaluation/v2_candidate/` (20 hồ sơ) trước khi chấm điểm chính thức.
3. **Chạy đánh giá LLM live (`blocked_by_credentials`, S1-07 / S4-08):** cấp `ANTHROPIC_API_KEY` và chạy bộ lệnh trong `evaluation/reports/live_evaluation_readiness.md`, kèm 3 lượt kiểm thử live qua Docker Compose.
4. **Chốt chính sách `RULE-008` (`blocked_by_policy_review`, Hợp / S4):** quyết định liệu `HumanConfirmedFact` cho `unit_price`/`qty` có được đóng `RULE-008` khi chưa có PO sửa đổi hay tiếp tục giữ fail-closed.
5. **Chuẩn bị nộp vòng Đăng ký (03/01/2027) & pilot:** kiểm tra tên sản phẩm TradeGuard AI và nhóm NovaCore trên Proposal PPT, Demo Video; khi chuyển sang pilot thì bật `TG_AUTH_MODE=strict`, tích hợp SSO/IdP và chạy đủ suite PostgreSQL với `TG_PG_URL`.

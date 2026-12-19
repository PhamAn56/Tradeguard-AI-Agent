# Tài liệu khởi động nhanh và trạng thái dự án (NovaCore / TradeGuard AI)

Cập nhật: 2026-12-19. Tài liệu này cung cấp bối cảnh cuộc thi, hiện trạng triển khai từng phân hệ S1-S5, cách chạy nhanh và các ràng buộc bắt buộc để mọi phiên AI mới mở repo `Tradeguard-AI-Agent` có thể tiếp tục công việc ngay mà không làm hỏng phần đã hoàn thành.

## 1. Định vị sản phẩm và mục tiêu cuộc thi

- Cuộc thi: Hong Kong AI Agents Challenge, bảng Finance & Business Track.
- Kịch bản tham gia: Scenario 2 (Document & Repetitive Workflow Automation) kết hợp Scenario 3 (Monitoring & Risk Alerts).
- Hạn nộp vòng Đăng ký (Proposal PPT và Demo Video): **03/01/2027**.
- Bài toán: AI Agent kiểm soát bộ chứng từ xuất nhập khẩu (PO, Invoice, Packing List, Bill of Lading, Payment Instruction) và đề nghị thanh toán T/T xuyên biên giới từ doanh nghiệp nhập khẩu Hong Kong sang nhà cung cấp Việt Nam trước khi tiền rời tài khoản.
- Kiến trúc V2: Modular Monolith trong monorepo (`apps/backend/`, `apps/frontend/`), vận hành theo nguyên tắc "Harness verifies, Agent investigates, Human decides".
- Thương hiệu hiển thị: giao diện Review UI V2 hiện dùng thương hiệu **NovaCore** (`apps/frontend/static/logo.png`), trong khi tên repository giữ nguyên `Tradeguard-AI-Agent`. Nhóm cần thống nhất một tên gọi (NovaCore hoặc TradeGuard AI) trước khi chốt slide PPT và video demo.

## 2. Phân công S1-S5 và tiến độ hiện tại (2026-12-19)

Phân công theo audit 18/12/2026 (`TradeGuard_AI_Repository_Audit_2026-12-18.md`). Bản trước ghi sai owner S1/S4 và trạng thái S3; đã sửa.

| Scope | Phụ trách | Phạm vi chính | Trạng thái hiện tại |
| :--- | :--- | :--- | :--- |
| S1 + S4-07..09 | An | Dữ liệu, Payment Request, trích xuất/grounding, PO reconstruction (`app/domain/`, `app/documents/`); đánh giá độc lập & safety (`evaluation/`) | Đã merge vào `main` (PR #5, #6, #8). Còn: thống nhất contract/store với S4, live OCR/LLM, khóa holdout độc lập, 20/20 safety. |
| S2 | Hiệp | Harness (`app/harness/`), Human Control & Approval (`app/core/`, `app/services/review.py`, route auth/review/waiver trong `web.py`), `configs/`, Review UI (`apps/frontend/`), Docker | Đã đồng bộ `main` và merge vào `main` qua PR (19/12), kèm các sửa P0-A theo audit (xem mục 2.1). Còn: S3 nối `harnessed_dispatch` vào `service.py`, nối Gate S4 khi S4 merge, test PostgreSQL thật. |
| S3 | Thành | Agent Runtime (`app/agents/runtime`, `providers`, `prompts`), Skills, Tool Registry V2 (`app/tools/registry/`), Memory (`app/memory/`) | Vòng tool-use, 5 Skill registry đã merge (PR #3, #4). Chưa nối Harness S2 & Ledger/Gate S4; Memory L1–L2 mới là placeholder. |
| S4-01..06 | Hợp | Rule catalog, Obligation Ledger, Policy Gate (`app/policies/`), amount/duplicate checks | Trên `feature/s4`, **chưa merge**. Trên `main` chỉ có `gate_bridge.py` tạm. |
| S5 | Trân | Kinh doanh, Proposal PPT, Demo Video (`docs/business/`, `docs/competition/`) | Cần xác minh ngoài repo. |

### 2.1. S2 sau đợt sửa theo audit (19/12)

- **READY-only + waiver riêng (P0-A, S2-04):** một hàm `approval_gate()` duy nhất cho cả API (`submit_review`) và UI (`approval_view`). `NOT_ASSESSED`/`BLOCKED`/critical/PR V2 chưa READY → không duyệt. `NEEDS_REVIEW` chỉ duyệt được khi **mỗi** phát hiện mở có waiver hợp lệ; ack + note không còn đủ (RULE-031).
- **Waiver:** `POST /api/runs/{id}/waivers` — chỉ role `can_waive` (Controller; role duyệt không được waive), chỉ rule có closure W (`configs/approval_policy.json → waiver.waivable_rule_ids`, mirror catalog S4), không bao giờ critical, bắt buộc lý do + evidence, gắn `context_hash`, hết hạn ≤ `max_days`. Snapshot đổi → waiver tự mất hiệu lực.
- **Re-verify trước approve (S2-05):** với run gắn Payment Request, server tính lại master/policy/history/documents hash ngay lúc duyệt; lệch → 409 `stale_context`.
- **Concurrent approval (S2-05):** ghi bước duyệt trùng snapshot → người thua nhận 409 `concurrent_approval` (không 500).
- **Harness trên đường dispatch thật (S2-02/03/06):** `app/harness/dispatch.py::harnessed_dispatch` bọc mọi tool call của vòng S3 qua `AgentHarness.execute_tool` (allowlist skill → forbidden action/side-effect → budget tool-call + circuit breaker → timeout → output guardrail → audit có tenant/run/tool). Một nguồn limit: `configs/harness.json`. **Việc của S3:** thay `_dispatcher(...)` trong `agents/runtime/service.py` bằng `harnessed_dispatch(...)`.
- **Auth** cho các route S1/S3 mới (`/api/payment-requests*`, `/evaluate`, `/agent`, `/explain`) dùng cùng principal/tenant check S2.
- Đường legacy (demo, không header role) chỉ còn cho run V1; PR V2 luôn qua guard V2.

Chi tiết giao diện ghép nối giữa các phân hệ xem tại [docs/architecture/module-ownership.md](architecture/module-ownership.md) và tài liệu bàn giao S2 tại [docs/s2-harness-human-control.md](s2-harness-human-control.md).

## 3. Cách chạy nhanh và kiểm thử

Chạy các lệnh dưới đây từ thư mục gốc repo `Tradeguard-AI-Agent` (PowerShell trên Windows):

### Chạy bằng Docker Compose (PostgreSQL 16 + FastAPI + NovaCore UI)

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

## 5. Việc cần làm tiếp theo

1. Hợp (S4): cập nhật `feature/s4` theo `main` mới (đã có S2: `approval_gate`, bảng `waivers`, `harness/budget.py` hợp nhất) trước khi mở PR; xem bảng điểm ghép trong `docs/architecture/module-ownership.md`.
2. Thành (S3): thay `_dispatcher` trong `agents/runtime/service.py` bằng `app.harness.dispatch.harnessed_dispatch`, truyền `store`/`tenant_id` để audit lưu được.
3. Hợp (S4) + Hiệp: khi S4 merge, `approval_gate()` đọc Gate S4 thay cho `compute_readiness_status` + `_v2_approval_blocker`; `waivable_rule_ids` đọc từ `WAIVABLE_RULES` của catalog; waiver ghi vào Ledger (`waiver_id`).
4. An (S4-09): 4 test stub đang skip chờ S2 (BUG-04, BUG-05, invalid waiver, concurrent approval) có thể bật — logic đã có test trong `tests/unit/test_review_s2.py`, `tests/smoke/test_web_api_s2.py`.
5. Chạy test PostgreSQL thật (`TG_PG_URL`) cho bảng `waivers` và race approval; Docker compose sạch 3 lượt.
6. Thống nhất tên hiển thị (NovaCore / TradeGuard AI) trước khi làm slide và video (hạn **03/01/2027**).

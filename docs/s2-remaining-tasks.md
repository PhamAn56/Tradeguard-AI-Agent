# S2 — cập nhật sau bàn giao ngày 20/12/2026

Trạng thái sau commit 474b2a1 được cập nhật trong [hướng dẫn S2](s2-harness-human-control.md).
Các mục bên dưới là bản bàn giao ban đầu để đối chiếu.

- Đã có giao diện `#/payment`, API ledger, kiểm quyền evaluate, kiểm tra lại khi upload bản sửa trên UI,
  thu hồi waiver và giao dịch review. S4 lưu thêm kết quả từng rule và lý do từ chối waiver.
- Harness ghi từng lần retry vào ngân sách phiên. Provider hiện chỉ báo số token, chưa có giá USD thực.
- Xác nhận làm đổi snapshot, lưu chứng cứ và chạy lại S4. S1 cần quy định cách sử dụng từng loại
  fact đã xác nhận trong TransactionContext. Hiện xác nhận không thay số liệu chứng từ.
- Chờ S1 xử lý hash history lưu trên Payment Request. Khi duyệt S2 so snapshot ledger đã xem với
  snapshot vừa chấm trên history live và yêu cầu evaluate lại nếu khác.
- Cần kiểm tra riêng với LLM live khi được cấp quyền. Xem [kết quả smoke](s2-smoke.md).

## Bản bàn giao gốc

Nhánh: `feature/s2-harness-human-control` (trên `main @ 3d43aed`). Phạm vi: CHỈ S2 (Hiệp).
Đọc trước: `AGENTS.md`, `docs/s2-harness-human-control.md`, `docs/architecture/module-ownership.md`.
Chạy test: `cd apps/backend && ../../.venv/Scripts/python.exe -m pytest -q` (baseline: 1124 pass, 8 skip môi trường).
Quy tắc: không xóa/skip test để CI xanh; không nới allowlist waiver; READY ≠ approved; LLM không bao giờ ra READY.

## Đã xong (commit này)
- **H-03** `submit_review` approve: kiểm verdict đã lưu → `reverify()` chạy lại S4 trên dữ liệu live (chỉ chặt hơn,
  không ghi state) → kiểm lại; ghi status qua `_commit_status` = `RunStore.set_status(..., expected_context_hash=)` (CAS).
- **H-04** `rule_waivable()` so allowlist theo Rule ID canonical; `waiver_snapshot()` = `policy_gate.ledger_context_hash`
  cho V2; `grant_waiver` xong thì `reverify(persist=True)` → S4 `regate`.
- **H-07** 4 test S4-09 hết skip + test Case 1 READY, waiver hết hạn/sai snapshot, race check-to-write,
  `test_postgres.py::test_concurrent_approval_and_status_cas_on_postgres` (chỉ CI chạy, cần `TG_PG_URL`).
- **H-01** đã đóng bởi PR #12 (`harness/dispatch.py::harnessed_dispatch`).

## Chưa làm — theo thứ tự hạn

### 1. INT-02 (hạn 21/12) — public API → S4 → readiness
- Chốt semantics `POST /api/payment-requests/{pr_id}/documents`: hoặc gọi `policies.evaluate.evaluate_run` ngay
  sau upload, hoặc giữ `NOT_ASSESSED` tới `/evaluate`. Hiện: giữ NOT_ASSESSED, `/evaluate` mới verify.
  Ghi quyết định vào `docs/s2-harness-human-control.md`.
- `GET /api/runs/{run_id}` (hoặc mới `GET .../ledger`): trả projection đủ 6 OBL (status, applicability, rule_results,
  subject, evidence refs, expected/actual, severity), readiness, complete, snapshot id, stop_reason tách riêng,
  approval status + stale. Nguồn: `state["policy_gate"]` (`policies/readiness.py::record_gate_result`). Không để UI
  tự dựng obligations từ findings V1.
- `POST /api/runs/{run_id}/evaluate` hiện **không kiểm quyền** principal (chỉ `principal_dep`) — chặn agent principal.
- AC: test route thật Case 1 → READY; thiếu chứng từ / critical → không READY.

### 2. H-02 / INT-03 (hạn 22/12, cùng Thành) — một budget canonical
- `harness/budget.py` có `ExecutionBudget`/CircuitBreaker (harness session) và `Limits`/`BudgetCounter` (loop S3,
  `agents/runtime/service.py`). Chọn một bên làm nguồn, bên kia thành adapter; một ledger cost/step cho một
  execution, retry không đếm hai lần, không bypass.
- Rà/viết test: unauthorized tool, cross-tenant args, retry trong budget, no-progress, timeout, token/elapsed,
  denied có audit, live/mock parity (xem `tests/unit/test_agent_v2_integration.py`).

### 3. H-04 phần còn lại + H-05 (hạn 23/12)
- **Thu hồi waiver**: store chưa có cột `revoked_at`/`revoked_by`. Thêm migration cộng thêm (không phá),
  endpoint `POST /api/runs/{run_id}/waivers/{seq}/revoke` (human, role `can_waive`, lý do), `active_waivers` bỏ waiver
  đã thu hồi, rồi `reverify(persist=True)`. Test: thu hồi → hết READY, approve 409.
- `record_gate_result` (S4, Hợp) không lưu `waivers_rejected` — nhờ Hợp thêm để `grant_waiver` trả lý do bị từ chối.
- **H-05** `/confirm-trusted-data`: xác nhận gắn fact ID, source, role, validity, snapshot → tạo snapshot/run mới
  (context builder của An đọc trusted confirmations) → vô hiệu verdict/approval cũ → `evaluate_run` → trả ledger mới.
  Client không được tự khai trusted. Không tự ghi master.

### 4. H-06 / INT-08 (hạn 24/12) — UI V2
- Giữ UI tĩnh `apps/frontend/static/` (`api.js`, `detail.js`). Thêm: tạo PR, upload, evaluate, bảng 6 OBL,
  evidence, actual variant + trace skill/tool, confirm fact, waiver (+ thu hồi), re-evaluate, approve.
- Mọi trạng thái lấy từ server; UI không tự tính READY; READY khác approval status. Case 1–4 đi hết từ giao diện.

### 5. H-08 / INT-14 (hạn 26/12) — Docker
- `docker compose -f infrastructure/docker/docker-compose.yml up --build`: PG + Tesseract, chạy no-key và live
  (nếu được cấp key). 3 lượt sạch Case 1–4, lưu smoke report (health, UI, latency, cost). Không commit secret.

## Cần báo người khác
- **An**: hash snapshot trên bản ghi PR (`pr.history_hash`…) tạo lúc create và không bao giờ làm mới → history ERP
  nhập sau khi tạo PR khiến run bị `payment_history_changed` mãi mãi. S2 tạm bỏ đúng lý do này ở
  `services/review.py::_v2_approval_blocker` và route review (`web.py`) vì approve đã chạy lại S4 trên history live.
  Sửa gốc: làm mới snapshot PR khi upload/evaluate. Khi sửa xong thì gỡ hai chỗ bỏ qua đó.
- **S2-06**: chưa rà test trace/masking/injection hiện có có đủ AC không.

# S2: trạng thái hoàn thiện sau PR #13, PR #14 và nhánh `fix/s2-post-pr14-sync`

Cập nhật: 2026-12-21. Baseline trên `main`: `f9c7797` (đã gộp S3 PR #12, S2 PR #13 `addbf5c`, S1+S2+S4 PR #14 `f9c7797`). Chi tiết thiết kế và API xem tại [hướng dẫn S2](s2-harness-human-control.md), kết quả smoke xem tại [s2-smoke.md](s2-smoke.md).

## Đã đóng (không còn việc code mở ở S2)

### Đã gộp ở PR #13 (`addbf5c`, nhánh `feature/s2-harness-human-control`)
- **H-01**: `harness/dispatch.py::harnessed_dispatch` đã nối vào đường dispatch thật của S3 (cùng PR #12).
- **H-02 / INT-03**: hợp nhất giới hạn ngân sách từ một nguồn `configs/harness.json`; Harness ghi từng lần retry vào ngân sách phiên (provider hiện báo số token, chưa gắn đơn giá USD thực).
- **H-03**: `submit_review` chạy `reverify()` trên dữ liệu live và ghi trạng thái qua `RunStore.set_status(..., expected_context_hash=...)` (CAS) trong `review_transaction()`.
- **H-04**: kiểm `rule_waivable()` theo allowlist Rule ID canonical, gắn waiver với `policy_gate.ledger_context_hash`, thêm bảng `waiver_revocations`, endpoint `POST /api/runs/{run_id}/waivers/{seq}/revoke` và trả `waivers_rejected` từ S4.
- **INT-02**: giữ `NOT_ASSESSED` sau upload đầu tiên tới khi gọi `POST /api/runs/{run_id}/evaluate` (chặn `agent` principal), bổ sung `GET /api/runs/{run_id}/ledger` trả đủ 6 nghĩa vụ từ `state["policy_gate"]`.
- **H-06 / INT-08**: giao diện `#/payment` (UI V2 tĩnh) hỗ trợ tạo PR, upload, evaluate, bảng 6 nghĩa vụ, bằng chứng, trace skill/tool, confirm fact, waiver, thu hồi waiver và phê duyệt.
- **H-07**: mở toàn bộ các test S4-09 từng bị skip và bổ sung test PostgreSQL `test_concurrent_approval_and_status_cas_on_postgres`.
- **H-08 / INT-14**: cấu hình Docker Compose (FastAPI + PostgreSQL 16 + Tesseract) kèm kiểm thử cấu hình `tests/unit/test_docker_config.py`.

### Đã gộp ở PR #14 (`f9c7797`, tích hợp S1 + S2 + S4)
- **Snapshot lifecycle (`S1-03`, `INT-01`, `INT-05`, `D-02`)**: nối `PaymentRequestService.refresh_snapshot()` vào `POST /api/payment-requests/{pr_id}/documents` và `POST /api/runs/{run_id}/evaluate`.
- **Xóa 3 bypass `payment_history_changed`**: gỡ toàn bộ 3 đoạn tạm bỏ qua `payment_history_changed` trong `app/services/review.py` và `app/api/v1/endpoints/web.py`; lịch sử thanh toán thay đổi sau `/evaluate` bị chặn với `409 stale_context`.
- **H-05 (`HumanConfirmedFact`)**: `app/services/s2_actions.py::confirm_proposal()` kiểm tra và lưu `HumanConfirmedFact` (`fact_layer="human_confirmed_supporting"`), gọi `refresh_snapshot()`, thu hồi waiver/bước duyệt cũ và chạy lại S4 Policy Gate; không sửa dữ liệu PO gốc.
- **PG advisory lock & concurrency**: bổ sung PostgreSQL per-invoice advisory lock và test đồng thời 2 kết nối cho race lịch sử thanh toán, PR cạnh tranh và sửa đổi chứng từ.
- **Safety suite S4-09**: `tests/smoke/test_safety_suite_s4_09.py` đạt **25/25 PASS, 0 skipped**.

### Đã hoàn thiện trên nhánh `fix/s2-post-pr14-sync`
- **Selector UI V2 trong `test_safety.py`**: cập nhật `test_ui_does_not_execute_injected_markup` khớp với DOM của Review UI V2 (`dashboard.js`).
- **Đồng bộ `ledger_view` và `payment.js`**: `GET /api/runs/{run_id}/ledger` trả thêm `confirmed_facts` và `verification_snapshot_id`, đồng thời hiển thị đồng bộ trên màn hình `#/payment` (`apps/frontend/static/payment.js`, kiểm chứng trong `tests/smoke/test_s2_journey.py`).
- **Đồng bộ tài liệu**: cập nhật `docs/s2-remaining-tasks.md`, `docs/s2-harness-human-control.md` và `docs/PROJECT_HANDOVER_STATUS.md`.

### Nghiệm thu REL (2026-12-22, từ `main` @ `ef7ca9f`): nhánh `fix/rel-h6-agent-mode-badge` → `fix/rel-h2-memory-api` → `chore/rel-h3-services-coverage`

Trạng thái: **Implemented**, chưa Integrated/Accepted (chờ PR và review).

- **REL-H2**: `POST /feedback` ghi bài học L1 khi đủ nguồn gốc; thêm `POST /api/runs/{run_id}/memory/{mem_id}/revoke` chỉ cho controller; UI hiện danh sách bài học và nút thu hồi. Sửa kèm: ghi memory trên SQLite nay được commit; bảng `experience_memory` nằm trong schema chính của `RunStore`; `mem_id` toàn chữ số không còn bị che như số tài khoản.
- **REL-H6**: badge chế độ chạy ở `#/payment` và tab "Nhật ký kiểm soát AI". Lần chạy Live V2 có task mẫu không còn bị gắn nhãn dự phòng.
- **REL-H3**: coverage `services` 88.6% → 97.7%; `ruff --fix` phần an toàn cho `api` và `services` (203 → 27 cảnh báo, không tính `RUF100`).
- **REL-H1**: [kế hoạch tách module](s2-module-split-plan.md), làm sau 02/01.
- Kiểm chứng: `pytest` 1332 passed, 3 skipped với `TG_PG_URL` (PostgreSQL 16) và `TG_REQUIRE_BROWSER=1`.
- Còn mở: **REL-H5** (nhóm quyết định deploy, hạn 27/12); ảnh "Live V2" thật cần `ANTHROPIC_API_KEY`.

## Hạng mục còn lại (ngoài code)

Các đầu việc code thuộc Scope S2 đã đóng. Phần còn lại là các điều kiện vận hành, chính sách và kiểm định ngoài code:

1. **Khóa bộ holdout độc lập (`blocked_by_independent_review`, S4-07)**: `datasets/evaluation/v2_candidate/` (20 hồ sơ ứng viên) chờ người rà soát độc lập xác nhận và khóa trước khi chấm điểm chính thức.
2. **Thông tin xác thực LLM live (`blocked_by_credentials`, S1-07 / S4-08)**: môi trường hiện chưa cấp `ANTHROPIC_API_KEY`; khi có key sẽ chạy các lệnh đánh giá live trong `evaluation/reports/live_evaluation_readiness.md` và kiểm tra trực tiếp luồng live trên Docker.
3. **Quyết định chính sách `RULE-008` (`blocked_by_policy_review`, S4 / Hợp)**: hiện giữ fail-closed khi `HumanConfirmedFact` xác nhận `unit_price`/`qty` mà chưa có PO sửa đổi được duyệt.
4. **Chuẩn bị pilot doanh nghiệp**: bật `TG_AUTH_MODE=strict`, tích hợp xác thực doanh nghiệp (JWT/SSO/IdP), chạy đủ suite PostgreSQL với `TG_PG_URL` trong CI và bổ sung mã hóa cấp cột cho dữ liệu nhạy cảm.

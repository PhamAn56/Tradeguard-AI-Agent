# REL-H1: kế hoạch tách `web.py` và `review.py` (sau 02/01)

Chỉ là kế hoạch. **Không tách trước Core Freeze 26/12.** Mục tiêu: chia file theo nhóm chức năng, không đổi hành vi, URL hay mã lỗi.

## Hiện trạng

- `apps/backend/app/api/v1/endpoints/web.py`: một hàm `create_app()` chứa toàn bộ route. Route dùng chung biến cục bộ (`store`, `engine`, `harness`, `a_policy`, `pr_service`, `ctx_builder`) và hàm lồng (`_resolve`, `principal_dep`, `load_or_404`, `ledger_view`...).
- `apps/backend/app/services/review.py`: phê duyệt, waiver, xác minh lại, xác nhận dữ liệu, góp ý và view nằm chung một file.

## `web.py` → `api/v1/endpoints/`

| File mới | Route |
|---|---|
| `deps.py` | `AppDeps` (store, engine, harness, policy, pr_service...), `principal_dep`, `load_or_404`, `_enforce_human_task_action` |
| `payment_requests.py` | `/api/payment-requests*` |
| `runs.py` | `/api/runs` (tạo, xem), `/api/transactions`, `/api/batches`, `/api/jobs`, `/api/files`, `harness`, `ledger`, `agent`, `explain`, `evaluate`, `report` |
| `review.py` | `review`, `waivers`, `confirm-trusted-data`, `feedback`, `memory/{mem_id}/revoke`, `checklist`, `tasks` |
| `demo.py` | `/api/demo/*`, `_seed` |
| `web.py` | Còn `create_app()`: đọc cấu hình, dựng `AppDeps`, gắn router, exception handler, static |

Mỗi file có một hàm `router(deps) -> APIRouter`. Không dùng biến toàn cục, vì test tạo nhiều app cùng lúc với DB khác nhau.

## `review.py` → `services/`

| File mới | Hàm |
|---|---|
| `review_common.py` | `ReviewError`, `ReviewForbiddenError`, `_audit`, `_deny`, `_resolve_actor_id`, `finding_key`, `open_findings`, `compute_*` |
| `waiver.py` | `waiver_snapshot`, `rule_waivable`, `active_waivers`, `grant_waiver`; nhận thêm `revoke` từ `s2_actions.py` |
| `reverify.py` | `_NoWriteStore`, `reverify` |
| `approve.py` | `approval_gate`, `submit_review`, `approval_view`, quy đổi USD, `_commit_status`, `_add_step_once` |
| `review.py` | `confirm_trusted_data`, `submit_feedback` và re-export tên cũ để import hiện có không vỡ |

`approval_gate` vẫn là chốt phê duyệt **duy nhất** (xem `module-ownership.md`).

## Thứ tự PR

1. `review_common.py` + `waiver.py` + `reverify.py`
2. `approve.py`
3. `deps.py` + `demo.py` + `payment_requests.py`
4. `runs.py` + `review.py` (route)

Mỗi PR chỉ di chuyển code. Điều kiện merge: không sửa expected output của test, danh sách route từ `app.openapi()` giống hệt trước khi tách, CI xanh (PG16 + Playwright). Riêng chỗ test `monkeypatch` theo đường dẫn module (ví dụ `review.is_v2_run`) phải đổi đường dẫn trong cùng PR.

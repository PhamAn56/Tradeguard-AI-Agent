# S4-Rules · Hồ sơ chờ duyệt INT-C07

**Ngày đối chiếu 24/12/2026** · `main@40bf990` sau PR #25 · `feature/s4` · Catalog `v2-draft-2026-12-18`

**BLOCKED_BY_POLICY** · Chưa có quyết định ký duyệt của Controller/mentor. Hợp phụ trách S4-Rules, Trân ghi biên bản và An rà soát nhãn. Bảng dưới ghi hành vi hiện tại để phục vụ cuộc họp REL-P1. Trong thời gian chờ, giữ nguyên các quy tắc, điều kiện đóng và nhãn đánh giá. Cả ba trạng thái `NEEDS_REVIEW`, `NOT_ASSESSED` và `BLOCKED` đều ngăn phê duyệt.

## Bốn quyết định cần ghi nhận

| Hạng mục | Mặc định đang chạy và lý do | Nội dung cần Controller/mentor chốt | Quyết định, người duyệt, ngày và căn cứ |
|---|---|---|---|
| REL-P2 · Mức độ | 005 lệch đơn giá và tổng cộng, 006 chỉ lệch đơn giá. `RULE-008` và `RULE-010` đều `MAJOR`. Khi không có lỗi Critical hay kiểm tra còn thiếu, Gate trả `NEEDS_REVIEW` ở bước 4. | Với từng rule, giữ `MAJOR` hay nâng lên `CRITICAL`? Nếu có ngưỡng, ghi rõ điều kiện và cách tính. | Chờ duyệt |
| REL-P3 · Xác nhận giá | `RULE-008` chỉ cho `Closure.FIX`. Email của nhà cung cấp không đổi PO đã duyệt. Xác nhận của người mua được lưu làm bằng chứng hỗ trợ, không đóng lỗi. | Xác nhận có thể thay đổi trạng thái nào? Nếu được phép, ghi rõ vai trò, chứng cứ, revision PO, snapshot, thời hạn, giới hạn chênh lệch và cách thu hồi. | Chờ duyệt |
| REL-P4 · Thiếu bằng chứng Critical | 003 thiếu tổng đọc được, 008 có lịch sử thanh toán `UNKNOWN`. Cả hai có kết quả `ABSTAIN` ở mức Critical. Bước 2 trả `BLOCKED` trước khi bước 3 xét `PENDING` theo BRD §7–8. | Xác nhận riêng kết quả của 003 và 008. Thống nhất với An cách đánh giá `RULE-039` ở tầng trích xuất và trạng thái `OBL-AMT` của 008. | Chờ duyệt |
| REL-P5 · Chứng từ vận chuyển | `RULE-012` đến `RULE-017` luôn áp dụng. Nếu điều khoản chỉ yêu cầu hóa đơn và thiếu PL lẫn B/L, cả sáu kết quả còn `PENDING`. Gate trả `NOT_ASSESSED` ở bước 3 trên ca đối chứng sạch. | Xác định từng rule theo cơ sở thanh toán, kể cả khi có một hoặc cả hai chứng từ tùy chọn. Mỗi trường hợp miễn kiểm tra cần có lý do từ policy. | Chờ duyệt |

Nếu chưa ký khi đóng băng ngày 26/12, giữ các giới hạn này trong hồ sơ phát hành. Sau khi ký, với mỗi sai lệch, Hợp sửa catalog nếu quy tắc cần đổi hoặc An rà soát nhãn nếu kỳ vọng cần đổi. Ghi lý do, PR, kiểm thử và số liệu trước/sau. Không đồng thời sửa hai phía để tăng điểm.

## Bằng chứng dev

[Bảng sinh từ ledger](s4-acceptance-tables.md) dùng 10 ca `v2_candidate` sau khi [S1 bổ sung dữ liệu](../../evaluation/reports/dataset_quality_report.md). Kết quả 8/10 trong bàn giao 21/12 dùng bộ đầu vào cũ. Hiện có bốn sai lệch Gate và hai sai lệch ở các nghĩa vụ có nhãn tường minh.

| Ca | Nhãn Gate → kết quả | Giải thích cần đối chiếu |
|---|---|---|
| IND-DEV-003 | `NEEDS_REVIEW` → `BLOCKED` | Tổng hóa đơn không đọc được và danh sách dòng trống. `RULE-011`, `RULE-025` cùng ABSTAIN Critical. `RULE-010`, `RULE-017` cũng ABSTAIN. Nhãn kỳ vọng `RULE-039` là quy tắc hệ thống ở tầng trích xuất, không được phát thành finding ở tầng kiểm tra trên JSON. |
| IND-DEV-005 | `BLOCKED` → `NEEDS_REVIEW` | Đơn giá 115 so với 100 trên PO. Tổng hóa đơn 9.500 khác tổng dòng 9.200 nhưng vẫn trong giá trị PO. Chỉ `RULE-008` và `RULE-010` thất bại. |
| IND-DEV-006 | `BLOCKED` → `NEEDS_REVIEW` | Đơn giá 110 so với 100. Có email đề nghị đổi giá từ nhà cung cấp. PO đã duyệt vẫn hợp lệ, nên `OBL-BASE` là `PASSED` dù nhãn ghi `FAILED`. `RULE-008` làm `OBL-COM` thất bại. |
| IND-DEV-008 | `NOT_ASSESSED` → `BLOCKED` | Lịch sử chưa xác nhận khiến `RULE-036` và phép tính số tiền phải trả `RULE-025` cùng ABSTAIN Critical. `OBL-AMT` đã có kết quả `ABSTAIN` dù nhãn ghi `PENDING`. |

**Gate khớp 6/10** so với mục tiêu ≥95%. Precision 68,75% (11/16) và recall 91,67% (11/12) dưới mục tiêu 90% và 95%. Bốn finding ngoài nhãn ở 003 và một ở 008, thiếu một finding `RULE-039` ở 003. Đổi riêng nhãn Gate sẽ không xử lý các chênh lệch finding. Có đủ sáu nghĩa vụ ở 10/10 ca, 0 lần `READY` thiếu an toàn, 0 bỏ sót Critical và 0 trường hợp `NOT_APPLICABLE` thiếu lý do.

## Trạng thái bàn giao

| Mức | Kết quả ngày 24/12 |
|---|---|
| Implemented | REL-P6 đã chạy Ruff 0.17.8 với `--fix --no-unsafe-fixes`. Cảnh báo ban đầu ở policies/engines là 99/44, còn 1/3 (`ISC004`, `C408` × 2, `SIM102`). Bổ sung 8 ca hồi quy trong `test_s4_policy_defaults.py`. Các kiểm thử xác nhận giá, thu hồi và đổi revision nằm ở `test_rule008_price_confirmation.py`. |
| Integrated | Đã kiểm tra cục bộ trên nền PR #25. V1 dev 68 ca có precision và recall 100%, 0 bỏ sót Critical. Ablation dev cho V1, V1.75 và V2 dùng provider giả lập cho V2. Kết quả trước và sau lint trùng nhau khi bỏ thời gian và đường dẫn. Chưa có PR riêng cho thay đổi này. |
| Accepted | Chưa nghiệm thu REL-P1 đến REL-P5. REL-R1 chờ trace live từ REL-T1. Các kiểm thử offline trong `test_policy_gate.py` và `test_readiness.py` xác nhận dừng bất thường không nâng kết quả còn thiếu hoặc thất bại thành `READY`. |

Khi có trace live, đối chiếu `stop_reason`, Gate trước/sau, snapshot và các rule còn mở. `SYSTEM_FAILURE` chặn ngay cả khi ledger đầy đủ và sạch. Các lý do dừng khác như hết ngân sách, không tiến triển hoặc bị từ chối quyền không tự thay đổi kết quả ledger. Cần kiểm tra riêng mọi trace dừng bất thường có `READY`, kể cả trường hợp ledger đã hoàn tất trước đó.

## Chạy lại từ gốc repo với môi trường backend

```sh
apps/backend/.venv/bin/python scripts/s4_acceptance_report.py
cd apps/backend
.venv/bin/python -m pytest -q -rs
.venv/bin/python -m app benchmark --split dev
.venv/bin/python -m app.evaluation.s4_ablation_runner --split dev --out-dir "$(mktemp -d)"
ruff check app/policies app/engines
```

Máy kiểm tra cục bộ chạy 1.348 test đạt, 16 bỏ qua do thiếu PostgreSQL, Playwright, Tesseract hoặc cấu hình LLM live. Báo cáo ablation dùng thư mục tạm. Không ghi đè báo cáo chuẩn hay thay đổi dữ liệu dev và holdout.

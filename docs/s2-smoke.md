# Kiểm thử S2 ngày 20/12/2026

Ba lần khởi động với ba volume PostgreSQL 16 Alpine mới. Cùng image Compose
`sha256:5010aefc400f10351ba262517c8946fed287dd6cc16b811230ab19fa1a43ecba`.
Khởi chạy app bằng `python -m app serve --host 0.0.0.0 --port 8000` trong container,
không seed và không cấp khóa LLM. Mỗi lượt xác nhận Tesseract 5.5.0, health,
HTML và payment.js. Script `infrastructure/docker/smoke_s2.py` chạy qua stdin
bằng Python trong container app với `S2_DISPOSABLE=1`, chỉ trên DB thử trống.
Sau từng lượt dọn container, mạng và volume thử.

| Hồ sơ PDF tổng hợp | Kết quả cả 3 lượt | Lượt 1 (s) | Lượt 2 (s) | Lượt 3 (s) |
|---|---|---:|---:|---:|
| 1. Đủ chứng từ | READY | 1.08 | 1.07 | 1.21 |
| 2. Sai lệch | BLOCKED | 1.12 | 0.77 | 0.55 |
| 3. Đổi người thụ hưởng | BLOCKED | 1.09 | 0.63 | 0.83 |
| 4. Thiếu vận đơn | NOT_ASSESSED | 0.91 | 0.55 | 0.71 |

Đo từ tạo fixture và nạp lịch sử tổng hợp đến khi đọc ledger sau evaluate.
Case 4 còn quy tắc mở ở OBL-SHP. Bổ sung vận đơn và evaluate lại bằng V1.75
đều cho run mới READY. Thời gian trên chưa gồm bước bổ sung.
Case 1 bỏ qua điều tra. Case 2–4 chạy deterministic_fallback. Không gọi LLM,
chưa đo chi phí hoặc độ trễ live. Các ca dùng số hóa đơn riêng tránh RULE-036.

Bộ backend với PostgreSQL có 1132 test qua, 4 bỏ qua do thiếu Chromium đi kèm
Playwright, Tesseract trên host (2 test) và cấu hình live. Benchmark V1 dev
68 ca, 78 TP, 1708 TN, 0 FP, 0 FN. Chrome cài trên máy chạy riêng Case 1 qua
form upload, đánh giá V1.75, hiển thị 6 nghĩa vụ và mở trang duyệt. Sau điều chỉnh
quyền hiển thị và vị trí kiểm tra stale trong giao dịch, chạy lại Chrome và 46 test
liên quan thành công. Ba lượt Docker sử dụng image build trước hai điều chỉnh này.

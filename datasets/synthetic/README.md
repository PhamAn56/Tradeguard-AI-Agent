# datasets/synthetic — dữ liệu GIẢ LẬP

Mọi công ty, người, số tài khoản và chứng từ ở đây đều tự đặt. Không đặt chứng từ thật vào thư mục này.

| File / thư mục | Nội dung |
|---|---|
| `case1_clean.json`, `case2_mismatch.json`, `case2_mismatch_revised.json`, `case3_beneficiary_change.json` | 3 case demo dạng JSON (đã trích xuất sẵn) |
| `pdf/` | Bộ demo dạng PDF + 1 ảnh scan, dùng để upload trên UI |
| `master/t-harbourline.json` | Master data của tenant: tài khoản đã xác minh, PO approval register, điều khoản T/T |
| `make_fixtures.py`, `make_pdf_demo.py` | Script sinh lại các file trên |

Tập có nhãn dùng cho benchmark nằm ở `datasets/evaluation/v1/` (dev/holdout; holdout bị khóa bằng sha256 trong `MANIFEST.json`).

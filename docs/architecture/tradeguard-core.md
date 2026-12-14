# TradeGuard AI — bản MVP chạy end-to-end

TradeGuard AI kiểm tra chứng từ và tài khoản thụ hưởng **trước khi duyệt thanh toán T/T** (buyer Hong Kong ↔ supplier Việt Nam). Tài liệu này mô tả bản MVP trên nhánh `feature/core-end-to-end-mvp`: code nằm ở đâu, cách chạy, và những điểm **chưa đảm bảo**.

Toàn bộ dữ liệu trong repo là **dữ liệu giả lập** (tên công ty, số tài khoản, chứng từ đều tự đặt).

## Luồng xử lý

```
upload (C02) → đọc PDF/scan/Excel (D01) → ghép giao dịch + master data (D02)
  → agent F01: document_check | shipment_check | payment_check (E01–E03, chạy song song)
  → tổng hợp Ready / Needs review / Blocked (E04)
  → task + email soạn sẵn (F02) → người duyệt (F03) → upload bản sửa → chạy lại, approval cũ hết hiệu lực
B02/H02 kiểm thử cả chuỗi trên; H01 test an toàn.
```

## Code nằm ở đâu (theo ranh giới module trong AGENTS.md)

| Task | Nội dung | Đường dẫn |
|---|---|---|
| B01 | Data contract (bản tạm) | `apps/backend/app/schemas/transaction.py` |
| E01 | PO ↔ Invoice | `apps/backend/app/engines/matching/document_check.py` |
| E02 | PL ↔ B/L, đủ bộ chứng từ | `apps/backend/app/engines/verification/shipment_check.py` |
| E03 | Tài khoản thụ hưởng, điều khoản T/T | `apps/backend/app/engines/payment_risk/payment_check.py` |
| E04 | Tổng hợp, chốt trạng thái | `apps/backend/app/engines/risk_scoring/aggregate.py` |
| A04 | Rule catalog v1 (bản nháp) | `apps/backend/app/engines/rules.py`, `normalize.py`, `base.py` |
| F01 | Orchestration (state machine, allowlist, retry/timeout, trace, resume) | `apps/backend/app/agents/orchestrator/graph.py`, `agents/tools/registry.py` |
| F02 | Task + draft yêu cầu bổ sung | `apps/backend/app/agents/resolution_agent/resolution.py` |
| F03 | Duyệt / từ chối / yêu cầu sửa (bản tối thiểu) | `apps/backend/app/services/review.py` |
| D01 | Đọc PDF có text, OCR ảnh/PDF scan, Excel, phân loại, trích trường | `apps/backend/app/documents/extraction/extract.py` |
| D02 | Chuẩn hóa, ghép giao dịch, versioning, PO đã duyệt từ approval register | `apps/backend/app/documents/normalization/assemble.py` |
| C02 | Upload batch, job, chống trùng | `apps/backend/app/services/batch.py` |
| C01 | Lưu trữ SQLite hoặc PostgreSQL | `apps/backend/app/repositories/store.py` |
| API | REST + phục vụ UI | `apps/backend/app/api/v1/endpoints/web.py` |
| G01/G02 | UI tạm (HTML/JS, không cần build) | `apps/frontend/static/` |
| B02 | 102 bộ có nhãn, holdout khóa | `apps/backend/app/evaluation/synth.py`, `datasets/evaluation/v1/` |
| H02 | Benchmark JSON và qua chứng từ | `apps/backend/app/evaluation/benchmark.py`, `via_docs.py` |
| H01 | Test an toàn | `apps/backend/tests/smoke/test_safety.py` + các test khác |
| Demo | Chứng từ PDF giả lập, master data | `datasets/synthetic/` |
| Infra | Docker, compose, CI | `infrastructure/docker/`, `.github/workflows/backend-ci.yml` |

Hai chỗ lệch so với README gốc, team cần quyết định:
- **UI tạm là HTML/JS thuần**, không phải Next.js. Nó gọi đúng các endpoint `/api/...`, nên khi frontend Next.js xong thì chỉ cần thay thư mục này.
- **Chưa có tích hợp LLM** (`integrations/`, `agents/prompts/` vẫn trống). Mọi quyết định hiện là rule tất định.

## Chạy thử (Windows / Linux / macOS)

```bash
cd apps/backend
pip install -e ".[dev]"
python -m app serve --seed        # http://127.0.0.1:8000
```

OCR cho ảnh và PDF scan cần Tesseract: Windows cài từ [UB-Mannheim](https://github.com/UB-Mannheim/tesseract/wiki), Linux dùng `apt install tesseract-ocr`.

### Kịch bản demo bằng PDF

1. Nhập tên vào ô **Reviewer**. Bấm **Upload transaction** và chọn cả 5 PDF trong `datasets/synthetic/pdf/case2_mismatch/`. Kết quả: **Blocked**.
2. Bấm từng finding để thấy ô bị lệch được tô vàng. Bấm **Open original** để mở PDF gốc.
3. Ở mục **Resolution**, bấm Copy để lấy email soạn sẵn. Hệ thống không tự gửi.
4. Bấm **Request fix**, sau đó **Upload revision** và chọn 3 PDF trong `datasets/synthetic/pdf/case2_revision/`. Kết quả: v2 chuyển Ready, v1 thành Superseded.
5. Bấm **Approve for payment**.
6. Upload `datasets/synthetic/pdf/case3_beneficiary_change/` để xem case lừa đổi tài khoản (BEC): nút duyệt bị khóa, có checklist gọi xác minh.

### Docker + PostgreSQL

```bash
cp .env.example .env      # đổi POSTGRES_PASSWORD
docker compose -f infrastructure/docker/docker-compose.yml --env-file .env up --build
```

## Test và benchmark

```bash
cd apps/backend
pytest                                                    # 112 test; thêm 2 test PostgreSQL khi có TG_PG_URL
python -m app dataset                                     # tạo lại datasets/evaluation/v1
python -m app benchmark --split dev
python -m app benchmark --split holdout --via pdf         # render → đọc → trích → ghép → kiểm tra
```

Kết quả trên **holdout** (34 bộ giả lập, chạy một lần):

| Đường đi | N | Field accuracy | Status accuracy | Bỏ sót case Blocked | Bỏ sót im lặng |
|---|---|---|---|---|---|
| JSON (lõi rule) | 34 | — | 1.00 (precision/recall 1.00, FPR 0) | 0 | 0 |
| PDF có text | 33 | 1.00 (1807/1807) | 1.00 | 0 | 0 |
| Excel | 33 | 1.00 | 1.00 | 0 | 0 |
| Ảnh scan (OCR) | 33 | 0.987 | 0.58 | 0 | 0 |

## Chưa đảm bảo

1. **Benchmark 100% là trên dữ liệu giả lập do chính người viết rule tạo ra.** Con số này chỉ chứng minh code chạy đúng theo rule, chưa phải độ chính xác thực tế. Không đưa vào PPT như độ chính xác thật.
2. **Trích xuất đọc theo mẫu** ("Nhãn: giá trị" + bảng hàng). Layout lạ thì các trường bị trống và chuyển sang review tay. Chưa có LLM extractor.
3. **Ảnh scan:** chỉ 58% giao dịch ra đúng trạng thái, vì những gì đọc không chắc đều bị đẩy sang review. Cách này an toàn nhưng tốn công review.
4. **Schema (B01) và rule/ngưỡng (A04) là bản nháp**, chưa được xác nhận với doanh nghiệp thật.
5. **Docker/compose và CI workflow chưa chạy thử** (môi trường phát triển không có Docker). Code PostgreSQL thì đã test với PostgreSQL 16.
6. **Chưa có đăng nhập / phân quyền.** Tenant hiện lấy từ header `X-Tenant-Id`.
7. **F03 mới là bản tối thiểu:** chưa có hạn mức theo số tiền, chưa có người duyệt thứ hai.
8. **DB còn lưu số tài khoản đầy đủ** trong `state.payload`. API và report đều đã che, nhưng phần lưu trong DB chưa mã hóa.
9. **Upload xử lý đồng bộ**, chỉ đủ cho demo.
10. **Domain giả phát hiện bằng độ giống chuỗi**, chỉ là tín hiệu cảnh báo, không phải kết luận gian lận.

## Luật an toàn đã cài

- Không có LLM trong đường quyết định, nên chữ trong chứng từ không điều khiển được kết quả (có test prompt injection).
- Server chặn duyệt khi giao dịch BLOCKED hoặc đã superseded. NEEDS_REVIEW phải xác nhận từng finding kèm note; checklist gọi xác minh phải hoàn tất; finding critical không được waive.
- Approval gắn với `context_hash`, nên khi có chứng từ phiên bản mới thì approval cũ hết hiệu lực.
- PO chỉ được coi là đã duyệt khi approval register có đúng số PO và đúng revision. Tài khoản, điều khoản và nhà cung cấp đều lấy từ master data, không lấy từ chứng từ đang kiểm tra.
- Số tài khoản bị che trong API, report và trace.
- Upload kiểm tra loại file theo nội dung, giới hạn 10 MB / 30 trang, chặn macro và zip bomb. File gốc trả về kèm `nosniff` và CSP `sandbox`.
- Hệ thống không bao giờ tự gửi email hay chuyển tiền.

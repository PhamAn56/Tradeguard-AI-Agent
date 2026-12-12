# evaluation

Code benchmark nằm ở `apps/backend/app/evaluation/` để dùng chung schema với backend. Chạy từ `apps/backend`:

```bash
python -m app dataset                                   # sinh datasets/evaluation/v1 (dev + holdout khóa)
python -m app benchmark --split dev                     # lõi rule, từ JSON
python -m app benchmark --split dev --via pdf           # qua chứng từ: render → đọc → trích → ghép → kiểm tra
python -m app benchmark --split holdout --via png --out ../../evaluation/benchmarks/holdout_png.json
```

Chỉ số: precision / recall / FPR theo từng cơ hội rule, status accuracy, critical misses, silent misses, field accuracy, thời gian agent/case.
`datasets/evaluation/v1/paired_timing_template.csv` là mẫu đo thời gian thủ công so với dùng agent với người thật (H02/J01).

Lưu ý: dữ liệu hiện là giả lập, nên kết quả chỉ chứng minh code đúng theo rule, chưa phải độ chính xác thực tế.

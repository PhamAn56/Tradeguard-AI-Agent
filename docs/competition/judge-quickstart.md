# TradeGuard AI — Judge Quickstart Guide (`FINAL-G03`)

Run TradeGuard AI locally in under 2 minutes using Docker Compose (PostgreSQL 16 + Tesseract OCR + FastAPI Backend + Bilingual EN/VI UI).

## 1. Launch the Full Stack
```bash
git clone https://github.com/PhamAn56/Tradeguard-AI-Agent.git
cd Tradeguard-AI-Agent
cp .env.example .env
# Edit .env and set POSTGRES_PASSWORD (and optional ANTHROPIC_API_KEY for live Claude)
docker compose -f infrastructure/docker/docker-compose.yml --env-file .env up --build -d
```

Verify health:
```bash
curl -fsS http://localhost:8000/api/health
```

Open **`http://localhost:8000`** in your browser and click **`EN`** in the top-right corner for the English competition interface.

> **Honest Mode Indicator:** Without `ANTHROPIC_API_KEY`, the UI clearly displays `Deterministic fallback (rule scheduler)` (`V1.75`) on every investigation panel. With `ANTHROPIC_API_KEY` set, the UI displays `Live AI (Claude)`.

## 2. Four 5-Minute Walkthrough Cases
1. **Case 1 (Clean Payment):** Click Verify → all 6 obligations `PASSED`, Gate = `READY` (`0` LLM calls) → approve as `Finance Manager` / `CFO`.
2. **Case 2 (PO/Invoice Price Mismatch + Buyer Email):** Upload `datasets/synthetic/pdf/case2/` + `datasets/synthetic/eml/case2_mismatch/` → Gate = `BLOCKED` (`RULE-008`, `RULE-011`) → Agent inspects email, proposes `HumanConfirmedFact`, creates merchandiser task → upload approved PO revision to reach `READY`.
3. **Case 3 (Beneficiary Bank Change / BEC):** Gate = `BLOCKED` (`OBL-BEN` Critical, non-waivable) → Agent strips attacker links/phones and routes independent callback task using verified master phone only.
4. **Case 4 (Missing Bill of Lading):** Gate = `NOT_ASSESSED` (`OBL-SHP`) → upload B/L → old snapshot invalidated → re-verify → `READY`.

## 3. Verify Automated Safety & Benchmark Suites
```bash
cd apps/backend
pip install -e ".[dev]"
pytest -q
python3 -m app benchmark --split dev
```

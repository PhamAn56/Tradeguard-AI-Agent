# TradeGuard AI — Deployment & Operations Runbook (`REL-11`)

**Public URL Status:** `BLOCKED_BY_INFRASTRUCTURE` — no team-provisioned public server is attached to this environment; the application runs reproducibly via local Docker Compose (`http://localhost:8000`).

---

## 1. Local / Demo Clean-Environment Startup (Docker Compose)

```bash
# 1. Configure environment (never commit .env)
cp .env.example .env
# Edit .env: set POSTGRES_PASSWORD (and optional ANTHROPIC_API_KEY)

# 2. Build and start PostgreSQL 16 + TradeGuard AI backend/UI
docker compose -f infrastructure/docker/docker-compose.yml --env-file .env up --build -d

# 3. Verify healthchecks (both db and app must report 'healthy')
docker compose -f infrastructure/docker/docker-compose.yml ps
curl -fsS http://localhost:8000/api/health
```

## 2. Production / Authorized Server Configuration Checklist

Before exposing TradeGuard AI on an authorized public or staging server:
1. **Authentication Mode:** Set `TG_AUTH_MODE=strict` and configure `TG_AUTH_TOKENS_JSON` (server-side constant-time token map) — **never** expose `TG_AUTH_MODE=demo` on the public internet.
2. **HTTPS / TLS Termination:** Place behind a reverse proxy (Caddy/Nginx/Cloud Load Balancer) enforcing TLS 1.2+ and `Strict-Transport-Security`.
3. **Secrets Management:** Inject `POSTGRES_PASSWORD`, `TG_AUTH_TOKENS_JSON`, and `ANTHROPIC_API_KEY` via server secret manager / environment injection, never via Git.
4. **Data Boundary:** Keep `TG_SEED=1` ONLY for isolated synthetic demo environments; never upload real enterprise documents or bank accounts into a public demo instance.

## 3. Isolated Synthetic Demo Reset (Safe — Never Run Against Real Data)

```bash
# Only for isolated test/demo compose project (e.g., -p tg_demo):
docker compose -p tg_demo -f infrastructure/docker/docker-compose.yml down -v
docker compose -p tg_demo -f infrastructure/docker/docker-compose.yml up -d
```

## 4. PostgreSQL Backup, Restore & Rollback

```bash
# Backup (UTF-8 logical dump)
docker compose -f infrastructure/docker/docker-compose.yml exec -T db \
  pg_dump -U tradeguard -d tradeguard > backup_$(date +%Y%m%d_%H%M%S).sql

# Restore into target database
docker compose -f infrastructure/docker/docker-compose.yml exec -T db \
  psql -U tradeguard -d tradeguard < backup_YYYYMMDD_HHMMSS.sql

# Application rollback to previous known-good commit SHA
git checkout <previous-known-good-sha>
docker compose -f infrastructure/docker/docker-compose.yml up --build -d
```

## 5. Clean-Environment Verification Record
- **Docker Acceptance (`infrastructure/docker/smoke_s2.py`):** **3/3 identical clean passes** (PostgreSQL 16 Alpine + Tesseract 5.5.0 + FastAPI + static UI).
- **Healthchecks:** `db` (`pg_isready`) + `app` (`GET /api/health`) verified in `infrastructure/docker/docker-compose.yml`.

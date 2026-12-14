# TradeGuard AI

**Cross-border Transaction & Payment Risk Agent** — hệ thống AI Agent hỗ trợ doanh nghiệp xuất nhập khẩu giữa Việt Nam và Hong Kong kiểm tra chứng từ thương mại, phát hiện sai lệch và xác minh rủi ro trước khi phê duyệt thanh toán xuyên biên giới (Hong Kong AI Agents Challenge).

## Kiến trúc dự kiến

- **Monorepo** & **Modular Monolith** (không dùng Microservices / Kubernetes ở giai đoạn MVP).
- **Hybrid Agentic Architecture**: Kết hợp LLM (trích xuất, tổng hợp, đề xuất xử lý) với Deterministic Rule Engine (đối chiếu và kiểm tra rủi ro thanh toán).
- **Transaction-centric Data Model**, **Stateful Agent Workflow**, **Human-in-the-Loop**, **Evidence-based Decision Making**.

## Cấu trúc thư mục & trách nhiệm từng module

| Thư mục | Trách nhiệm chính | Nhóm phụ trách |
| :--- | :--- | :--- |
| `apps/frontend/` | Giao diện người dùng (Next.js, TypeScript, Tailwind CSS, shadcn/ui) cho quy trình rà soát và phê duyệt dựa trên bằng chứng. | Frontend |
| `apps/backend/app/api/` | Định nghĩa REST API endpoints, routing và request/response contracts (FastAPI). | Backend & Infra |
| `apps/backend/app/core/` | Cấu hình ứng dụng, kết nối DB/Redis/S3, bảo mật và logging. | Backend & Infra |
| `apps/backend/app/models/` | ORM models theo mô hình dữ liệu Transaction-centric (SQLAlchemy). | Data Engineering |
| `apps/backend/app/schemas/` | Shared data contracts (Pydantic) thống nhất giữa các module. | Core / Shared |
| `apps/backend/app/repositories/` | Lớp truy cập và lưu trữ dữ liệu (PostgreSQL / pgvector). | Data Engineering |
| `apps/backend/app/services/` | Điều phối nghiệp vụ ứng dụng giữa API, Repositories và Agents. | Backend & Infra |
| `apps/backend/app/documents/` | Đọc/parse (`parsers/`), trích xuất đa phương thức (`extraction/`) và chuẩn hóa (`normalization/`) chứng từ thương mại. | Document Intelligence |
| `apps/backend/app/agents/` | Điều phối trạng thái Agent (`orchestrator/`, `state/`), các agent chuyên trách (`document_agent/`, `payment_risk_agent/`, `resolution_agent/`), `tools/` và `prompts/`. | Agent Orchestration |
| `apps/backend/app/engines/` | Bộ quy tắc tất định: đối chiếu (`matching/`), xác minh chứng từ (`verification/`), rủi ro thanh toán (`payment_risk/`), tổng hợp điểm rủi ro (`risk_scoring/`). | Core Algorithm |
| `apps/backend/app/integrations/` | Tích hợp nhà cung cấp LLM (OpenAI / Gemini) và các dịch vụ ngoài. | Agent Orchestration |
| `apps/backend/migrations/` | Quản lý database schema migrations (Alembic). | Data Engineering |
| `apps/backend/tests/` | Unit tests (`unit/`) và smoke/integration tests (`smoke/`). | Evaluation & Testing |
| `datasets/` | Dữ liệu giả lập (`synthetic/`), nhãn chuẩn (`ground_truth/`) và tập đánh giá (`evaluation/`). | Data Engineering |
| `evaluation/` | Chỉ số đánh giá (`metrics/`), bộ benchmark (`benchmarks/`) và script chạy đánh giá (`scripts/`). | Evaluation & Testing |
| `docs/` | Tài liệu kiến trúc (`architecture/`), nghiệp vụ (`business/`) và đặc tả API (`api/`). | All |
| `infrastructure/` | Cấu hình Docker (`docker/`) và reverse proxy (`nginx/`). | Backend & Infra |
| `scripts/` | Các script tiện ích dùng chung cho phát triển và vận hành. | Backend & Infra |
| `.github/` | GitHub Actions workflows và templates cho Pull Request / Issue. | Backend & Infra |

## Chạy thử bản MVP

```bash
cd apps/backend
pip install -e ".[dev]"
python -m app serve --seed        # http://127.0.0.1:8000
```

Kịch bản demo, bản đồ code theo task và danh sách những điểm **chưa đảm bảo**: xem [docs/architecture/tradeguard-core.md](docs/architecture/tradeguard-core.md).

## Quy ước cộng tác

Xem [AGENTS.md](AGENTS.md) để nắm rõ ranh giới module, quy tắc nhánh Git (`main`, `develop`, `feature/*`, `fix/*`), Conventional Commits và các nguyên tắc bảo mật bắt buộc.

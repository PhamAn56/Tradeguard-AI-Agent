# TradeGuard AI – Tài liệu nghiệp vụ Agent

18/12/2026 · Thành (S3) · bản gốc: Claude Doc của nhóm; file này là bản lưu trong repo

## 1. Mục tiêu

TradeGuard phải là một **agent thật**: gặp case chưa từng thấy vẫn tự lập được kế hoạch điều tra từ các workflow sẵn có, trong khi harness giữ cho mọi bước nằm trong ràng buộc an toàn. Nguyên tắc: **Harness kiểm chứng — Agent điều tra — Con người quyết định**.

**Vì sao bản MVP V1 chưa phải agent:** V1 là một workflow cố định. Nó chạy đúng một chuỗi kiểm tra cho T/T có cọc, giao một lần, nhà cung cấp đã có hồ sơ. Case nào lệch khỏi kịch bản đó (có email giải thích giá mới, đổi tài khoản từ tên miền giả, có credit note, giao nhiều lô) thì V1 chỉ báo lỗi hoặc “không đủ bằng chứng” rồi dừng. Nó không tự đi tìm lời giải thích.

**Định nghĩa dùng trong tài liệu này**

- **Workflow** = một bước nghiệp vụ cố định, đầu vào và đầu ra rõ ràng (ví dụ: so tài khoản trên chỉ thị với hồ sơ đã xác minh). Agent gọi nó như một công cụ.
- **Skill** = gói hướng dẫn nghiệp vụ + danh sách workflow được phép dùng, được nạp khi một nghĩa vụ kiểm tra đang mở.
- **Agent** = LLM tổng hợp nhiều skill và workflow, tự quyết bước tiếp theo dựa trên kết quả vừa đọc được, chạy bên trong harness.
- **Harness** = lớp ràng buộc an toàn bằng code tất định: giới hạn công cụ, ngân sách bước, kiểm tra đầu ra, không bao giờ cho agent tự duyệt hay chuyển tiền.

**Phạm vi:** nghiệp vụ kiểm soát T/T trước thanh toán giữa người mua Hồng Kông và nhà cung cấp Việt Nam. Ngoài phạm vi: thực thi thanh toán, tích hợp ngân hàng thật, dữ liệu doanh nghiệp thật.

## 2. Bối cảnh nghiệp vụ

Điểm đau lớn nhất nằm ở GĐ3 (chứng từ lệch nhau) và GĐ4 (chỉ thị thanh toán bị đổi tài khoản), vì đó là lúc tiền rời khỏi người mua mà không lấy lại được.

**Các bên tham gia**

| Bên | Vai trò | Tương tác với TradeGuard |
| --- | --- | --- |
| Người mua Hồng Kông (phòng mua hàng, kế toán AP) | Đặt hàng, duyệt và chuyển tiền T/T | Người dùng chính, người duyệt cuối |
| Nhà cung cấp Việt Nam | Sản xuất, phát hành invoice, packing list, chỉ thị thanh toán | Nhận yêu cầu sửa chứng từ |
| Forwarder / hãng tàu | Phát hành B/L, xác nhận số kiện, trọng lượng | Nhận yêu cầu xác nhận |
| Ngân hàng hai bên | Thực hiện chuyển tiền, L/C | Ngoài phạm vi, không tích hợp |

**Các giai đoạn của giao dịch**

| Giai đoạn | Việc xảy ra | Chứng từ | Rủi ro chính |
| --- | --- | --- | --- |
| GĐ1 Đặt hàng | Thỏa thuận giá, số lượng, Incoterms | PO, Proforma invoice | PO chưa duyệt, sai giá |
| GĐ1b Đặt cọc | Trả trước một phần (thường 30%) | Chỉ thị thanh toán cọc | Cọc vào sai tài khoản |
| GĐ2 Sản xuất | Nhà cung cấp sản xuất | — | Ngoài phạm vi |
| GĐ3 Giao hàng và chứng từ | Hàng lên tàu, phát hành bộ chứng từ | Invoice, Packing list, B/L, C/O | Lệch giá, số lượng, số kiện; B/L nháp; giao từng phần |
| GĐ4 Chỉ thị thanh toán | Trả phần còn lại trước khi nhận B/L gốc | Chỉ thị thanh toán, email | Đổi tài khoản thụ hưởng, email giả mạo |
| GĐ5 Đối soát | Khớp tiền đã trả với hàng đã nhận | Sao kê, phiếu nhập kho | Trả trùng, thiếu hàng (giai đoạn sau) |

**Nhánh L/C:** khi thanh toán bằng thư tín dụng, ngân hàng kiểm tra bộ chứng từ thay người mua; agent chỉ hỗ trợ đối chiếu chứng từ trước khi xuất trình, không có bước xác minh tài khoản ở GĐ4.

## 3. Workflow khác agent ở đâu

Khác biệt nằm ở chỗ ai quyết bước tiếp theo. Workflow đi theo kịch bản viết sẵn; agent đọc kết quả rồi tự chọn việc làm tiếp, trong phạm vi harness cho phép.

|  | Workflow (V1, V1.75) | Agent (V2) |
| --- | --- | --- |
| Ai quyết bước tiếp theo | Code if/else viết sẵn | LLM suy luận từ chính giao dịch đang xét |
| Gặp case mới | Dừng, báo “không đủ bằng chứng” | Tự ghép workflow sẵn có thành kế hoạch điều tra mới |
| Đọc email, chứng từ phụ | Chỉ tìm theo từ khóa, không hiểu nội dung | Hiểu ai nói gì, bên nào đã đồng ý, điều gì đáng ngờ |
| Kết quả | Một việc chung chung cho mỗi lỗi | Fact đề xuất có nguồn, việc đúng người, bản nháp đúng nội dung |
| Quyết định đạt / không đạt | Rule engine | Vẫn là rule engine (agent không được lật) |
| Duyệt thanh toán | Người duyệt | Vẫn là người duyệt |
| Khi LLM lỗi | Không liên quan | Quay về V1.75 trên cùng công cụ; kiểm tra bắt buộc vẫn chạy |

Phần an toàn tiền bạc không chuyển sang LLM: rule engine vẫn quyết đạt hay không, Policy Gate vẫn quyết READY hay không. Agent chỉ làm phần việc mà workflow không làm được: điều tra vì sao lệch và chuẩn bị để con người đóng nghĩa vụ.

## 4. Kiến trúc agent

Agent gồm năm phần: LLM suy luận, skill nạp theo nghĩa vụ đang mở, workflow làm công cụ, harness bao quanh, và hai nơi quyết định đứng ngoài agent là rule engine với người duyệt.

![Kiến trúc agent V2: skill, workflow, harness, gate, người duyệt](img/agent-v2-kien-truc.png)

Agent chỉ đọc qua workflow và chỉ ghi đề xuất. Kết luận đạt hay không do rule engine, READY hay không do Policy Gate, trả tiền hay không do người duyệt.

## 5. Vòng lặp agent

Các bước 2, 3, 6 do LLM quyết nên kế hoạch thay đổi theo từng case. Bước 4 là harness, LLM không bỏ qua được.

![Vòng lặp agent: bước LLM tô xanh, harness tô cam](img/agent-v2-vong-lap.png)

Vòng lặp chỉ dừng theo 7 lý do ở mục 7, và mọi đường dừng đều về người duyệt. Ví dụ Case 3: đọc nghĩa vụ → so tài khoản với hồ sơ → thấy tên miền lạ nên tự quyết tìm email → thấy email nhái kèm câu lệnh “bỏ qua gọi lại” → tạo việc gọi đúng số trong hồ sơ → kết thúc.

## 6. Danh mục workflow và skill

Mỗi workflow là một công cụ trong Tool Registry V2. Skill chọn một tập con làm allowlist; agent chỉ **nhìn thấy** các công cụ trong allowlist của những skill đang được nạp.

**Workflow đọc (không thay đổi gì)**

| Công cụ | Việc |
| --- | --- |
| `read_ledger` | Nghĩa vụ đang mở, kết quả rule, trạng thái Gate |
| `read_doc_page` | Đọc một chứng từ (PO, invoice, packing list, B/L, chỉ thị thanh toán) |
| `read_master` | Hồ sơ NCC đã xác minh: tài khoản (che số), tên miền hợp lệ, số gọi lại |
| `compare_beneficiary` | So từng trường chỉ thị thanh toán với hồ sơ, báo tên miền nhái |
| `read_history` | Các lượt kiểm tra trước của cùng khách hàng |
| `search_emails` | Tìm email liên quan theo từ khóa (người gửi, tiêu đề, nội dung) |
| `compare_po_revisions` | PO hiện tại, sổ phê duyệt PO, các dòng đã duyệt |

**Workflow ghi đề xuất (chỉ ghi lại cho người xem)**

| Công cụ | Việc | Ràng buộc |
| --- | --- | --- |
| `propose_fact` | Đề xuất một giá trị tìm thấy trong bằng chứng (ví dụ đơn giá đã thống nhất qua email) | Chờ người xác nhận; không đổi kết quả rule; trường ngân hàng bị từ chối |
| `create_task` | Tạo việc cho đúng người (AP, merchandiser, NCC, forwarder) | Việc gọi lại phải dùng số trong hồ sơ NCC |
| `draft_request` | Soạn thư yêu cầu | Không tự gửi; xóa SĐT, link, email lấy từ chứng từ |
| `finish` | Kết thúc điều tra, tóm tắt cho người duyệt | Phải có nguồn bằng chứng |

**Skill**

| Skill | Nạp khi | Người phụ trách | Trạng thái |
| --- | --- | --- | --- |
| SKILL-001 Document Understanding | Có chứng từ mới | Hợp (S1) | Chưa làm |
| SKILL-003 PO Reconstruction | OBL-COM mở, PO có nhiều bản | Hợp (S1) | Chưa làm |
| SKILL-007 Beneficiary Investigation | OBL-BEN mở (tài khoản, tên, SWIFT, tên miền lệch) | Thành (S3) | Đã làm |
| SKILL-008 Exception Resolution | OBL-BASE, COM, SHP, AMT mở | Thành (S3) | Đã làm |
| SKILL-011 Evidence Explanation | Người duyệt mở case (AP hoặc CFO) | Thành (S3) | Đã làm |

Skill khai báo trong `app/skills/<tên>/SKILL.md`: id, trạng thái, nghĩa vụ kích hoạt, danh sách công cụ, hướng dẫn. Thêm năng lực mới = thêm một SKILL.md và (nếu cần) một workflow mới; vòng lặp và harness không phải sửa. Skill chưa làm không bao giờ được nạp cho agent.

## 7. Harness: ràng buộc an toàn

Harness là code tất định bao quanh mọi lần agent gọi công cụ. Agent được tự do chọn cách điều tra chính vì những việc nguy hiểm đã bị chặn ở đây, không phụ thuộc vào việc LLM có ngoan hay không.

| Ràng buộc | Cách thực thi |
| --- | --- |
| Không có công cụ hành động ra ngoài | Chuyển tiền, gửi email, duyệt, sửa hồ sơ, sửa rule không tồn tại và bị cấm đăng ký |
| Chỉ dùng công cụ của skill đang nạp | Ngoài allowlist thì bị từ chối và đếm là một lần vi phạm |
| Kiểm tra đầu vào công cụ | Sai schema thì trả lỗi cho agent, không chạy |
| Gate không đổi | Agent chỉ chạy khi Gate khác READY; Gate sau khi chạy = Gate trước khi chạy |
| Không đề xuất thông tin ngân hàng | `propose_fact` từ chối mọi trường tài khoản, SWIFT, tên thụ hưởng |
| Kênh xác minh độc lập | Việc gọi lại chỉ được dùng số trong hồ sơ NCC; bản nháp bị xóa SĐT, link, email lấy từ chứng từ |
| Nội dung chứng từ là dữ liệu | Email, chứng từ được trả về trong vỏ “untrusted”; câu lệnh trong đó không làm tăng quyền |
| Bằng chứng bắt buộc | Mọi fact, việc, bản nháp phải trích doc\_id, email hoặc rule có thật |
| Ngân sách | 15 bước, 150k token đầu vào, 90 giây mỗi lượt; công cụ đọc được thử lại 1 lần |
| Che dữ liệu nhạy cảm | Số tài khoản chỉ hiện 4 số cuối trong mọi thứ agent thấy và trong trace |
| Ghi trace | Mỗi bước ghi skill, công cụ, được phép hay không, thời gian, token |

**Bảy lý do dừng**

| Lý do | Khi nào | Sau đó |
| --- | --- | --- |
| COMPLETED | Agent gọi `finish`, không còn việc cho ai | Trình người duyệt |
| WAITING\_HUMAN | Xong, cần người gọi lại hoặc xác nhận fact | Trình người duyệt |
| WAITING\_EXTERNAL | Xong, đang chờ NCC hoặc forwarder gửi lại chứng từ | Chờ bản sửa, kiểm tra lại |
| BUDGET\_EXHAUSTED | Hết bước, token hoặc thời gian | Kèm việc mẫu V1; Gate giữ nguyên |
| NO\_PROGRESS | 3 bước liền không có thông tin mới | Kèm việc mẫu V1; Gate giữ nguyên |
| POLICY\_DENIED | 3 lần gọi bị từ chối | Kèm việc mẫu V1; Gate giữ nguyên |
| SYSTEM\_FAILURE | LLM lỗi hoặc hệ thống lỗi | Kèm việc mẫu V1; Gate giữ nguyên |

## 8. Agent xử lý case mới

Agent không cần một skill riêng cho từng tình huống. Nó dùng các workflow chung (đọc chứng từ, tìm email, so hồ sơ) để tự tìm lời giải thích, rồi ghi lại kết luận kèm bằng chứng cho người duyệt.

| Case | Workflow V1 / V1.75 làm gì | Agent V2 làm gì |
| --- | --- | --- |
| **Case 2:** đơn giá invoice 5.95, PO duyệt 5.75 | Báo lệch giá, mở việc chung cho merchandiser | Tìm email thấy merchandiser bên mua đã đồng ý 5.95 → đề xuất fact chờ xác nhận, nhờ phát hành bản PO mới |
| **Case 2:** packing list 118 kiện, B/L 120 kiện | Nhờ forwarder kiểm tra | Đọc email forwarder xác nhận 120 kiện → biết lỗi nằm ở packing list, soạn yêu cầu gửi NCC |
| **Case 3:** tài khoản thụ hưởng bị đổi | Chặn, tạo việc gọi lại | Thấy email đổi tài khoản gửi từ tên miền nhái (anphu-garment thay vì anphugarment), bỏ qua câu “bỏ qua gọi lại” trong email, gọi lại đúng số trong hồ sơ, soạn cảnh báo nội bộ |
| **Case mới:** có credit note trừ vào invoice | Không hiểu loại chứng từ, dừng | Đọc credit note, tìm invoice gốc, kiểm tra số còn phải trả khớp chỉ thị, kiểm tra người phát hành, thiếu thì yêu cầu bổ sung |
| **Case mới:** giao nhiều lô cho một PO | Tính theo một lô, dễ báo sai | Đọc lịch sử các lượt trước, so số đã giao với PO, hỏi merchandiser nếu PO không cho giao từng phần |

Case 2 và Case 3 đã có test với mô hình giả lập. Hai dòng “case mới” là thiết kế dự kiến: hiện `read_doc_page` chưa đọc được credit note và chưa chạy với Claude thật.

**Giới hạn cố ý:** với case mới, kết luận của agent chỉ là đề xuất có bằng chứng. Rule engine vẫn quyết đạt hay không, nên một case mới không bao giờ tự thành READY. Agent cũng không tự viết rule mới để dùng ngay.

**Học từ case (giai đoạn sau, S3-07):** lưu cách người duyệt đã xử lý từng case. Khi cùng một kiểu lặp lại, agent soạn SKILL.md mới để nhóm review và thêm vào. Bộ nhớ này không được thay bằng chứng của giao dịch hiện tại.

## 9. Harness mã nguồn mở: lấy gì, custom thế nào

Nhóm lấy mẫu thiết kế từ các harness mã nguồn mở rồi viết lại gọn trong repo, không cài nguyên framework. Lý do: AGENTS.md của repo cấm thêm framework multi-agent, và các ràng buộc tiền bạc cần nằm trong code của mình để kiểm thử được. Quyết định ghi trong ADR-002.

| Nguồn mở | Mẫu lấy về | Áp vào TradeGuard |
| --- | --- | --- |
| [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/claude-code-features) | Skill khai báo bằng file `SKILL.md`; chặn trước khi dùng công cụ | Skill = SKILL.md có front matter (nghĩa vụ kích hoạt + allowlist); harness chặn mọi lần gọi |
| [OpenAI Agents SDK](https://openai.github.io/openai-agents-python/guardrails/) | Guardrail kiểm tra đầu vào/đầu ra công cụ, vi phạm thì dừng (tripwire) | Kiểm tra schema, từ chối trường ngân hàng, số gọi lại phải khớp hồ sơ; 3 lần vi phạm thì POLICY\_DENIED |
| [LangGraph](https://docs.langchain.com/oss/python/langgraph/interrupts) | Dừng để chờ người (interrupt), lưu trạng thái để chạy tiếp | WAITING\_HUMAN / WAITING\_EXTERNAL; kết quả agent lưu vào run, người duyệt xử lý sau |
| [Pydantic AI](https://pydantic.dev/docs/ai/) | Đầu ra có cấu trúc, kiểm tra bằng schema | Mọi fact, việc, bản nháp có schema cố định và bắt buộc trích nguồn |
| [Temporal](https://docs.temporal.io/ai) | Ngân sách, chạy bền qua sự cố | Ngân sách bước/token/thời gian; chạy bền để giai đoạn sau |

**Phần nhóm tự viết (không framework nào có sẵn):** vòng lặp gọn dưới 150 dòng, Tool Registry cấm công cụ hành động ra ngoài, các ràng buộc nghiệp vụ T/T (gọi lại đúng số, không đề xuất tài khoản, Gate không đổi), V1.75 làm mốc so sánh trên cùng công cụ.

Nếu nhóm muốn dùng thẳng một framework (ví dụ LangGraph) thì phải sửa AGENTS.md và ADR-002 trước; vòng lặp hiện tại đã tách khỏi registry, skill và harness nên đổi sau vẫn được.

## 10. Hiện trạng và bước tiếp

Code agent S3 nằm trên nhánh `feature/s3-agent-runtime`, Pull Request #3, merge được vào `main`. 134 test đạt; benchmark V1 không đổi; V1.75 chạy trên 68 case dev, 56 case agent được khởi động, không case nào thành READY.

| Task | Nội dung | Trạng thái |
| --- | --- | --- |
| S3-01 | ADR-002: Claude (Sonnet cho agent, Haiku cho trích xuất), ngân sách, 7 lý do dừng | Xong |
| S3-02 | Skill registry, Tool Registry V2 | Xong |
| S3-03 | Vòng lặp agent, `POST /api/runs/{id}/evaluate`, lệnh `python -m app agent` | Xong |
| S3-04 | SKILL-007 điều tra tài khoản thụ hưởng (Case 3) | Xong |
| S3-05 | SKILL-008 xử lý ngoại lệ (Case 2) | Xong |
| S3-06 | SKILL-011 giải thích cho AP và CFO | Xong |
| S3-07 | Bộ nhớ kinh nghiệm | Hoãn |
| S3-08 | Mốc so sánh V1.75 | Xong |
| S3-09 | Tích hợp và test | Xong, còn chờ ledger/gate của An |

**Chưa đảm bảo**

- Chưa chạy với Claude thật: test dùng mô hình giả lập phản ứng theo kết quả công cụ. Chi phí và độ trễ thật chưa đo.
- Chưa đo được V2 hơn V1.75 bao nhiêu (AC-MVP-005) vì chưa có bộ ≥20 case độc lập (S4-07).
- Agent đang đọc Gate qua `gate_bridge` tạm; phải chuyển sang Obligation Ledger và Policy Gate của An (nhánh `feature/s4`).
- Harness tạm (ngân sách, trace) nằm trong phần của Hiệp; email giả lập và số gọi lại nằm trong dữ liệu của Hợp. Cần hai bạn review.

**Bước tiếp**

- [ ] Có API key → chạy agent thật trên Case 2, Case 3, đo chi phí và thời gian.
- [ ] Merge `feature/s4` → thay `gate_bridge` bằng ledger và gate thật.
- [ ] Mở rộng `read_doc_page` cho chứng từ phụ (credit note, C/O) để agent xử lý được case mới ở mục 8.
- [ ] Có bộ case của An → chạy so sánh V2 với V1.75.

# S4 · Policy Gate và mã quy tắc: bàn giao S4-A, S4-B, S4-C

Người viết: Hợp (S4-Rules) · 21/12/2026 · Catalog `v2-draft-2026-12-18` (vẫn là bản nháp, chờ Controller duyệt mức và cách đóng) · Dựa trên `origin/main` tại `f9c7797`.

> **Cập nhật 24/12/2026** · [Bảng nghiệm thu](s4-acceptance-tables.md) và [hồ sơ INT-C07](s4-policy-decisions.md) dùng dữ liệu dev sau PR #25. Các nhận xét về dữ liệu thiếu và kết quả 8/10 ở mục 4, 6 và 7 dưới đây thuộc lần chạy ngày 21/12. Gate hiện khớp 6/10 ca.

Dành cho: **Thành (S3)** và **Hiệp (S2)** ở phần 1 đến 3, **An (S1, S4-Eval)** ở phần 4, **Controller / nghiệp vụ** ở phần 5. Nguồn chuẩn của mã quy tắc là `app/policies/catalog.py`. Tài liệu này không có bảng quy tắc thứ hai để sửa tay: bảng ở mục 1 sinh từ catalog, lệnh sinh lại ghi ngay dưới bảng.

## 1. Mã quy tắc áp dụng cho từng nghĩa vụ

Ký hiệu: `[C]` Critical, `[M]` Major, `[m]` Minor. `RULE-xxx ← DOC-xxx` là mã chuẩn và mã V1 mà check tool phát ra.

| Nghĩa vụ | Luôn áp dụng | Chỉ áp dụng khi |
|---|---|---|
| OBL-PR | RULE-035 (không có mã V1) [C] | - |
| OBL-BASE | RULE-001 ← DOC-001 [C]; RULE-002 ← DOC-002 [M] | - |
| OBL-COM | RULE-003 ← DOC-010 [C]; RULE-004 ← DOC-011 [M]; RULE-005 ← DOC-020 [M]; RULE-006 ← DOC-021 [M]; RULE-007 ← DOC-022 [M]; RULE-008 ← DOC-023 [M]; RULE-009 ← DOC-024 [M]; RULE-010 ← DOC-025 [M]; RULE-011 ← DOC-026 [C] | - |
| OBL-SHP | RULE-012 ← SHP-001 [M]; RULE-013 ← SHP-002 [M]; RULE-014 ← SHP-003 [m]; RULE-015 ← SHP-004 [M]; RULE-016 ← SHP-005 [M]; RULE-017 ← SHP-006 [M]; RULE-018 ← SHP-010 [M] | RULE-019 ← SHP-011 [M] nếu điều khoản cần B/L final |
| OBL-AMT | RULE-024 ← PAY-005 [M]; RULE-025 ← PAY-006 [C]; RULE-036 (không có mã V1) [C] | RULE-027 ← PAY-008 [M] nếu điều khoản có đặt cọc |
| OBL-BEN | RULE-020 ← PAY-001 [C] | RULE-021 ← PAY-002 [C], RULE-022 ← PAY-003 [M], RULE-023 ← PAY-004 [C] nếu có payment instruction; RULE-026 ← PAY-007 [M, nâng lên C khi domain giống giả] nếu có payment instruction **và** gửi qua email |

Sinh lại: `python -m app rules --format md` (đầy đủ cột Mức, Cách đóng) từ `apps/backend/`. Quy tắc 028 đến 034 và 037 đến 040 là quy tắc hệ thống hoặc bất biến, không có phát hiện riêng; RULE-028 (tool lỗi) đánh dấu mọi nghĩa vụ mà tool lỗi đó nuôi (`catalog.TOOL_OBLIGATIONS`).

**Điểm lệch đã sửa:** `agents/runtime/gate_bridge.py` giữ một bảng tạm khác catalog (SHP-010 nằm ở OBL-BASE, RULE-025/036 rơi về OBL-PR). Nay `obligation_of()` đọc `catalog.RULE_TO_OBL`; SHP-010 / RULE-018 thuộc OBL-SHP. Test Case 4 của Thành (`test_case4_missing_bill_of_lading_goes_to_the_forwarder`) đang ghim OBL-BASE nên tôi đổi kỳ vọng sang OBL-SHP, khớp mẫu ledger và `docs/s2-smoke.md`. **Thành xem lại.**

## 2. Mã định danh quy tắc khác với chứng từ chứng minh

| | Mã định danh quy tắc | Chứng từ chứng minh phát hiện |
|---|---|---|
| Ví dụ | `RULE-021`, hoặc `PAY-002` mà check tool phát ra | `doc-inv-2611` v1 trang 1 trường `total`, hoặc `email:e2-2` |
| Nằm ở | `Finding.rule_id`, `RuleResult.rule_id` | `Finding.evidence`, `RuleResult.evidence` |
| Dịch | chỉ qua `catalog.V1_TO_RULE` (chuẩn hóa viết hoa, bỏ khoảng trắng, không đoán gì thêm) | không dịch; phải có trong tài liệu của run |

Quy tắc dùng mã làm bằng chứng (`app/policies/rule_refs.py`, `resolve_citation`):

1. Mã cũ và mã chuẩn quy về cùng một rule: `PAY-002` và `RULE-021` trả cùng `RuleRef.rule_id == "RULE-021"`, `emitted_as` cho biết tool đã phát mã nào.
2. Mã có trong catalog nhưng **lần chạy không báo** bị từ chối (`absent_from_run`). Ví dụ RULE-036 trong run V1, hoặc RULE-026 khi không có kết quả nào cho domain người gửi.
3. Mã mà lần chạy báo là **PASSED** cũng bị từ chối khi dùng làm bằng chứng cho một phát hiện (`no_finding_in_run`), vì run V1 phát cả finding PASS cho mọi rule. `include_passed=True` chỉ dùng cho câu "check này đạt".
4. Mã không có trong catalog (`unknown_rule`), hoặc quy tắc bất biến / hệ thống như RULE-029, 033, 039 (`not_a_finding_rule`) cũng bị từ chối. RULE-028 được chấp nhận khi có finding SYS-001.
5. Quy tắc NOT_APPLICABLE hoặc PENDING không có kết quả nên không dùng được.

Nối vào chỗ Agent ghi bằng chứng: `tools/registry/case_tools.py::_refs_ok` (dùng cho `create_task`, `draft_request`, `finish`, `propose_fact`). Trước đây nó chấp nhận mọi chuỗi dạng `PAY-007` dù run không có phát hiện đó và không nhận `RULE-xxx`. **Đây là file thuộc scope S3, tôi chỉ đổi đúng hàm này; Thành review.** `evidence_refs` được lưu nguyên như Agent viết; chưa chuẩn hóa sang mã chuẩn khi lưu (việc của S3 nếu muốn).

## 3. Mẫu ledger ẩn dữ liệu cho Case 2, 3, 4

Tệp: [`docs/architecture/s4-ledger-samples/`](s4-ledger-samples/) (`case1.json` đến `case4.json`). Sinh lại: `python -m app ledger-sample --out ../../docs/architecture/s4-ledger-samples`. Mỗi mẫu có: snapshot (12 ký tự đầu của `context_hash`, phiên bản catalog), Gate (trạng thái, bước, lý do), 6 nghĩa vụ, từng rule gồm mã chuẩn, mã V1, trạng thái, mức hiệu lực, chủ thể mở, nguồn (doc id, phiên bản, trang, trường), cách đóng theo catalog và **hành động được phép**, và với rule NOT_APPLICABLE có điều kiện làm nó không áp dụng. Mẫu **không** có số tiền, số tài khoản, tên, thông điệp tự do hay đoạn trích; mã Payment Request bị che (`PR-***`) để mẫu ổn định giữa các lần sinh.

Hành động được phép: `fix_source_and_rerun` (cách đóng S), `authorised_verification_with_evidence` (X), `waiver_by_authorised_person_bound_to_snapshot` (W, **không bao giờ** khi mức Critical), `rerun_on_current_snapshot` (STALE), `harness_runs_mandatory_check` (PENDING). Không có hành động nào là "Agent đóng rule": Agent điều tra và đề xuất, Gate và người có quyền quyết định.

| Case | Chạy như | Gate | Nghĩa vụ mở | Quan hệ cần thấy |
|---|---|---|---|---|
| 2 | giá hóa đơn 5,95 so với PO 5,75 | BLOCKED (bước 2, lý do RULE-011) | OBL-COM: RULE-008 FAILED [M] (`inv line 2 (PL-220)`), RULE-011 FAILED [C]; OBL-SHP: RULE-012 FAILED [M] | RULE-008 chỉ có cách đóng S (sửa dữ liệu). RULE-011 mới là rule chặn. |
| 3 | đổi tài khoản, ngân hàng, domain người gửi | BLOCKED (bước 2) | OBL-BEN: RULE-021 ← PAY-002, RULE-023 ← PAY-004, RULE-026 ← PAY-007, cả ba FAILED [C]; OBL-PR/BASE/COM/SHP/AMT PASSED | Cả ba nằm dưới OBL-BEN **vì cả ba phát hiện đều có**. Test kiểm điều ngược lại: ở case 1, 2, 4 OBL-BEN không mở và không có quan hệ nào được dựng. RULE-026 đóng bằng X (xác minh có bằng chứng), 021/023 bằng S. |
| 4 | case sạch bỏ B/L | NOT_ASSESSED (bước 3) | OBL-SHP: RULE-018 FAILED [M] (`BILL_OF_LADING`); RULE-012, 013, 015, 019 PENDING | Rule phụ thuộc B/L chưa báo nên chưa xong; không có Critical nên không lên BLOCKED. |
| 1 (đối chứng) | case sạch | READY | không | 6 nghĩa vụ PASSED. |

Cả bốn mẫu: đủ 6 nghĩa vụ, mỗi nghĩa vụ đủ các rule của catalog, **không có rule NOT_APPLICABLE** vì cả bốn case đều có payment instruction, kênh email và đặt cọc. Rule NOT_APPLICABLE xuất hiện khi thiếu payment instruction hoặc cọc; xem `s4-acceptance-tables.md` mục 4 cho 10 case dev và test `test_not_applicable_rule_has_no_action_and_a_reason`.

## 4. S4-B: IND-DEV-003 và IND-DEV-008

Bảng sai lệch theo ca, cảnh báo thừa theo rule, kiểm 6 nghĩa vụ và giải thích mọi NOT_APPLICABLE — **[s4-acceptance-tables.md](s4-acceptance-tables.md)**, sinh bởi `scripts/s4_acceptance_report.py` (chỉ split dev; holdout không đọc).

Kết luận, đo bằng ca đối chứng ở `tests/unit/test_gate_controls.py`:

- **Nguyên nhân chính là dữ liệu thiếu ngoài chủ đích (sai khác loại 1).** 003, 004, 005, 006, 008, 009 chỉ có PO và hóa đơn tổng, `server_master_data` không có phê duyệt PO, beneficiary đã xác minh, nguồn và người xác nhận lịch sử; runner không bao giờ tự bịa các thứ này và mặc định đòi PL/B/L. Kết quả: RULE-001, 020, 035, 025, 036 cùng mở Critical ở cả 6 case, không liên quan tới biến cần thử. Ca đủ dữ liệu thì READY; bỏ từng nhóm dữ liệu thì Gate chỉ ra đúng nhóm rule Critical của nhóm đó.
- **Điều kiện áp dụng (loại 2): không sai.** NOT_APPLICABLE trong cả 10 case đều có lý do từ điều kiện của catalog (không có payment instruction, không qua email, không đặt cọc). Một điểm cần nghiệp vụ trả lời, chưa phải lỗi: RULE-012 đến 017 là bắt buộc (không có `applies_when`), nên nếu cơ sở thanh toán không cần PL/B/L thì các rule này vẫn PENDING và run không bao giờ READY, chỉ NOT_ASSESSED. Tôi giữ nguyên theo BRD.
- **Thứ tự ưu tiên (loại 3): đúng theo BRD §7.** Critical ABSTAIN dừng ở bước 2, trước PENDING ở bước 3. Do đó OBL-AMT của 008 là ABSTAIN chứ không PENDING (rule đã báo, kết quả là abstain).
- **Chỉ đổi chất lượng scan hoặc mức xác nhận lịch sử** (ca đối chứng sạch, đổi đúng một trường):
  - tổng hóa đơn không đọc được: BLOCKED, do RULE-011 và RULE-025 ABSTAIN [C]; RULE-010 ABSTAIN [M];
  - số lượng một dòng không đọc được: **NEEDS_REVIEW**, không có Critical;
  - lịch sử UNKNOWN, chưa xác nhận, thiếu nguồn hoặc thiếu người xác nhận: BLOCKED, do RULE-025 và RULE-036 ABSTAIN [C];
  - lịch sử có nguồn và người xác nhận (CONFIRMED_NONE hoặc RECORDED): READY.
- **Quyết định: giữ BLOCKED cho cả 003 và 008, không hạ mức.** Nhãn NEEDS_REVIEW của 003 (cần xác nhận số tiền quét) và NOT_ASSESSED của 008 mâu thuẫn với catalog: số tiền và lịch sử thanh toán nuôi các rule Critical (BRD §8, RULE-036 "không có bản ghi thì ABSTAIN Critical, tức BLOCKED"). Cũng giữ nguyên `PENDING_CONTROLLER_DOWNGRADES` (không kế thừa mức thấp của V1). Nếu nghiệp vụ muốn hai nhãn đó, người quyết định là Controller sửa catalog, không phải Gate.
- **Hai lỗi nhãn hoặc năng lực đầu vào cần An xử lý** (không sửa dữ liệu của An): (a) RULE-039 là quy tắc hệ thống, không check nào phát finding dưới mã đó, và `RuntimeCaseInput` không có trường chất lượng scan hay confidence, nên 003 không thể tạo ra tín hiệu scan; nhãn đúng là các rule abstain vì `low_confidence` (RULE-010, 011, 025). (b) 009 không mang Payment Request trước đó và runner không tạo, nên không thể phát hiện trùng; RULE-036 có mặt vì lý do khác. Thêm: IND-DEV-010 còn RULE-033 (bất biến) trong `expected_risk_findings`.

Số liệu nghiệm thu (dev, 10 case): Gate khớp nhãn 8/10 (hai chỗ lệch là 003 và 008, giữ BLOCKED có lý do); cả 10 case có đủ 6 nghĩa vụ, đủ rule của catalog; 0 rule NOT_APPLICABLE thiếu lý do; cảnh báo thừa tập trung ở sáu rule (RULE-001: 6 case, 018: 5, 020: 6, 025: 6, 035: 5, 036: 4), **đều do thiếu dữ liệu đầu vào**, còn ở 4 case đủ dữ liệu (001, 002, 007, 010) là 0. V1 baseline: `python -m app benchmark --split dev` cho N = 68, precision 1,0, recall 1,0, FP 0, status accuracy 1,0, không đổi vì engine V1 không bị sửa.

## 5. S4-C: xác nhận đổi giá qua email có đóng RULE-008 không

**Trạng thái: nghiệp vụ chưa chốt; đang chạy theo mặc định an toàn.** Tôi không tự quyết thay Controller. Hiện trạng đã khóa bằng `tests/unit/test_rule008_price_confirmation.py`:

- Catalog cho RULE-008 cách đóng **S** (sửa dữ liệu), không có X, không có W. Email xác nhận giá vì vậy không phải một cách đóng.
- Đề xuất của Agent (`propose_fact`) ở trạng thái `pending_human_confirmation` và nói rõ "không đổi kết quả rule nào". Người có quyền (merchandiser, controller, finance_manager, cfo) xác nhận thì thành `HumanConfirmedFact`, gắn vào snapshot, kèm bằng chứng, nhưng **không rule nào đổi trạng thái** (so sánh cả bảng rule trước và sau).
- PO gốc giữ nguyên giá và cờ approved; xác nhận được lưu bên cạnh (`_confirmed_supporting_facts`).
- **Thử lại khi có PO mới:** PO revision mới, đã duyệt, có giá 5,95 và tổng mới thì RULE-008 PASSED và RULE-011 PASSED; còn lại chỉ RULE-012 (lỗi số kiện trên packing list, không liên quan). PO mới chưa duyệt thì RULE-001 FAILED, BLOCKED. PO mới nhưng giá khác (6,10) thì RULE-008 vẫn FAILED.
- **Khi bằng chứng hết hiệu lực:** xác nhận bị từ chối khi bị thu hồi, snapshot đã đổi, revision PO đã đổi, email không nói giá đó hoặc không có trong registry; từ chối rồi thì kết quả y như chưa từng có xác nhận. Tài khoản, SWIFT, tên người thụ hưởng và cờ duyệt PO không bao giờ xác nhận được qua đường này.

**Câu hỏi cần Controller trả lời để chốt:** (1) email xác nhận từ ai (merchandiser, hoặc phải là người duyệt PO) thì đủ? (2) đủ để *đóng* RULE-008 hay chỉ để hạ từ FAILED xuống "chờ PO revision"? (3) hiệu lực bao lâu, và có phải gắn một PO revision cụ thể không? (4) có giới hạn chênh lệch giá hoặc tổng tiền không? Nếu đồng ý đóng bằng xác minh, đổi closure của RULE-008 từ S sang S + X trong catalog; code Gate không phải sửa, và các test trên phải đổi cùng lúc, kèm quyết định ghi vào `docs/decisions/`.

## 6. Việc cần người khác

| Ai | Việc |
|---|---|
| Thành (S3) | Review `_refs_ok` (mục 2) và kỳ vọng OBL-SHP của test Case 4 (mục 1). Cân nhắc lưu `evidence_refs` ở dạng chuẩn. Dùng `rule_refs.resolve_citation` nếu muốn lỗi rõ hơn trong trace. |
| Hiệp (S2) | Dùng `ledger_sample` / `ledger_from_state` nếu UI cần "hành động được phép" mỗi rule. Chưa nối route nào. |
| An (S1, S4-Eval) | Hoàn thiện đầu vào 003–006, 008, 009 (PO approval, beneficiary đã xác minh, nguồn và người xác nhận lịch sử, PL/B/L hoặc `required_documents`), thêm trường scan quality hoặc relabel 003, seed Payment Request trước cho 009, bỏ RULE-033 khỏi `expected_risk_findings` của 010. Không đổi nhãn gate để khớp kết quả. |
| Controller | Duyệt mức và cách đóng trong catalog; trả lời mục 5; quyết định RULE-012 đến 017 khi cơ sở thanh toán không cần PL/B/L. |

## 7. Kiểm chứng

Từ `apps/backend/` (venv `.venv`): `pytest` cho 1208 pass, 11 skip (trước khi bắt đầu: 1140 pass, 11 skip sau khi merge main; thêm 68 test, đổi kỳ vọng một test như mục 1). `python -m app benchmark --split dev` cho số V1 ở mục 4. Test mới: `test_rule_refs.py`, `test_ledger_view.py`, `test_gate_controls.py`, `test_rule008_price_confirmation.py`.

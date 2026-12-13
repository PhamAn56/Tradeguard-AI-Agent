/* Vietnamese / English for the interface. Translates rendered text, so app.js stays untouched.
   Data (rule messages, document values, email drafts) is left as produced by the engine. */
(() => {
  "use strict";
  const KEY = "tg.lang";
  let lang = "vi";
  try { lang = localStorage.getItem(KEY) || "vi"; } catch { /* no storage */ }

  const EXACT = {
    // top bar, list
    "Pre-payment control for T/T": "Kiểm soát trước thanh toán T/T",
    "Reviewer": "Người duyệt",
    "Your name": "Tên của bạn",
    "Tenant (X-Tenant-Id)": "Tenant (X-Tenant-Id)",
    "Transactions": "Giao dịch",
    "Each T/T payment is checked against the approved PO, the shipping documents and the verified beneficiary before anyone approves it.":
      "Mỗi khoản thanh toán T/T được đối chiếu với PO đã duyệt, chứng từ vận chuyển và tài khoản thụ hưởng đã xác minh trước khi có người duyệt.",
    "Load demo cases": "Nạp dữ liệu demo",
    "Reset demo": "Làm lại demo",
    "Upload transaction": "Tải lên giao dịch",
    "Ready for approval": "Sẵn sàng duyệt",
    "Needs review": "Cần xem xét",
    "Blocked": "Bị chặn",
    "Drop a transaction's documents here": "Kéo thả chứng từ của một giao dịch vào đây",
    "PO, invoice, packing list, B/L and payment instruction as PDF, scan (PNG/JPG) or Excel, all at once. A prepared transaction JSON also works.":
      "PO, invoice, packing list, B/L và chỉ thị thanh toán dạng PDF, ảnh scan (PNG/JPG) hoặc Excel, chọn cùng lúc. File JSON giao dịch cũng được.",
    "Choose file": "Chọn file",
    "Three transactions are already loaded from the demo PDFs": "Đã nạp sẵn 3 giao dịch từ bộ PDF demo",
    "Each set of five PDFs (PO, invoice, packing list, B/L, payment instruction) was read and checked by the TradeGuard engine. Uploading your own files needs the local version.":
      "Mỗi bộ 5 PDF (PO, invoice, packing list, B/L, chỉ thị thanh toán) đã được engine TradeGuard đọc và kiểm tra. Muốn tải file của bạn thì dùng bản chạy trên máy.",
    "Transaction": "Giao dịch",
    "Supplier": "Nhà cung cấp",
    "Invoice": "Invoice",
    "Amount": "Số tiền",
    "Readiness": "Trạng thái",
    "Open findings": "Lỗi còn mở",
    "Review": "Duyệt",
    "Version": "Phiên bản",
    "Checked": "Kiểm tra lúc",
    "No transactions yet": "Chưa có giao dịch",
    "Upload a transaction file, or load the three demo cases: a clean shipment, a document mismatch and a changed bank account.":
      "Tải lên chứng từ, hoặc nạp 3 case demo: lô hàng sạch, chứng từ sai lệch và tài khoản bị đổi.",
    "Loading transactions…": "Đang tải giao dịch…",
    "Loading check…": "Đang tải kết quả kiểm tra…",
    // run statuses
    "Awaiting review": "Chờ duyệt",
    "Approved": "Đã duyệt",
    "Rejected": "Đã từ chối",
    "Fix requested": "Đã yêu cầu sửa",
    "Superseded": "Đã thay thế",
    "Failed": "Lỗi xử lý",
    // detail header
    "Report": "Báo cáo",
    "Upload revision": "Tải lên bản sửa",
    "Upload corrected documents": "Tải chứng từ đã sửa",
    "Approved PO": "PO đã duyệt",
    "Invoice total": "Tổng invoice",
    "Findings": "Kết quả kiểm tra",
    "Evidence": "Bằng chứng",
    "Select a finding to highlight its source": "Chọn một lỗi để tô sáng chỗ lấy dữ liệu",
    "No open findings.": "Không còn lỗi mở.",
    "Every evaluated rule passed.": "Mọi rule đã kiểm tra đều đạt.",
    "show all": "xem tất cả",
    "expected": "cần là",
    "found": "thực tế",
    "I have reviewed this finding": "Tôi đã xem xét lỗi này",
    "fail": "lỗi",
    "needs review": "cần xem",
    "pass": "đạt",
    "critical": "nghiêm trọng",
    "major": "lớn",
    "minor": "nhỏ",
    "info": "thông tin",
    // banners
    "This version was replaced by a newer upload.": "Phiên bản này đã bị thay bằng bản tải lên mới hơn.",
    "Review the": "Hãy duyệt",
    "latest version": "phiên bản mới nhất",
    ". Approvals on this version no longer apply.": ". Approval trên phiên bản này không còn hiệu lực.",
    "Valid for this exact set of document versions. Payment itself is executed outside TradeGuard.":
      "Chỉ có hiệu lực cho đúng bộ phiên bản chứng từ này. Việc chuyển tiền thực hiện ngoài TradeGuard.",
    "Approval is disabled. Resolve the issues, then upload the corrected documents as a revision.":
      "Không thể duyệt. Xử lý các lỗi rồi tải chứng từ đã sửa lên dưới dạng bản sửa.",
    "Acknowledge each one with a reason before approving, or request a fix.":
      "Xác nhận từng lỗi kèm lý do trước khi duyệt, hoặc yêu cầu sửa.",
    "Ready for human approval.": "Sẵn sàng để người duyệt.",
    "Re-checked after a revision.": "Đã kiểm tra lại sau khi có bản sửa.",
    // documents
    "PO": "PO",
    "Packing list": "Packing list",
    "B/L": "B/L",
    "Payment instr.": "Chỉ thị TT",
    "Purchase Order": "Đơn đặt hàng (PO)",
    "Commercial Invoice": "Hóa đơn thương mại",
    "Packing List": "Phiếu đóng gói",
    "Bill of Lading": "Vận đơn (B/L)",
    "Payment Instruction": "Chỉ thị thanh toán",
    "Read from": "Đọc từ",
    "original PDF opens in the local version": "mở PDF gốc ở bản chạy trên máy",
    "Open original": "Mở bản gốc",
    "Has open findings": "Có lỗi còn mở",
    "Low extraction confidence": "Độ tin cậy trích xuất thấp",
    "No documents in this transaction.": "Giao dịch này không có chứng từ.",
    "Description": "Mô tả",
    "Qty": "SL",
    "Unit": "ĐVT",
    "Unit price": "Đơn giá",
    "PO number": "Số PO",
    "Approved by": "Người duyệt",
    "Supplier id": "Mã nhà cung cấp",
    "Currency": "Tiền tệ",
    "Incoterms": "Incoterms",
    "Total": "Tổng",
    "Invoice number": "Số invoice",
    "PO refs": "PO tham chiếu",
    "Shipment ref": "Mã lô hàng",
    "Invoice ref": "Invoice tham chiếu",
    "Consignee": "Người nhận hàng",
    "Packages": "Số kiện",
    "Net weight (kg)": "Trọng lượng tịnh (kg)",
    "Gross weight (kg)": "Trọng lượng cả bì (kg)",
    "Bl number": "Số B/L",
    "Is draft": "Bản nháp",
    "Beneficiary name": "Tên người thụ hưởng",
    "Account number": "Số tài khoản",
    "Bank name": "Ngân hàng",
    "Swift": "SWIFT",
    "Channel": "Kênh gửi",
    "Sender email": "Email người gửi",
    "Yes": "Có",
    "No": "Không",
    // resolution
    "Resolution": "Xử lý",
    "Open": "Mở",
    "Requested": "Đã yêu cầu",
    "Resolved": "Đã xử lý",
    "Waived": "Chấp nhận bỏ qua",
    "Note (needed to waive)": "Ghi chú (bắt buộc khi bỏ qua)",
    "Task status": "Trạng thái việc",
    "To": "Gửi tới",
    "Subject": "Tiêu đề",
    "Copy": "Sao chép",
    "No external request needed: remaining tasks are internal.": "Không cần gửi yêu cầu ra ngoài: các việc còn lại là nội bộ.",
    // decision
    "Decision": "Quyết định",
    "Approval locked.": "Đã khóa duyệt.",
    "Critical issues cannot be approved away. Request a fix from the supplier, then upload the corrected documents.":
      "Lỗi nghiêm trọng không thể duyệt cho qua. Yêu cầu nhà cung cấp sửa, rồi tải chứng từ đã sửa lên.",
    "Note for the audit log": "Ghi chú lưu vết",
    "Why is this payment acceptable?": "Vì sao khoản thanh toán này chấp nhận được?",
    "What must the supplier correct?": "Nhà cung cấp cần sửa gì?",
    "Approve for payment": "Duyệt thanh toán",
    "Request fix": "Yêu cầu sửa",
    "Reject": "Từ chối",
    "Approving records a decision for this document version only. TradeGuard never sends money or emails.":
      "Duyệt chỉ ghi nhận quyết định cho đúng phiên bản chứng từ này. TradeGuard không bao giờ tự chuyển tiền hay gửi email.",
    "Complete the verification checklist": "Hoàn tất checklist xác minh",
    "Explain in the note why the findings are acceptable": "Ghi rõ trong ghi chú vì sao các lỗi chấp nhận được",
    "No review recorded.": "Chưa có lượt duyệt.",
    "Superseded versions cannot be reviewed.": "Không thể duyệt phiên bản đã bị thay thế.",
    // verification
    "Independent verification": "Xác minh độc lập",
    "No beneficiary issues. The payment goes to the verified account on file, so no callback is needed.":
      "Không có vấn đề về người thụ hưởng. Tiền chuyển vào tài khoản đã xác minh nên không cần gọi xác minh.",
    "Verified on file": "Đã xác minh trong hồ sơ",
    "No verified beneficiary for this supplier.": "Nhà cung cấp này chưa có tài khoản đã xác minh.",
    "Bank details could not be confirmed. Call the supplier through the channel on file before anything is paid.":
      "Chưa xác nhận được thông tin ngân hàng. Gọi nhà cung cấp qua kênh liên lạc có trong hồ sơ trước khi trả tiền.",
    "Do NOT use any phone number, email or link contained in the payment instruction or its email thread.":
      "KHÔNG dùng số điện thoại, email hay link nào có trong chỉ thị thanh toán hoặc chuỗi email đó.",
    "Call the supplier on the phone number stored in the verified supplier master.":
      "Gọi nhà cung cấp theo số điện thoại lưu trong hồ sơ nhà cung cấp đã xác minh.",
    "Ask the supplier to read back account number, beneficiary name and SWIFT; compare with the instruction.":
      "Đề nghị nhà cung cấp đọc lại số tài khoản, tên thụ hưởng và SWIFT; so với chỉ thị thanh toán.",
    "Record who called, who answered, date/time and result in the transaction log.":
      "Ghi lại ai gọi, ai nghe máy, ngày giờ và kết quả vào nhật ký giao dịch.",
    "If details changed: obtain written confirmation on supplier letterhead via the known channel.":
      "Nếu thông tin thay đổi: lấy xác nhận bằng văn bản có tiêu đề công ty qua kênh đã biết.",
    "Second approver (not the person who called) reviews the record before the master is updated.":
      "Người duyệt thứ hai (không phải người đã gọi) kiểm tra hồ sơ trước khi cập nhật dữ liệu gốc.",
    "Re-run TradeGuard checks after the master is updated; earlier approvals are void.":
      "Chạy lại kiểm tra sau khi cập nhật dữ liệu gốc; các approval trước đó bị hủy.",
    // history
    "Versions & audit": "Phiên bản & lưu vết",
    "(this)": "(bản này)",
    "open": "mở",
    // misc
    "Something went wrong": "Có lỗi xảy ra",
    "Back to transactions": "Về danh sách giao dịch",
    "Close": "Đóng",
    "Interactive demo": "Bản demo tương tác",
    "Results were computed by the TradeGuard engine on synthetic documents. Your review actions are simulated in this browser and reset when you reload.":
      "Kết quả do engine TradeGuard tính trên chứng từ giả lập. Thao tác duyệt chỉ mô phỏng trong trình duyệt này và sẽ mất khi tải lại trang.",
    "Readiness:": "Trạng thái:",
    "Run status:": "Trạng thái run:",
    "Open findings ": "Lỗi còn mở",
    "Review log": "Nhật ký duyệt",
    "Decision support only: no payment was made by this system.": "Chỉ hỗ trợ ra quyết định: hệ thống không thực hiện thanh toán nào.",
    "No open findings ": "Không còn lỗi mở",
    "No review yet.": "Chưa có lượt duyệt.",
    // toasts
    "Demo cases loaded.": "Đã nạp dữ liệu demo.",
    "Check complete.": "Đã kiểm tra xong.",
    "Same documents as an earlier check — showing that result.": "Chứng từ trùng lần kiểm tra trước — hiển thị kết quả đó.",
    "Draft copied. Review it before sending.": "Đã sao chép bản nháp. Đọc lại trước khi gửi.",
    "Copy not allowed by the browser; select the text instead.": "Trình duyệt không cho sao chép; hãy bôi đen để chép.",
    "Enter your name in the Reviewer field first.": "Nhập tên vào ô Người duyệt trước.",
    "Write the reason in the note field first, then choose Waived.": "Ghi lý do vào ô ghi chú trước, rồi mới chọn Chấp nhận bỏ qua.",
    "Approved.": "Đã duyệt.",
    "Rejected.": "Đã từ chối.",
    "Fix requested.": "Đã yêu cầu sửa.",
    "Reading the corrected invoice, B/L and payment instruction…": "Đang đọc invoice, B/L và chỉ thị thanh toán đã sửa…",
    // server rule messages for review actions
    "reviewer name is required": "Cần nhập tên người duyệt",
    "blocked: resolve critical findings and upload a revision first": "Đang bị chặn: xử lý lỗi nghiêm trọng và tải bản sửa trước",
    "a note explaining why open findings are acceptable is required": "Cần ghi chú giải thích vì sao các lỗi còn mở chấp nhận được",
    "complete the independent verification checklist first": "Cần hoàn tất checklist xác minh độc lập trước",
    "a note is required to reject or request a fix": "Cần ghi chú khi từ chối hoặc yêu cầu sửa",
    "a newer document version exists; review the latest run": "Đã có phiên bản chứng từ mới hơn; hãy duyệt bản mới nhất",
    "say who completed the step": "Cần ghi ai đã thực hiện bước này",
    "critical findings cannot be waived; fix them with a corrected document": "Không thể bỏ qua lỗi nghiêm trọng; phải sửa bằng chứng từ mới",
    "a reason is required to waive a finding": "Cần ghi lý do khi bỏ qua một lỗi",
    "say who is updating the task": "Cần ghi ai đang cập nhật việc này",
    "This online demo uses pre-computed checks of the demo PDFs. To upload your own files, run the app locally (python -m app serve).":
      "Bản demo online dùng kết quả tính sẵn của bộ PDF demo. Muốn tải file của bạn, hãy chạy app trên máy (python -m app serve).",
  };

  const S = (n, one, many) => (n === "1" ? one : many);
  const PATTERNS = [
    [/^Open \((\d+)\)$/, (m) => `Còn mở (${m[1]})`],
    [/^All checks \((\d+)\)$/, (m) => `Tất cả (${m[1]})`],
    [/^(\d+) passed or informational checks hidden ·$/, (m) => `${m[1]} rule đạt hoặc chỉ thông tin đang ẩn · `],
    [/^Payment blocked — (\d+) critical issues?\.$/, (m) => `Thanh toán bị chặn — ${m[1]} lỗi nghiêm trọng.`],
    [/^(\d+) findings? need a reviewer's decision\.$/, (m) => `${m[1]} lỗi cần người duyệt quyết định.`],
    [/^All (\d+) checks passed\.$/, (m) => `Đạt cả ${m[1]} rule.`],
    [/^Approved by (.+)$/, (m) => `Đã duyệt bởi ${m[1]}`],
    [/^Rejected by (.+)$/, (m) => `Bị từ chối bởi ${m[1]}`],
    [/^Fix requested by (.+)$/, (m) => `Yêu cầu sửa bởi ${m[1]}`],
    [/^Changed documents: (.+)\. All rules were run again on the new versions\.$/, (m) => `Chứng từ thay đổi: ${m[1]}. Toàn bộ rule đã chạy lại trên phiên bản mới.`],
    [/^Acknowledge (\d+) open findings?$/, (m) => `Xác nhận ${m[1]} lỗi còn mở`],
    [/^Version (\d+)( · approved)?$/, (m) => `Phiên bản ${m[1]}${m[2] ? " · đã duyệt" : ""}`],
    [/^Highlighting (.+)$/, (m) => `Đang tô sáng ${m[1]}`],
    [/^Done by (.+)$/, (m) => `Thực hiện bởi ${m[1]}`],
    [/^· PDF text$/, () => "· PDF có text"],
    [/^· scanned PDF \(OCR\)$/, () => "· PDF scan (OCR)"],
    [/^· image \(OCR\)$/, () => "· ảnh (OCR)"],
    [/^· Excel$/, () => "· Excel"],
    [/^(\d+) open · drafts are never sent automatically$/, (m) => `${m[1]} việc còn mở · bản nháp không bao giờ tự gửi`],
    [/^Agent trace \((\d+) steps\)$/, (m) => `Nhật ký agent (${m[1]} bước)`],
    [/^Run$/, () => "Run"],
    [/^· rules (.+)$/, (m) => `· rule ${m[1]}`],
    [/^Checking (.+)…$/, (m) => `Đang kiểm tra ${m[1]}…`],
    [/^Reading (\d+) documents?…$/, (m) => `Đang đọc ${m[1]} chứng từ…`],
    [/^(\d+) documents? read(.*)$/, (m) => `Đã đọc ${m[1]} chứng từ${m[2].replace(" not used: ", " không dùng: ").replace("same files as before", "trùng file lần trước")}`],
    [/^Task marked (.+)\.$/, (m) => `Đã chuyển việc sang: ${EXACT[m[1][0].toUpperCase() + m[1].slice(1)] || m[1]}.`],
    [/^acknowledge every open finding first: (.+)$/, (m) => `Cần xác nhận hết các lỗi còn mở: ${m[1]}`],
    [/^run is '?(\w+)'?(, not open for review)?$/, (m) => `Run đang ở trạng thái ${m[1]}, không thể thao tác`],
    [/^Pre-payment check — (.+)$/, (m) => `Kiểm tra trước thanh toán — ${m[1]}`],
  ];

  const SKIP = new Set(["SCRIPT", "STYLE", "CODE", "PRE", "TEXTAREA", "INPUT"]);
  const skipEl = (el) => !el || SKIP.has(el.tagName) || el.closest(".mono, .rule, .src, .exp, .act, .f-msg, .t-act, pre, .tenant, .lines td, .fld .v");
  const orig = new WeakMap();

  function tr(s) {
    const t = s.trim();
    if (!t) return null;
    if (Object.prototype.hasOwnProperty.call(EXACT, t)) return s.replace(t, EXACT[t]);
    for (const [re, fn] of PATTERNS) {
      const m = t.match(re);
      if (m) return s.replace(t, fn(m));
    }
    return null;
  }

  function doText(n) {
    if (skipEl(n.parentElement)) return;
    const cur = n.nodeValue;
    const known = orig.get(n);
    if (lang === "en") {
      if (known !== undefined && known.vi === cur) n.nodeValue = known.en;
      return;
    }
    if (known && known.vi === cur) return;
    const v = tr(cur);
    if (v !== null && v !== cur) {
      orig.set(n, { en: cur, vi: v });
      n.nodeValue = v;
    }
  }

  function doAttrs(el) {
    for (const a of ["placeholder", "title", "aria-label"]) {
      if (!el.hasAttribute || !el.hasAttribute(a)) continue;
      const k = `data-en-${a}`;
      if (!el.hasAttribute(k)) el.setAttribute(k, el.getAttribute(a));
      const en = el.getAttribute(k);
      const want = lang === "vi" ? (tr(en) || en) : en;
      if (el.getAttribute(a) !== want) el.setAttribute(a, want);
    }
    if (el.tagName === "OPTION" && !el.closest("[data-no-i18n]")) {
      if (!el.dataset.en) el.dataset.en = el.textContent;
      const want = lang === "vi" ? (tr(el.dataset.en) || el.dataset.en) : el.dataset.en;
      if (el.textContent !== want) el.textContent = want;
    }
  }

  function walk(root) {
    if (root.nodeType === 3) return doText(root);
    if (root.nodeType !== 1) return;
    doAttrs(root);
    const it = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    let n;
    while ((n = it.nextNode())) {
      if (n.nodeType === 3) doText(n);
      else doAttrs(n);
    }
  }

  let busy = false;
  const mo = new MutationObserver((muts) => {
    if (busy) return;
    busy = true;
    try {
      for (const m of muts) {
        if (m.type === "characterData") doText(m.target);
        else if (m.type === "attributes") doAttrs(m.target);
        else m.addedNodes.forEach(walk);
      }
    } finally { busy = false; }
  });

  function setLang(l) {
    lang = l;
    try { localStorage.setItem(KEY, l); } catch { /* no storage */ }
    document.documentElement.lang = l;
    window.TG_LOCALE = l === "vi" ? "vi-VN" : "en-GB";
    const b = document.getElementById("lang");
    if (b) b.textContent = l === "vi" ? "English" : "Tiếng Việt";
    busy = true;
    try { walk(document.body); } finally { busy = false; }
  }

  function start() {
    const bar = document.querySelector(".topbar-right");
    if (bar && !document.getElementById("lang")) {
      const b = document.createElement("button");
      b.id = "lang";
      b.className = "btn ghost";
      b.type = "button";
      b.onclick = () => { setLang(lang === "vi" ? "en" : "vi"); window.dispatchEvent(new HashChangeEvent("hashchange")); };
      bar.prepend(b);
    }
    mo.observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true,
      attributeFilter: ["placeholder", "title", "aria-label"] });
    setLang(lang);
  }
  window.TG_LOCALE = lang === "vi" ? "vi-VN" : "en-GB";
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();

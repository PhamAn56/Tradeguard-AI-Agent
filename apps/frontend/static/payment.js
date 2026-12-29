/* V2 review workspace. Decisions and capabilities come from the server. */
(() => {
  "use strict";

  const VERDICT_VI = {
    READY: "Đủ điều kiện thanh toán",
    BLOCKED: "Bị chặn — chưa thể thanh toán",
    NEEDS_REVIEW: "Cần kiểm tra bổ sung",
    NOT_ASSESSED: "Chưa kiểm tra",
    HOLD: "Tạm giữ",
    STOP: "Dừng xử lý",
    OK: "Đạt"
  };

  const STATUS_VI = {
    awaiting_review: "Chờ rà soát",
    awaiting_approval: "Chờ phê duyệt",
    pending: "Chờ duyệt",
    pending_second_approval: "Chờ duyệt cấp 2",
    approved: "Đã phê duyệt",
    rejected: "Đã từ chối",
    fix_requested: "Yêu cầu bổ sung",
    dispatched: "Đã chuyển thanh toán",
    superseded: "Bản cũ (đã thay thế)"
  };

  const OBLIGATION_VI = {
    "OBL-PR": "Yêu cầu thanh toán",
    "OBL-BASE": "Bộ chứng từ cơ bản",
    "OBL-COM": "Đối chiếu thương mại (PO / Hóa đơn / PL)",
    "OBL-SHP": "Chứng từ vận chuyển (B/L)",
    "OBL-AMT": "Số tiền & tiền tệ thanh toán",
    "OBL-BEN": "Tài khoản thụ hưởng"
  };

  const OBL_STATUS_VI = {
    PASSED: "Đạt",
    FAILED: "Chưa đạt",
    WAIVED: "Đã miễn trừ",
    PENDING: "Chưa kiểm tra",
    BLOCKED: "Bị chặn"
  };

  const STALE_VI = {
    verification_changed: "Kết quả xác minh đã thay đổi — cần kiểm tra lại",
    payment_history_changed: "Lịch sử thanh toán đã thay đổi",
    documents_changed: "Bộ chứng từ đã thay đổi",
    stale_snapshot: "Dữ liệu bản chụp đã cũ — cần xác minh lại"
  };

  const AGENT_MODE_VI = {
    deterministic_fallback: "Chế độ dự phòng (quy tắc xác định)",
    deterministic: "Quy tắc xác định (V1.75)",
    v1_75_rule_scheduler: "Bộ lập lịch quy tắc V1.75 (dự phòng)",
    v2: "Agent điều tra V2",
    live: "AI trực tiếp",
    injected: "Chế độ mô phỏng / dự phòng",
    WAITING_HUMAN: "Chờ nhân sự xử lý",
    WAITING_EXTERNAL: "Chờ phản hồi bên ngoài",
    COMPLETED: "Hoàn tất điều tra",
    NO_PROGRESS: "Dừng — không có tiến triển mới",
    SYSTEM_FAILURE: "Dừng — lỗi gọi mô hình AI",
    BUDGET_EXCEEDED: "Dừng — chạm giới hạn ngân sách",
    MAX_STEPS: "Dừng — chạm số bước tối đa"
  };

  const ROLE_VI = {
    AP: "Kế toán thanh toán (AP)",
    ap: "Kế toán thanh toán (AP)",
    FM: "Quản lý tài chính (FM)",
    finance_manager: "Quản lý tài chính (FM)",
    FD: "Giám đốc tài chính (FD)",
    CFO: "Giám đốc tài chính (CFO)",
    cfo: "Giám đốc tài chính (CFO)",
    controller: "Kiểm soát viên (Controller)",
    Controller: "Kiểm soát viên (Controller)",
    merchandiser: "Nhân viên kinh doanh / XNK",
    logistics: "Nhân viên XNK / Logistics",
    supplier: "Nhà cung cấp"
  };

  const DOC_VI = {
    po: "Đơn đặt hàng (PO)",
    invoice: "Hóa đơn thương mại (Invoice)",
    packing_list: "Phiếu đóng gói (Packing List)",
    bill_of_lading: "Vận đơn (B/L)",
    payment_instruction: "Chỉ thị thanh toán"
  };

  const BLOCK_REASON_VI = {
    blocked: "Hồ sơ đang bị chặn do có phát hiện nghiêm trọng",
    critical_finding_open: "Còn phát hiện nghiêm trọng chưa xử lý",
    open_findings: "Còn phát hiện mở cần xử lý hoặc miễn trừ",
    not_assessed: "Hồ sơ chưa được kiểm tra đầy đủ",
    not_ready: "Hồ sơ chưa đạt trạng thái đủ điều kiện thanh toán",
    needs_waiver: "Còn phát hiện mở cần Kiểm soát viên cấp miễn trừ hoặc bổ sung chứng từ",
    stale: "Dữ liệu đã cũ, cần xác minh lại trước khi duyệt",
    stale_context: "Bối cảnh xác minh đã thay đổi — cần kiểm tra lại trước khi duyệt",
    superseded: "Phiên bản hồ sơ đã cũ",
    already_decided: "Hồ sơ đã có quyết định cuối cùng",
    not_reviewable: "Hồ sơ không ở trạng thái có thể phê duyệt",
    role_not_allowed: "Vai trò hiện tại không có quyền phê duyệt",
    role_cannot_approve: "Vai trò hiện tại không có quyền phê duyệt thanh toán",
    role_cannot_step1: "Vai trò hiện tại không có quyền duyệt cấp 1",
    agent_forbidden: "Tác nhân AI không được phép phê duyệt — cần nhân sự thực hiện",
    limit_exceeded: "Số tiền vượt hạn mức duyệt của vai trò hiện tại",
    amount_limit_exceeded: "Số tiền vượt hạn mức duyệt một cấp của vai trò hiện tại",
    need_second_approver: "Cần CFO khác phê duyệt cấp 2",
    step2_role_required: "Cần vai trò CFO để phê duyệt cấp 2",
    maker_checker_same_actor: "Trùng người duyệt cấp 1 — cần một CFO khác duyệt cấp 2"
  };

  const EN_LABELS = {
    READY: "Ready for payment approval",
    BLOCKED: "Blocked — payment cannot proceed",
    NEEDS_REVIEW: "Needs human review",
    NOT_ASSESSED: "Not assessed",
    HOLD: "Hold",
    STOP: "Stop",
    OK: "Passed",
    awaiting_review: "Awaiting review",
    awaiting_approval: "Awaiting approval",
    pending: "Pending",
    pending_second_approval: "Pending 2nd-level approval",
    approved: "Approved",
    rejected: "Rejected",
    fix_requested: "Fix requested",
    dispatched: "Dispatched",
    superseded: "Superseded",
    "OBL-PR": "Payment Request Validity",
    "OBL-BASE": "Core Trade Documents",
    "OBL-COM": "Commercial Match (PO / Invoice / PL)",
    "OBL-SHP": "Shipment Evidence (Bill of Lading)",
    "OBL-AMT": "Payment Amount & History",
    "OBL-BEN": "Beneficiary Bank Verification",
    PASSED: "Passed",
    FAILED: "Failed",
    WAIVED: "Waived",
    PENDING: "Pending",
    verification_changed: "Verification changed — re-verification required",
    payment_history_changed: "Payment history changed",
    documents_changed: "Documents changed",
    stale_snapshot: "Snapshot is stale — re-verify before approval",
    deterministic_fallback: "Deterministic fallback (rule scheduler)",
    deterministic: "Deterministic rule scheduler (V1.75)",
    v1_75_rule_scheduler: "V1.75 Rule Scheduler (fallback)",
    v2: "V2 Investigation Agent",
    live: "Live AI (Claude)",
    injected: "Simulated / scripted mode",
    WAITING_HUMAN: "Waiting for human action",
    WAITING_EXTERNAL: "Waiting for external document",
    COMPLETED: "Investigation completed",
    NO_PROGRESS: "Stopped — no further progress",
    SYSTEM_FAILURE: "Stopped — provider failure",
    BUDGET_EXHAUSTED: "Stopped — budget exhausted",
    BUDGET_EXCEEDED: "Stopped — budget exceeded",
    MAX_STEPS: "Stopped — max steps reached",
    AP: "Accounts Payable (AP)",
    ap: "Accounts Payable (AP)",
    FM: "Finance Manager (FM)",
    finance_manager: "Finance Manager (FM)",
    FD: "Finance Director (FD)",
    CFO: "CFO",
    cfo: "CFO",
    controller: "Controller",
    Controller: "Controller",
    merchandiser: "Merchandiser / Trade Ops",
    logistics: "Logistics / Forwarder",
    supplier: "Supplier",
    po: "Purchase Order (PO)",
    invoice: "Commercial Invoice",
    packing_list: "Packing List",
    bill_of_lading: "Bill of Lading (B/L)",
    payment_instruction: "Payment Instruction",
    blocked: "Blocked due to critical finding",
    critical_finding_open: "Critical finding still open",
    open_findings: "Open findings require resolution or waiver",
    not_assessed: "Verification incomplete",
    not_ready: "Not ready for payment approval",
    needs_waiver: "Open findings require Controller waiver or corrected documents",
    stale: "Snapshot is stale — re-verify before approving",
    stale_context: "Verification context changed — re-verify before approving",
    already_decided: "Final decision already recorded",
    not_reviewable: "Run is not in a reviewable state",
    role_not_allowed: "Current role is not authorized to approve",
    role_cannot_approve: "Current role cannot approve payments",
    role_cannot_step1: "Current role cannot perform 1st-level approval",
    agent_forbidden: "AI Agent cannot approve payments — human required",
    limit_exceeded: "Amount exceeds approval limit for current role",
    amount_limit_exceeded: "Amount exceeds single-level approval limit",
    need_second_approver: "Requires a second distinct CFO approver",
    step2_role_required: "CFO role required for 2nd-level approval",
    maker_checker_same_actor: "Same actor as 1st approver — distinct CFO required"
  };

  const isEn = () => !!(window.NC_I18N && typeof window.NC_I18N.getLang === "function" && window.NC_I18N.getLang() === "en");

  const tr = (dict, code, fallback = "") => {
    if (code === null || code === undefined || code === "") return fallback || "—";
    const key = String(code);
    if (isEn()) {
      return EN_LABELS[key] || EN_LABELS[key.toUpperCase()] || EN_LABELS[key.toLowerCase()] || fallback || key;
    }
    return dict[key] || dict[key.toUpperCase()] || dict[key.toLowerCase()] || fallback || key;
  };

  const verdictBadgeClass = (v) => {
    const k = String(v || "").toUpperCase();
    if (k === "READY" || k === "OK" || k === "PASSED") return "badge-ok";
    if (k === "BLOCKED" || k === "STOP" || k === "FAILED") return "badge-bad";
    if (k === "NEEDS_REVIEW" || k === "HOLD" || k === "WAIVED") return "badge-warn";
    return "badge-neutral";
  };

  // Server-computed: the requested V2 agent did not run live. Template tasks alone do not make a run a fallback.
  const isFallbackMode = (agent) => agent?.fallback_used === true;

  // A PENDING rule never ran, so the ledger has no message for it: name those rules in one line, not as blanks.
  const openFindings = (o) => {
    const open = Array.isArray(o?.open) ? o.open : [];
    const notRun = open.filter((f) => !f.message && f.status === "PENDING").map((f) => f.rule_id);
    const rows = open.filter((f) => f.message || f.status !== "PENDING").map((f) => ({ ...f, message: f.message || f.rule_id }));
    if (notRun.length) {
      const ids = notRun.join(", ");
      rows.push({ message: isEn() ? `${notRun.length} check${notRun.length > 1 ? "s" : ""} not run yet: ${ids}` : `${notRun.length} kiểm tra chưa chạy được: ${ids}` });
    }
    return rows;
  };

  const collectBlockingReasons = (d, a) => {
    const items = [];
    const seen = new Set();
    const push = (label, code) => {
      const k = `${label}|${code || ""}`;
      if (!label || seen.has(k)) return;
      seen.add(k);
      items.push({ label, code });
    };

    (Array.isArray(d.stale) ? d.stale : []).forEach((s) => {
      push(tr(STALE_VI, s), s);
    });

    if (a && a.block_reason) {
      push(tr(BLOCK_REASON_VI, a.block_reason, a.block_detail || a.block_reason), a.block_reason);
    }
    if (a && a.block_detail && (!a.block_reason || a.block_detail !== a.block_reason)) {
      const translatedDetail = BLOCK_REASON_VI[a.block_detail] || a.block_detail;
      push(translatedDetail, "");
    }

    Object.entries(d.obligations || {}).forEach(([oid, o]) => {
      if (o && (o.status === "FAILED" || o.status === "BLOCKED")) {
        const openList = openFindings(o);
        if (openList.length) {
          openList.forEach((f) => {
            push(`${tr(OBLIGATION_VI, oid)}: ${f.message}`, f.rule_id || oid);
          });
        } else {
          push(`${tr(OBLIGATION_VI, oid)} chưa đạt`, oid);
        }
      }
    });

    return items;
  };

  const L = (vi, en) => (isEn() ? en : vi);

  const collectTasks = (d, agent) => {
    const rows = [];
    const agentTasks = Array.isArray(agent?.tasks) ? agent.tasks : [];
    const fallbackTasks = Array.isArray(agent?.template_fallback_tasks) ? agent.template_fallback_tasks : [];
    const agentIsRule = isFallbackMode(agent) || agent?.provider_mode === "deterministic";

    agentTasks.forEach((t) => {
      if (!t || typeof t !== "object") return;
      const refs = [];
      if (Array.isArray(t.evidence_refs)) refs.push(...t.evidence_refs);
      if (t.closes) refs.push(`${tr(OBLIGATION_VI, t.closes)} (${t.closes})`);
      if (t.rule_id) refs.push(t.rule_id);
      rows.push({
        title: t.title || t.action || t.message || t.description || L("Xử lý ngoại lệ", "Resolve exception"),
        owner: tr(ROLE_VI, t.owner_role || t.owner || t.assignee || "AP"),
        refs: [...new Set(refs.filter(Boolean))],
        sourceLabel: agentIsRule
          ? L("Agent đề xuất (quy tắc)", "Agent task (rule scheduler)")
          : L("Agent đề xuất", "Agent task"),
        sourceClass: agentIsRule ? "badge-warn" : "badge-brand"
      });
    });

    fallbackTasks.forEach((t) => {
      if (!t || typeof t !== "object") return;
      const refs = [];
      if (Array.isArray(t.evidence_refs)) refs.push(...t.evidence_refs);
      if (t.rule_id) refs.push(t.rule_id);
      if (t.subject) refs.push(t.subject);
      if (t.closes) refs.push(`${tr(OBLIGATION_VI, t.closes)} (${t.closes})`);
      const title = [t.action || t.title || t.message, t.detail].filter(Boolean).join(" — ") || L("Kiểm tra theo mẫu dự phòng", "Review fallback template");
      rows.push({
        title,
        owner: tr(ROLE_VI, t.owner || t.owner_role || t.assignee || "AP"),
        refs: [...new Set(refs.filter(Boolean))],
        sourceLabel: L("Mẫu dự phòng", "Template fallback"),
        sourceClass: "badge-warn"
      });
    });

    if (!rows.length) {
      Object.entries(d.obligations || {}).forEach(([oid, o]) => {
        if (!o || (o.status !== "FAILED" && o.status !== "BLOCKED")) return;
        const openList = openFindings(o);
        if (openList.length) {
          openList.forEach((f) => {
            rows.push({
              title: f.message || L(`Xử lý nghĩa vụ ${tr(OBLIGATION_VI, oid)}`, `Resolve obligation ${tr(OBLIGATION_VI, oid)}`),
              owner: oid === "OBL-BEN" ? tr(ROLE_VI, "controller") : tr(ROLE_VI, "AP"),
              refs: [f.rule_id, f.subject, `${tr(OBLIGATION_VI, oid)} (${oid})`].filter(Boolean),
              sourceLabel: L("Nghĩa vụ S4", "S4 Obligation"),
              sourceClass: "badge-neutral"
            });
          });
        } else {
          rows.push({
            title: L(`Hoàn tất nghĩa vụ ${tr(OBLIGATION_VI, oid)}`, `Complete obligation ${tr(OBLIGATION_VI, oid)}`),
            owner: tr(ROLE_VI, "AP"),
            refs: [`${tr(OBLIGATION_VI, oid)} (${oid})`],
            sourceLabel: L("Nghĩa vụ S4", "S4 Obligation"),
            sourceClass: "badge-neutral"
          });
        }
      });
    }

    return rows;
  };

  window.renderPayment = async function (root, id) {
    const { request, esc, toast, state, badgeAgentMode } = window.NC_API;
    const page = document.createElement("section");
    page.className = "payment-workspace";
    root.replaceChildren(page);
    const post = (url, json) => request(url, { method: "POST", json });
    const base = "/api/runs/" + encodeURIComponent(id);
    const button = (label, action, cls = "btn") =>
      `<button class="${cls}" type="button" data-action="${esc(action)}">${esc(label)}</button>`;
    const pretty = (obj) => `<pre>${esc(JSON.stringify(obj, null, 2))}</pre>`;
    const field = (name, label, value = "") =>
      `<label>${esc(label)}<input name="${esc(name)}" required value="${esc(value)}"></label>`;

    if (!id) {
      page.innerHTML = `
        <div class="pay-topbar">
          <a class="btn btn-sm btn-ghost" href="#/">← ${L("Danh sách giao dịch", "Transactions")}</a>
        </div>
        <h1>${L("Yêu cầu thanh toán V2", "Payment Request V2")}</h1>
        <form class="pay-form">
          <h2>${L("Thông tin hóa đơn", "Invoice Details")}</h2>
          <div class="pay-grid">
            ${field("supplier_id", L("Mã nhà cung cấp", "Supplier ID"))}
            ${field("invoice_ref", L("Số hóa đơn", "Invoice Number"))}
            ${field("amount", L("Số tiền", "Amount"))}
            ${field("currency", L("Tiền tệ", "Currency"), "USD")}
            ${field("due_basis", L("Điều kiện thanh toán", "Payment Basis"), "against_copy_bl")}
            <label>${L("Chứng từ và email liên quan (.eml)", "Trade Documents & Emails (.eml)")}<input type="file" name="files" multiple required></label>
          </div>
          <div class="pay-form-actions">
            <button class="btn btn-primary" type="submit">${L("Tạo yêu cầu và tải chứng từ", "Create Request & Upload Documents")}</button>
            <p class="pay-form-status" role="status"></p>
          </div>
        </form>`;
      let pr;
      page.querySelector("form").onsubmit = async (event) => {
        event.preventDefault();
        const form = event.currentTarget;
        const data = new FormData(form);
        const files = new FormData();
        data.getAll("files").forEach((f) => files.append("files", f));
        data.delete("files");
        form.querySelector("button").disabled = true;
        try {
          if (!pr) {
            pr = (await post("/api/payment-requests", Object.fromEntries(data))).payment_request;
            form.querySelectorAll("input:not([type=file])").forEach((el) => { el.readOnly = true; });
          }
          form.querySelector("p").textContent = L("Đang xử lý chứng từ…", "Processing documents…");
          const out = await request(
            "/api/payment-requests/" + encodeURIComponent(pr.id) + "/documents",
            { method: "POST", body: files }
          );
          location.hash = "#/payment/" + encodeURIComponent(out.run.run_id);
        } catch (e) {
          form.querySelector("p").textContent = e.message;
        } finally {
          form.querySelector("button").disabled = false;
        }
      };
      return;
    }

    page.innerHTML = `<article><p class="muted">${L("Đang tải kết quả kiểm tra thanh toán…", "Loading payment verification results…")}</p></article>`;
    try {
      const d = await request(base + "/ledger");
      const a = d.approval || {};
      const agent = d.agent || {};
      const confirmedFacts = Array.isArray(d.confirmed_facts) ? d.confirmed_facts : [];
      const missingDocs = Array.isArray(d.missing_documents) ? d.missing_documents : [];
      const staleList = Array.isArray(d.stale) ? d.stale : [];
      const factsList = Array.isArray(d.facts) ? d.facts : [];
      const waiversList = Array.isArray(d.waivers) ? d.waivers : [];
      const fallbackActive = isFallbackMode(agent);
      const liveFailed = agent.provider_mode === "live" && agent.stop_reason === "SYSTEM_FAILURE";
      const historyUnknown = d.payment_history_status === "UNKNOWN";
      const blockingReasons = collectBlockingReasons(d, a);
      const tasks = collectTasks(d, agent);
      const runHref = `#/run/${encodeURIComponent(id)}`;

      const readinessCode = String(d.readiness || "NOT_ASSESSED").toUpperCase();
      const readinessVi = tr(VERDICT_VI, readinessCode);
      const statusVi = tr(STATUS_VI, d.status);
      const variantLabel = agent.actual_variant ? tr(AGENT_MODE_VI, agent.actual_variant) : L("Chưa chạy", "Not run");
      const providerLabel = agent.provider_mode ? tr(AGENT_MODE_VI, agent.provider_mode) : L("Chưa chạy", "Not run");
      const stopLabel = agent.stop_reason ? tr(AGENT_MODE_VI, agent.stop_reason) : "—";

      // Contextual Next Action
      let nextHint = "";
      let nextPrimaryHtml = "";
      if (staleList.length > 0) {
        nextHint = L("Dữ liệu đã thay đổi so với lần kiểm tra trước. Cần xác minh lại trước khi tiếp tục.", "Context changed since last verification. Re-verify before proceeding.");
        nextPrimaryHtml = button(L("Xác minh lại ngay", "Re-verify Now"), "v2", "btn btn-primary");
      } else if (missingDocs.length > 0) {
        nextHint = L(`Còn thiếu ${missingDocs.length} chứng từ bắt buộc trong hồ sơ.`, `${missingDocs.length} mandatory document(s) missing from this dossier.`);
        nextPrimaryHtml = button(L("Bổ sung chứng từ", "Upload Missing Documents"), "jump-revision", "btn btn-primary");
      } else if (readinessCode === "NOT_ASSESSED") {
        nextHint = L("Chứng từ đã nhận nhưng chưa được kiểm tra đầy đủ.", "Documents received but verification is incomplete.");
        nextPrimaryHtml = button(L("Kiểm tra ngay", "Evaluate Now"), "v2", "btn btn-primary");
      } else if (historyUnknown) {
        nextHint = L("Chưa có lịch sử thanh toán của hóa đơn này. Kiểm soát viên (Controller) cần đối chiếu sổ và xác nhận.", "No payment history recorded for this invoice. Controller must verify ERP ledger and confirm.");
        nextPrimaryHtml = button(L("Xác nhận lịch sử thanh toán", "Confirm Payment History"), "jump-history", "btn btn-primary");
      } else if (readinessCode === "READY") {
        nextHint = L("Hồ sơ đã đạt mọi nghĩa vụ kiểm tra và sẵn sàng phê duyệt thanh toán.", "All mandatory obligations passed. Ready for authorized human approval.");
        nextPrimaryHtml = `<a class="btn btn-primary" href="${runHref}">${L("Phê duyệt thanh toán →", "Proceed to Approval →")}</a>`;
      } else if ((factsList.length > 0 && d.can_confirm) || (a.waivable_findings?.length > 0 && d.can_waive)) {
        nextHint = L("Có ngoại lệ hoặc dữ liệu tin cậy cần Controller xác nhận / cấp miễn trừ.", "Exceptions or proposed supporting facts require Controller confirmation or waiver.");
        nextPrimaryHtml = button(L("Xác nhận dữ liệu tin cậy", "Review Trusted Data"), "jump-exceptions", "btn btn-primary");
      } else {
        nextHint = L("Cần kiểm tra chứng từ gốc hoặc bổ sung bản cập nhật để gỡ chặn.", "Inspect source documents or upload a revised document set to resolve blocks.");
        nextPrimaryHtml = button(L("Bổ sung chứng từ", "Upload Revision"), "jump-revision", "btn btn-primary");
      }

      const fallbackNoticeHtml = fallbackActive
        ? `<div class="notice notice-warn pay-fallback-notice" role="status">
            <div class="notice-body">
              <span class="notice-title">
                ${liveFailed
                  ? L("Gọi AI không thành công — việc cần làm bên dưới lấy từ mẫu quy tắc. Kiểm tra API key và tên model rồi chạy lại.", "Live AI call failed — tasks below come from deterministic fallback templates. Check API key and model configuration.")
                  : L("Chế độ dự phòng — kết quả không phải từ Agent V2 trực tiếp", "Fallback Mode — output is NOT from live V2 LLM Agent")}
              </span>
              <span class="pay-fallback-desc">
                ${L("Nguồn chạy", "Provider")}: <b>${esc(providerLabel)}</b> · ${L("Phiên bản", "Variant")}: <b>${esc(variantLabel)}</b>${agent.note ? ` · ${esc(agent.note)}` : ""}
              </span>
            </div>
          </div>`
        : "";

      const blockingHtml = blockingReasons.length
        ? `<article class="pay-block-box">
            <h2>${L("Lý do đang chặn / cần lưu ý", "Blocking / Review Reasons")} (${blockingReasons.length})</h2>
            <ul class="pay-block-list">
              ${blockingReasons.map((item) => `
                <li>
                  <span>${esc(item.label)}</span>
                  ${item.code ? `<code class="pay-code">${esc(item.code)}</code>` : ""}
                </li>`).join("")}
            </ul>
          </article>`
        : "";

      const tasksHtml = `
        <article class="pay-tasks-section">
          <div class="pay-section-head">
            <h2>${L("Việc cần làm", "Actionable Tasks")} (${tasks.length})</h2>
            ${agent.template_fallback_tasks?.length ? `<span class="badge badge-warn">${L("Có mục từ mẫu dự phòng", "Includes template fallback")}</span>` : ""}
          </div>
          ${tasks.length
            ? `<div class="pay-task-list">
                ${tasks.map((t) => `
                  <div class="pay-task-item">
                    <div class="pay-task-top">
                      <span class="pay-task-title">${esc(t.title)}</span>
                      <span class="badge ${esc(t.sourceClass)}">${esc(t.sourceLabel)}</span>
                    </div>
                    <div class="pay-task-meta">
                      <span><b>${L("Người xử lý", "Owner")}:</b> ${esc(t.owner)}</span>
                      <span><b>${L("Bằng chứng / Tham chiếu", "Evidence / Refs")}:</b> ${t.refs.length ? t.refs.map((r) => `<code class="pay-code">${esc(r)}</code>`).join(" ") : `<span class="muted">${L("Chưa có tham chiếu", "No references")}</span>`}</span>
                    </div>
                  </div>`).join("")}
              </div>`
            : `<p class="muted">${L("Không có việc cần xử lý thêm.", "No further actions required.")}</p>`}
        </article>`;

      page.innerHTML = `
        <div class="pay-topbar">
          <a class="btn btn-sm btn-ghost" href="#/">← ${L("Danh sách giao dịch", "Transactions")}</a>
          <a class="btn btn-sm" href="${runHref}">${L("Xem chứng từ & phê duyệt →", "Documents & Approval →")}</a>
        </div>

        <h1>${L("Kiểm tra thanh toán V2", "Payment Verification V2")} ${badgeAgentMode(agent)}</h1>

        ${fallbackNoticeHtml}

        <article class="pay-summary-card">
          <div class="pay-grid pay-kpi-grid">
            <div class="pay-kpi">
              <span class="pay-kpi-label">${L("Kết quả kiểm tra", "Readiness Gate")}</span>
              <div class="pay-kpi-val">
                <span class="badge badge-dot ${verdictBadgeClass(readinessCode)}">${esc(readinessVi)}</span>
                <code class="pay-code">${esc(readinessCode)}</code>
              </div>
            </div>
            <div class="pay-kpi">
              <span class="pay-kpi-label">${L("Trạng thái phê duyệt", "Approval Status")}</span>
              <div class="pay-kpi-val">
                <strong>${esc(statusVi)}</strong>
                <code class="pay-code">${esc(d.status || "—")}</code>
              </div>
            </div>
            <div class="pay-kpi">
              <span class="pay-kpi-label">${L("Phiên bản dữ liệu", "Context Hash")}</span>
              <div class="pay-kpi-val">
                <strong class="mono">${esc(String(d.snapshot || "").slice(0, 12) || "—")}</strong>
              </div>
            </div>
            ${d.verification_snapshot_id
              ? `<div class="pay-kpi">
                  <span class="pay-kpi-label">${L("Bản chụp xác minh", "Verification Snapshot")}</span>
                  <div class="pay-kpi-val">
                    <strong class="mono" title="${esc(String(d.verification_snapshot_id))}">${esc(String(d.verification_snapshot_id).slice(0, 19))}</strong>
                  </div>
                </div>`
              : ""}
          </div>

          <div class="pay-next-action">
            <div class="pay-next-copy">
              <span class="pay-next-label">${L("Bước tiếp theo", "Next Step")}</span>
              <span>${esc(nextHint)}</span>
            </div>
            <div class="pay-next-buttons">
              ${nextPrimaryHtml}
              <a class="btn" href="${runHref}">${L("Xem chứng từ", "View Documents")}</a>
              ${button(L("Kiểm tra lại · V2", "Re-evaluate · V2"), "v2")}
              ${button(L("Kiểm tra · V1.75", "Evaluate · V1.75"), "v1_75")}
            </div>
          </div>
        </article>

        ${blockingHtml}

        ${tasksHtml}

        <details id="pay-revision-box" class="pay-revision-card">
          <summary>${L("Bổ sung chứng từ và kiểm tra lại", "Upload Document Revision & Re-verify")}${missingDocs.length ? L(` (thiếu ${missingDocs.length})`, ` (${missingDocs.length} missing)`) : ""}</summary>
          <div class="pay-revision-body">
            <p><b>${L("Chứng từ chưa có trong hồ sơ", "Missing documents")}:</b> ${missingDocs.length ? missingDocs.map((k) => esc(tr(DOC_VI, k))).join(", ") : L("Đầy đủ", "Complete")}</p>
            <label>${L("Tải lại đầy đủ chứng từ và email (.eml)", "Upload updated trade documents & emails (.eml)")}<input id="pay-revision" type="file" multiple></label>
            ${button(L("Gửi bản cập nhật", "Submit Revision"), "revision", "btn btn-primary")}
          </div>
        </details>

        <section class="pay-obligations-section">
          <h2>${L("Nghĩa vụ kiểm tra", "Six-Obligation Ledger")}</h2>
          <div class="pay-grid">
            ${Object.entries(d.obligations || {}).map(([key, o]) => `
              <article class="pay-obl-card">
                <div class="pay-obl-head">
                  <div>
                    <strong>${esc(tr(OBLIGATION_VI, key))}</strong>
                    <code class="pay-code">${esc(key)}</code>
                  </div>
                  <span class="badge ${verdictBadgeClass(o.status)}">${esc(tr(OBL_STATUS_VI, o.status))}</span>
                </div>
                ${openFindings(o).length
                  ? `<ul class="pay-obl-open">${openFindings(o).map((f) => `<li>${esc(f.message)}${f.subject ? ` · <span class="muted">${esc(f.subject)}</span>` : ""}</li>`).join("")}</ul>`
                  : `<p class="muted pay-obl-clean">${L("Không có điểm mở.", "No open findings.")}</p>`}
                <details>
                  <summary>${(o.rule_results || []).length} ${L("quy tắc và bằng chứng", "rules & evidence")}</summary>
                  ${(o.rule_results || []).map((r) => `
                    <details class="pay-rule-item">
                      <summary>${esc(r.rule_id)} · ${esc(tr(OBL_STATUS_VI, r.status))}</summary>
                      ${pretty(r)}
                    </details>`).join("")}
                </details>
              </article>`).join("")}
          </div>
        </section>

        <article class="pay-agent-card">
          <div class="pay-section-head">
            <h2>${L("Điều tra tự động", "Agent Investigation")}</h2>
            ${badgeAgentMode(agent)}
          </div>
          <div class="pay-agent-meta">
            <span><b>${L("Chế độ", "Variant")}:</b> ${esc(variantLabel)}</span>
            <span><b>${L("Nguồn chạy", "Provider Mode")}:</b> ${esc(providerLabel)}</span>
            <span><b>${L("Trạng thái dừng", "Stop Reason")}:</b> ${esc(stopLabel)}</span>
          </div>
          <details>
            <summary>${L("Kỹ năng, công cụ và ngân sách (JSON)", "Skills, Tool Trace & Budget (JSON)")}</summary>
            ${pretty(agent)}
          </details>
        </article>

        ${historyUnknown ? `
        <article id="pay-history">
          <h2>${L("Lịch sử thanh toán", "Payment History Confirmation")}</h2>
          <p>${L("Hệ thống chưa biết hóa đơn này đã được trả lần nào chưa, nên không thể kết luận đủ điều kiện.", "Payment history is UNKNOWN for this invoice; READY cannot be granted until verified.")}</p>
          ${d.can_confirm
            ? `<label>${L("Nguồn đã đối chiếu", "Verified Ledger Source")}<input id="pay-history-source" placeholder="${L("VD: sổ công nợ ERP xuất ngày 23/12", "e.g. ERP AP Ledger export 2026-12-23")}"></label>
               ${button(L("Xác nhận chưa thanh toán lần nào", "Confirm No Prior Payments"), "history", "btn btn-primary")}`
            : `<p class="muted">${L("Chỉ Kiểm soát viên (Controller) mới được xác nhận.", "Only a Controller can confirm payment history.")}</p>`}
        </article>` : ""}

        <article id="pay-exceptions">
          <h2>${L("Xử lý ngoại lệ & Dữ liệu tin cậy", "Exception Resolution & Trusted Data")}</h2>
          ${d.can_confirm || d.can_waive
            ? `<div class="pay-grid"><label>${L("Lý do", "Reason")}<input id="pay-reason" placeholder="${L("Nhập lý do xác minh / miễn trừ...", "Enter verification / waiver reason...")}"></label><label>${L("Tham chiếu bằng chứng", "Evidence Reference")}<input id="pay-ref" placeholder="${L("VD: email:77 hoặc mã cuộc gọi...", "e.g. email:e2-1 or callback log ID...")}"></label></div>`
            : `<p class="muted">${L("Chỉ Kiểm soát viên (Controller) mới được xác nhận dữ liệu tin cậy hoặc cấp miễn trừ.", "Only a Controller can confirm trusted facts or grant non-critical waivers.")}</p>`}
          ${factsList.map((f, i) => `
            <div class="pay-fact-row">
              <span><b>${esc(f.field)}</b>: ${esc(f.value)} · <code class="pay-code">${esc(f.source_ref)}</code></span>
              ${d.can_confirm ? button(L("Xác nhận", "Confirm"), "fact-" + i, "btn btn-sm btn-primary") : ""}
            </div>`).join("")}
          ${confirmedFacts.length
            ? `<h3>${L("Dữ liệu đã xác nhận", "Confirmed Supporting Facts")} (${confirmedFacts.length})</h3>
              <ul class="confirmed-facts">${confirmedFacts.map((cf) => `<li><b>${esc(cf.field)}</b>${cf.subject ? ` (${esc(cf.subject)})` : ""}: ${esc(cf.proposed_value ?? cf.value ?? "")} · ${esc(cf.source_ref || "")}${cf.confirmed_by ? ` · ${esc(cf.confirmed_by)}${cf.confirmed_role ? ` (${esc(tr(ROLE_VI, cf.confirmed_role))})` : ""}` : ""}</li>`).join("")}</ul>`
            : ""}
          <div class="pay-waiver-actions">
            ${d.can_waive ? (a.waivable_findings || []).map((k, i) => button(L("Cấp miễn trừ ", "Grant Waiver ") + k, "grant-" + i)).join("") : ""}
            ${waiversList.map((w, i) => d.can_waive ? button(L("Thu hồi miễn trừ ", "Revoke Waiver ") + w.finding_key, "revoke-" + i) : `<span class="badge badge-warn">${esc(w.finding_key)}</span>`).join("")}
          </div>
        </article>

        <details class="pay-tech-details">
          <summary>${L("Dữ liệu kỹ thuật (JSON)", "Technical Ledger Payload (JSON)")}</summary>
          ${pretty(d)}
        </details>`;

      page.onclick = async (event) => {
        const btn = event.target.closest("[data-action]");
        const action = btn ? btn.dataset.action : null;
        if (!action || page.inert) return;
        if (action === "jump-revision") {
          const box = page.querySelector("#pay-revision-box");
          if (box) {
            box.open = true;
            box.scrollIntoView({ behavior: "smooth", block: "center" });
          }
          return;
        }
        if (action === "jump-exceptions" || action === "jump-history") {
          const box = page.querySelector(action === "jump-history" ? "#pay-history" : "#pay-exceptions");
          if (box) box.scrollIntoView({ behavior: "smooth", block: "center" });
          return;
        }

        const [kind, i] = action.split("-");
        const body = { reviewer: state.reviewer, reason: page.querySelector("#pay-reason")?.value };
        page.inert = true;
        try {
          if (kind === "revision") {
            if (!d.payment_request_id) {
              throw new Error(L("Hồ sơ này chưa gắn với Yêu cầu thanh toán V2", "This run is not linked to a V2 Payment Request"));
            }
            const files = page.querySelector("#pay-revision").files;
            if (!files.length) throw new Error(L("Chọn bộ chứng từ trước khi gửi", "Select document files before submitting"));
            const data = new FormData();
            for (const file of files) data.append("files", file);
            const out = await request(
              "/api/payment-requests/" + encodeURIComponent(d.payment_request_id) + "/documents",
              { method: "POST", body: data }
            );
            const next = encodeURIComponent(out.run.run_id);
            await post("/api/runs/" + next + "/evaluate", { variant: "v1_75" });
            if (next !== id) {
              location.hash = "#/payment/" + next;
              return;
            }
          } else if (kind === "grant") {
            await post(base + "/waivers", {
              ...body,
              finding_key: a.waivable_findings[i],
              evidence_ref: page.querySelector("#pay-ref")?.value
            });
          } else if (kind === "revoke") {
            await post(base + "/waivers/" + waiversList[i].seq + "/revoke", body);
          } else if (kind === "history") {
            await post(base + "/payment-history/confirm-none", {
              reviewer: state.reviewer,
              source: page.querySelector("#pay-history-source").value
            });
            await post(base + "/evaluate", { variant: "v2" });
          } else if (kind === "fact") {
            await post(base + "/confirm-trusted-data", {
              ...body,
              key: factsList[i].key,
              fact_id: factsList[i].fact_id
            });
          } else {
            await post(base + "/evaluate", { variant: kind });
          }
          if (page.isConnected) await window.renderPayment(root, id);
        } catch (e) {
          toast(e.message, true);
        } finally {
          page.inert = false;
        }
      };
    } catch (e) {
      const runHref = `#/run/${encodeURIComponent(id)}`;
      const isNotFound = e && e.status === 404;
      page.innerHTML = `
        <div class="pay-topbar">
          <a class="btn btn-sm btn-ghost" href="#/">← ${L("Danh sách giao dịch", "Transactions")}</a>
          <a class="btn btn-sm btn-primary" href="${runHref}">${L("Xem chứng từ →", "View Documents →")}</a>
        </div>
        <article>
          <div class="notice notice-bad" role="status">
            <div class="notice-body">
              <span class="notice-title">${isNotFound ? L("Hồ sơ này là luồng V1 cũ (không có sổ kiểm tra V2)", "Legacy V1 run (no V2 obligation ledger)") : L("Không tải được dữ liệu thanh toán V2", "Failed to load V2 payment ledger")}</span>
              <span>${esc(e.message)}</span>
            </div>
            <a class="btn btn-sm btn-primary" href="${runHref}">${L("Mở màn hình chứng từ →", "Open Documents View →")}</a>
          </div>
        </article>`;
    }
  };
})();

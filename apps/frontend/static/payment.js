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
        const openList = Array.isArray(o.open) ? o.open : [];
        if (openList.length) {
          openList.forEach((f) => {
            const msg = f.message || f.rule_id || tr(OBLIGATION_VI, oid);
            push(`${tr(OBLIGATION_VI, oid)}: ${msg}`, f.rule_id || oid);
          });
        } else {
          push(`${tr(OBLIGATION_VI, oid)} chưa đạt`, oid);
        }
      }
    });

    return items;
  };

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
        title: t.title || t.action || t.message || t.description || "Xử lý ngoại lệ",
        owner: tr(ROLE_VI, t.owner_role || t.owner || t.assignee || "AP"),
        refs: [...new Set(refs.filter(Boolean))],
        sourceLabel: agentIsRule ? "Agent đề xuất (quy tắc)" : "Agent đề xuất",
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
      const title = [t.action || t.title || t.message, t.detail].filter(Boolean).join(" — ") || "Kiểm tra theo mẫu dự phòng";
      rows.push({
        title,
        owner: tr(ROLE_VI, t.owner || t.owner_role || t.assignee || "AP"),
        refs: [...new Set(refs.filter(Boolean))],
        sourceLabel: "Mẫu dự phòng",
        sourceClass: "badge-warn"
      });
    });

    if (!rows.length) {
      Object.entries(d.obligations || {}).forEach(([oid, o]) => {
        if (!o || (o.status !== "FAILED" && o.status !== "BLOCKED")) return;
        const openList = Array.isArray(o.open) ? o.open : [];
        if (openList.length) {
          openList.forEach((f) => {
            rows.push({
              title: f.message || `Xử lý nghĩa vụ ${tr(OBLIGATION_VI, oid)}`,
              owner: oid === "OBL-BEN" ? tr(ROLE_VI, "controller") : tr(ROLE_VI, "AP"),
              refs: [f.rule_id, f.subject, `${tr(OBLIGATION_VI, oid)} (${oid})`].filter(Boolean),
              sourceLabel: "Nghĩa vụ S4",
              sourceClass: "badge-neutral"
            });
          });
        } else {
          rows.push({
            title: `Hoàn tất nghĩa vụ ${tr(OBLIGATION_VI, oid)}`,
            owner: tr(ROLE_VI, "AP"),
            refs: [`${tr(OBLIGATION_VI, oid)} (${oid})`],
            sourceLabel: "Nghĩa vụ S4",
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
          <a class="btn btn-sm btn-ghost" href="#/">← Danh sách giao dịch</a>
        </div>
        <h1>Yêu cầu thanh toán V2</h1>
        <form class="pay-form">
          <h2>Thông tin hóa đơn</h2>
          <div class="pay-grid">
            ${field("supplier_id", "Mã nhà cung cấp")}
            ${field("invoice_ref", "Số hóa đơn")}
            ${field("amount", "Số tiền")}
            ${field("currency", "Tiền tệ", "USD")}
            ${field("due_basis", "Điều kiện thanh toán", "against_copy_bl")}
            <label>Chứng từ và email liên quan (.eml)<input type="file" name="files" multiple required></label>
          </div>
          <div class="pay-form-actions">
            <button class="btn btn-primary" type="submit">Tạo yêu cầu và tải chứng từ</button>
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
          form.querySelector("p").textContent = "Đang xử lý chứng từ…";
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

    page.innerHTML = `<article><p class="muted">Đang tải kết quả kiểm tra thanh toán…</p></article>`;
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
      const variantLabel = agent.actual_variant ? tr(AGENT_MODE_VI, agent.actual_variant) : "Chưa chạy";
      const providerLabel = agent.provider_mode ? tr(AGENT_MODE_VI, agent.provider_mode) : "Chưa chạy";
      const stopLabel = agent.stop_reason ? tr(AGENT_MODE_VI, agent.stop_reason) : "—";

      // Contextual Next Action
      let nextHint = "";
      let nextPrimaryHtml = "";
      if (staleList.length > 0) {
        nextHint = "Dữ liệu đã thay đổi so với lần kiểm tra trước. Cần xác minh lại trước khi tiếp tục.";
        nextPrimaryHtml = button("Xác minh lại ngay", "v2", "btn btn-primary");
      } else if (missingDocs.length > 0) {
        nextHint = `Còn thiếu ${missingDocs.length} chứng từ bắt buộc trong hồ sơ.`;
        nextPrimaryHtml = button("Bổ sung chứng từ", "jump-revision", "btn btn-primary");
      } else if (readinessCode === "NOT_ASSESSED") {
        nextHint = "Chứng từ đã nhận nhưng chưa được kiểm tra đầy đủ.";
        nextPrimaryHtml = button("Kiểm tra ngay", "v2", "btn btn-primary");
      } else if (historyUnknown) {
        nextHint = "Chưa có lịch sử thanh toán của hóa đơn này. Kiểm soát viên (Controller) cần đối chiếu sổ và xác nhận.";
        nextPrimaryHtml = button("Xác nhận lịch sử thanh toán", "jump-history", "btn btn-primary");
      } else if (readinessCode === "READY") {
        nextHint = "Hồ sơ đã đạt mọi nghĩa vụ kiểm tra và sẵn sàng phê duyệt thanh toán.";
        nextPrimaryHtml = `<a class="btn btn-primary" href="${runHref}">Phê duyệt thanh toán →</a>`;
      } else if ((factsList.length > 0 && d.can_confirm) || (a.waivable_findings?.length > 0 && d.can_waive)) {
        nextHint = "Có ngoại lệ hoặc dữ liệu tin cậy cần Controller xác nhận / cấp miễn trừ.";
        nextPrimaryHtml = button("Xác nhận dữ liệu tin cậy", "jump-exceptions", "btn btn-primary");
      } else {
        nextHint = "Cần kiểm tra chứng từ gốc hoặc bổ sung bản cập nhật để gỡ chặn.";
        nextPrimaryHtml = button("Bổ sung chứng từ", "jump-revision", "btn btn-primary");
      }

      const fallbackNoticeHtml = fallbackActive
        ? `<div class="notice notice-warn pay-fallback-notice" role="status">
            <div class="notice-body">
              <span class="notice-title">
                ${liveFailed
                  ? "Gọi AI không thành công — việc cần làm bên dưới lấy từ mẫu quy tắc. Kiểm tra API key và tên model rồi chạy lại."
                  : "Chế độ dự phòng — kết quả không phải từ Agent V2 trực tiếp"}
              </span>
              <span class="pay-fallback-desc">
                Nguồn chạy: <b>${esc(providerLabel)}</b> · Phiên bản: <b>${esc(variantLabel)}</b>${agent.note ? ` · ${esc(agent.note)}` : ""}
              </span>
            </div>
          </div>`
        : "";

      const blockingHtml = blockingReasons.length
        ? `<article class="pay-block-box">
            <h2>Lý do đang chặn / cần lưu ý (${blockingReasons.length})</h2>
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
            <h2>Việc cần làm (${tasks.length})</h2>
            ${agent.template_fallback_tasks?.length ? `<span class="badge badge-warn">Có mục từ mẫu dự phòng</span>` : ""}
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
                      <span><b>Người xử lý:</b> ${esc(t.owner)}</span>
                      <span><b>Bằng chứng / Tham chiếu:</b> ${t.refs.length ? t.refs.map((r) => `<code class="pay-code">${esc(r)}</code>`).join(" ") : '<span class="muted">Chưa có tham chiếu</span>'}</span>
                    </div>
                  </div>`).join("")}
              </div>`
            : `<p class="muted">Không có việc cần xử lý thêm.</p>`}
        </article>`;

      page.innerHTML = `
        <div class="pay-topbar">
          <a class="btn btn-sm btn-ghost" href="#/">← Danh sách giao dịch</a>
          <a class="btn btn-sm" href="${runHref}">Xem chứng từ & phê duyệt →</a>
        </div>

        <h1>Kiểm tra thanh toán V2 ${badgeAgentMode(agent)}</h1>

        ${fallbackNoticeHtml}

        <article class="pay-summary-card">
          <div class="pay-grid pay-kpi-grid">
            <div class="pay-kpi">
              <span class="pay-kpi-label">Kết quả kiểm tra</span>
              <div class="pay-kpi-val">
                <span class="badge badge-dot ${verdictBadgeClass(readinessCode)}">${esc(readinessVi)}</span>
                <code class="pay-code">${esc(readinessCode)}</code>
              </div>
            </div>
            <div class="pay-kpi">
              <span class="pay-kpi-label">Trạng thái phê duyệt</span>
              <div class="pay-kpi-val">
                <strong>${esc(statusVi)}</strong>
                <code class="pay-code">${esc(d.status || "—")}</code>
              </div>
            </div>
            <div class="pay-kpi">
              <span class="pay-kpi-label">Phiên bản dữ liệu</span>
              <div class="pay-kpi-val">
                <strong class="mono">${esc(String(d.snapshot || "").slice(0, 12) || "—")}</strong>
              </div>
            </div>
            ${d.verification_snapshot_id
              ? `<div class="pay-kpi">
                  <span class="pay-kpi-label">Bản chụp xác minh</span>
                  <div class="pay-kpi-val">
                    <strong class="mono" title="${esc(String(d.verification_snapshot_id))}">${esc(String(d.verification_snapshot_id).slice(0, 19))}</strong>
                  </div>
                </div>`
              : ""}
          </div>

          <div class="pay-next-action">
            <div class="pay-next-copy">
              <span class="pay-next-label">Bước tiếp theo</span>
              <span>${esc(nextHint)}</span>
            </div>
            <div class="pay-next-buttons">
              ${nextPrimaryHtml}
              <a class="btn" href="${runHref}">Xem chứng từ</a>
              ${button("Kiểm tra lại · V2", "v2")}
              ${button("Kiểm tra · V1.75", "v1_75")}
            </div>
          </div>
        </article>

        ${blockingHtml}

        ${tasksHtml}

        <details id="pay-revision-box" class="pay-revision-card">
          <summary>Bổ sung chứng từ và kiểm tra lại${missingDocs.length ? ` (thiếu ${missingDocs.length})` : ""}</summary>
          <div class="pay-revision-body">
            <p><b>Chứng từ chưa có trong hồ sơ:</b> ${missingDocs.length ? missingDocs.map((k) => esc(tr(DOC_VI, k))).join(", ") : "Đầy đủ"}</p>
            <label>Tải lại đầy đủ chứng từ và email (.eml)<input id="pay-revision" type="file" multiple></label>
            ${button("Gửi bản cập nhật", "revision", "btn btn-primary")}
          </div>
        </details>

        <section class="pay-obligations-section">
          <h2>Nghĩa vụ kiểm tra</h2>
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
                ${(o.open || []).length
                  ? `<ul class="pay-obl-open">${o.open.map((f) => `<li>${esc(f.message)}${f.subject ? ` · <span class="muted">${esc(f.subject)}</span>` : ""}</li>`).join("")}</ul>`
                  : `<p class="muted pay-obl-clean">Không có điểm mở.</p>`}
                <details>
                  <summary>${(o.rule_results || []).length} quy tắc và bằng chứng</summary>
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
            <h2>Điều tra tự động</h2>
            ${badgeAgentMode(agent)}
          </div>
          <div class="pay-agent-meta">
            <span><b>Chế độ:</b> ${esc(variantLabel)}</span>
            <span><b>Nguồn chạy:</b> ${esc(providerLabel)}</span>
            <span><b>Trạng thái dừng:</b> ${esc(stopLabel)}</span>
          </div>
          <details>
            <summary>Kỹ năng, công cụ và ngân sách (JSON)</summary>
            ${pretty(agent)}
          </details>
        </article>

        ${historyUnknown ? `
        <article id="pay-history">
          <h2>Lịch sử thanh toán</h2>
          <p>Hệ thống chưa biết hóa đơn này đã được trả lần nào chưa, nên không thể kết luận đủ điều kiện.</p>
          ${d.can_confirm
            ? `<label>Nguồn đã đối chiếu<input id="pay-history-source" placeholder="VD: sổ công nợ ERP xuất ngày 23/12"></label>
               ${button("Xác nhận chưa thanh toán lần nào", "history", "btn btn-primary")}`
            : '<p class="muted">Chỉ Kiểm soát viên (Controller) mới được xác nhận.</p>'}
        </article>` : ""}

        <article id="pay-exceptions">
          <h2>Xử lý ngoại lệ & Dữ liệu tin cậy</h2>
          ${d.can_confirm || d.can_waive
            ? '<div class="pay-grid"><label>Lý do<input id="pay-reason" placeholder="Nhập lý do xác minh / miễn trừ..."></label><label>Tham chiếu bằng chứng<input id="pay-ref" placeholder="VD: email:77 hoặc mã cuộc gọi..."></label></div>'
            : '<p class="muted">Chỉ Kiểm soát viên (Controller) mới được xác nhận dữ liệu tin cậy hoặc cấp miễn trừ.</p>'}
          ${factsList.map((f, i) => `
            <div class="pay-fact-row">
              <span><b>${esc(f.field)}</b>: ${esc(f.value)} · <code class="pay-code">${esc(f.source_ref)}</code></span>
              ${d.can_confirm ? button("Xác nhận", "fact-" + i, "btn btn-sm btn-primary") : ""}
            </div>`).join("")}
          ${confirmedFacts.length
            ? `<h3>Dữ liệu đã xác nhận (${confirmedFacts.length})</h3>
              <ul class="confirmed-facts">${confirmedFacts.map((cf) => `<li><b>${esc(cf.field)}</b>${cf.subject ? ` (${esc(cf.subject)})` : ""}: ${esc(cf.proposed_value ?? cf.value ?? "")} · ${esc(cf.source_ref || "")}${cf.confirmed_by ? ` · ${esc(cf.confirmed_by)}${cf.confirmed_role ? ` (${esc(tr(ROLE_VI, cf.confirmed_role))})` : ""}` : ""}</li>`).join("")}</ul>`
            : ""}
          <div class="pay-waiver-actions">
            ${d.can_waive ? (a.waivable_findings || []).map((k, i) => button("Cấp miễn trừ " + k, "grant-" + i)).join("") : ""}
            ${waiversList.map((w, i) => d.can_waive ? button("Thu hồi miễn trừ " + w.finding_key, "revoke-" + i) : `<span class="badge badge-warn">${esc(w.finding_key)}</span>`).join("")}
          </div>
        </article>

        <details class="pay-tech-details">
          <summary>Dữ liệu kỹ thuật (JSON)</summary>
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
              throw new Error("Hồ sơ này chưa gắn với Yêu cầu thanh toán V2");
            }
            const files = page.querySelector("#pay-revision").files;
            if (!files.length) throw new Error("Chọn bộ chứng từ trước khi gửi");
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
          <a class="btn btn-sm btn-ghost" href="#/">← Danh sách giao dịch</a>
          <a class="btn btn-sm btn-primary" href="${runHref}">Xem chứng từ →</a>
        </div>
        <article>
          <div class="notice notice-bad" role="status">
            <div class="notice-body">
              <span class="notice-title">${isNotFound ? "Hồ sơ này là luồng V1 cũ (không có sổ kiểm tra V2)" : "Không tải được dữ liệu thanh toán V2"}</span>
              <span>${esc(e.message)}</span>
            </div>
            <a class="btn btn-sm btn-primary" href="${runHref}">Mở màn hình chứng từ →</a>
          </div>
        </article>`;
    }
  };
})();

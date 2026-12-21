/* V2 review workspace. Decisions and capabilities come from the server. */
window.renderPayment = async function (root, id) {
  const {request, esc, toast, state} = window.NC_API;
  const page = document.createElement("section");
  page.className = "payment-workspace";
  root.replaceChildren(page);
  const post = (url,json) => request(url,{method:"POST",json});
  const base = "/api/runs/" + encodeURIComponent(id);
  const button = (label,action) => `<button class="btn" type="button" data-action="${action}">${esc(label)}</button>`;
  const pretty = obj => `<pre>${esc(JSON.stringify(obj,null,2))}</pre>`;
  const field = (name,label,value="") => `<label>${label}<input name="${name}" required value="${esc(value)}"></label>`;
  if (!id) {
    page.innerHTML = `<h1>Yêu cầu thanh toán</h1>
      <form><h2>Thông tin hóa đơn</h2><div class="pay-grid">
      ${field("supplier_id","Mã nhà cung cấp")}${field("invoice_ref","Số hóa đơn")}
      ${field("amount","Số tiền")}${field("currency","Tiền tệ","USD")}
      ${field("due_basis","Điều kiện thanh toán","against_copy_bl")}
      <label>Chứng từ<input type="file" name="files" multiple required></label></div>
      <button class="btn btn-primary">Tạo yêu cầu và tải chứng từ</button><p role="status"></p></form>`;
    let pr;
    page.querySelector("form").onsubmit = async event => {
      event.preventDefault();
      const form = event.currentTarget;
      const data = new FormData(form);
      const files = new FormData();
      data.getAll("files").forEach(f=>files.append("files",f));
      data.delete("files");
      form.querySelector("button").disabled=true;
      try {
        if (!pr) {
          pr = (await post("/api/payment-requests",Object.fromEntries(data))).payment_request;
          form.querySelectorAll("input:not([type=file])").forEach(el=>el.readOnly=true);
        }
        form.querySelector("p").textContent="Đang xử lý chứng từ…";
        const out = await request("/api/payment-requests/"+encodeURIComponent(pr.id)+"/documents",{method:"POST",body:files});
        location.hash="#/payment/"+encodeURIComponent(out.run.run_id);
      } catch(e) {form.querySelector("p").textContent=e.message;}
      finally {form.querySelector("button").disabled=false;}
    };
    return;
  }
  page.textContent="Đang tải kết quả…";
  try {
    const d = await request(base+"/ledger");
    const a = d.approval, agent=d.agent;
    const confirmedFacts = Array.isArray(d.confirmed_facts) ? d.confirmed_facts : [];
    page.innerHTML=`<a href="#/run/${encodeURIComponent(id)}">Chứng từ và phê duyệt →</a>
      <h1>Kiểm tra thanh toán</h1>
      <article><div class="pay-grid"><div>Kết quả kiểm tra<h2>${esc(d.readiness)}</h2></div>
      <div>Phê duyệt<h2>${esc(d.status)}</h2></div>
      <div>Phiên bản<h2>${esc(d.snapshot.slice(0,12))}</h2></div>
      ${d.verification_snapshot_id ? `<div>Snapshot xác minh<h2 title="${esc(String(d.verification_snapshot_id))}">${esc(String(d.verification_snapshot_id).slice(0,19))}</h2></div>` : ""}</div>
      ${esc(d.stale.join(", "))} ${esc(a.block_detail)}
      <p>${button("Kiểm tra lại · V2","v2")} ${button("Kiểm tra · V1.75","v1_75")}</p></article>
      <details><summary>Bổ sung chứng từ và kiểm tra lại</summary>
      <p>Chưa có trong hồ sơ · ${esc(d.missing_documents.join(", ") || "—")}</p>
      <label>Tải lại đầy đủ chứng từ<input id="pay-revision" type="file" multiple></label>
      ${button("Gửi bản cập nhật","revision")}</details>
      <h2>Nghĩa vụ kiểm tra</h2><div class="pay-grid">
      ${Object.entries(d.obligations).map(([key,o])=>`<article><b>${esc(key)}</b> · ${esc(o.status)}
        ${o.open.map(f=>`<p>${esc(f.message)} · ${esc(f.subject)}</p>`).join("")}
        <details><summary>${o.rule_results.length} quy tắc và bằng chứng</summary>
        ${o.rule_results.map(r=>`<details><summary>${esc(r.rule_id)} · ${esc(r.status)}</summary>${pretty(r)}</details>`).join("")}</details></article>`).join("")}</div>
      <article><h2>Điều tra</h2>${esc(agent.actual_variant || "Chưa chạy")} · ${esc(agent.provider_mode)} · ${esc(agent.stop_reason)}
      <details><summary>Kỹ năng, công cụ và ngân sách</summary>${pretty(agent)}</details></article>
      <article><h2>Xử lý ngoại lệ</h2>
      ${d.can_confirm || d.can_waive ? '<label>Lý do<input id="pay-reason"></label><label>Tham chiếu bằng chứng<input id="pay-ref"></label>' : "Chỉ người có quyền mới được xác nhận hoặc cấp miễn trừ."}
      ${d.facts.map((f,i)=>`<p>${esc(f.field)} · ${esc(f.value)} · ${esc(f.source_ref)} ${d.can_confirm ? button("Xác nhận","fact-"+i) : ""}</p>`).join("")}
      ${confirmedFacts.length ? `<h3>Dữ liệu đã xác nhận (${confirmedFacts.length})</h3>
        <ul class="confirmed-facts">${confirmedFacts.map(cf=>`<li><b>${esc(cf.field)}</b>${cf.subject ? ` (${esc(cf.subject)})` : ""}: ${esc(cf.proposed_value ?? cf.value ?? "")} · ${esc(cf.source_ref || "")}${cf.confirmed_by ? ` · ${esc(cf.confirmed_by)}${cf.confirmed_role ? ` (${esc(cf.confirmed_role)})` : ""}` : ""}</li>`).join("")}</ul>` : ""}
      ${d.can_waive ? a.waivable_findings.map((k,i)=>button("Cấp miễn trừ "+k,"grant-"+i)).join("") : ""}
      ${d.waivers.map((w,i)=>d.can_waive ? button("Thu hồi "+w.finding_key,"revoke-"+i) : esc(w.finding_key)).join("")}</article>`;
    page.onclick=async event=>{
      const action=event.target.dataset.action;
      if (!action || page.inert) return;
      const [kind,i]=action.split("-");
      const body={reviewer:state.reviewer,reason:page.querySelector("#pay-reason")?.value};
      page.inert=true;
      try {
        if(kind==="revision") {
          const files = page.querySelector("#pay-revision").files;
          if(!files.length) throw new Error("Chọn bộ chứng từ trước khi gửi");
          const data = new FormData();
          for(const file of files) data.append("files",file);
          const out = await request("/api/payment-requests/"+encodeURIComponent(d.payment_request_id)+"/documents",{method:"POST",body:data});
          const next = encodeURIComponent(out.run.run_id);
          await post("/api/runs/"+next+"/evaluate",{variant:"v1_75"});
          if(next!==id) {location.hash="#/payment/"+next;return;}
        }
        else if(kind==="grant") await post(base+"/waivers",{...body,finding_key:a.waivable_findings[i],evidence_ref:page.querySelector("#pay-ref").value});
        else if(kind==="revoke") await post(base+"/waivers/"+d.waivers[i].seq+"/revoke",body);
        else if(kind==="fact") await post(base+"/confirm-trusted-data",{...body,key:d.facts[i].key,fact_id:d.facts[i].fact_id});
        else await post(base+"/evaluate",{variant:kind});
        if(page.isConnected) await window.renderPayment(root,id);
      } catch(e) {toast(e.message,true);}
      finally {page.inert=false;}
    };
  } catch(e) {page.textContent=e.message;}
};

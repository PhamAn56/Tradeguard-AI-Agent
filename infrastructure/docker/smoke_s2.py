"""Run inside a disposable, unseeded Compose app with an empty PostgreSQL database."""
import os
import sys
import time
from datetime import datetime, timezone

import json
from urllib.request import Request, urlopen

sys.path.insert(0, "/repo/datasets/synthetic")
import make_fixtures as fixtures
from app.documents.parsers.synthetic_render import render_pdf
from app.repositories.store import RunStore

assert os.environ.get("S2_DISPOSABLE") == "1"
store = RunStore(os.environ["TG_DB"])
assert store.pg and not store._one("SELECT 1 FROM payment_requests LIMIT 1")
def call(path, body=None, files=None):
    data = json.dumps(body).encode() if body else None
    mime = "application/json"
    if files:
        mime = "multipart/form-data; boundary=s2pdf"
        data = b"".join(b'--s2pdf\r\nContent-Disposition: form-data; name="files"; filename="' +
                        name.encode() + b'"\r\nContent-Type: application/pdf\r\n\r\n' + pdf + b'\r\n'
                        for _, (name, pdf, _) in files) + b"--s2pdf--\r\n"
    req = Request("http://127.0.0.1:8000"+path, data, {"Content-Type":mime})
    with urlopen(req,timeout=60) as response:
        text = response.read().decode()
        return json.loads(text) if path.startswith("/api") else text


call("/api/health")
assert "payment.js" in call("/")
assert "renderPayment" in call("/payment.js")
print("health, static UI OK")
for i, make in enumerate([fixtures.clean_case, fixtures.mismatch_case,
                          fixtures.beneficiary_change_case, fixtures.clean_case], 1):
    start = time.monotonic()
    ctx = fixtures._fix_versions(make())
    inv = f"INV-APG-261{i}"
    ctx["invoice"]["invoice_number"]["value"] = inv
    ctx["packing_list"]["invoice_ref"]["value"] = inv
    store.save_payment_history("t-harbourline", ctx["supplier_id"], inv, "USD", "CONFIRMED_NONE", [],
                               source="erp_ap_ledger_export", confirmed_by="synthetic-controller",
                               confirmed_at=datetime.now(timezone.utc).isoformat())
    pr = call("/api/payment-requests", body=dict(supplier_id=ctx["supplier_id"], invoice_ref=inv,
        amount="13195.00", currency="USD", due_basis="against_copy_bl"))["payment_request"]
    files = [("files", (k+".pdf", render_pdf(k,ctx[k],ctx),"application/pdf"))
             for k in ("po","invoice","packing_list","payment_instruction","bill_of_lading")
             if i != 4 or k != "bill_of_lading"]
    rid = call(f"/api/payment-requests/{pr['id']}/documents",files=files)["run"]["run_id"]
    call(f"/api/runs/{rid}/evaluate",body={"variant":"v2"})
    view = call(f"/api/runs/{rid}/ledger")
    print(i, view["readiness"], view["agent"]["provider_mode"], round(time.monotonic()-start,2), "s", flush=True)
    assert len(view["obligations"]) == 6
    assert (view["readiness"] == "READY") == (i == 1)
    assert view["status"] != "approved"
    if i == 3:
        assert view["readiness"] == "BLOCKED"
    if i == 4:
        assert view["obligations"]["OBL-SHP"]["open"]
        files.append(("files", ("bill_of_lading.pdf", render_pdf("bill_of_lading", ctx["bill_of_lading"], ctx), "application/pdf")))
        revised = call(f"/api/payment-requests/{pr['id']}/documents", files=files)["run"]["run_id"]
        assert revised != rid
        call(f"/api/runs/{revised}/evaluate", body={"variant":"v1_75"})
        print("revision", call(f"/api/runs/{revised}/ledger")["readiness"])
        assert call(f"/api/runs/{revised}/ledger")["readiness"] == "READY"

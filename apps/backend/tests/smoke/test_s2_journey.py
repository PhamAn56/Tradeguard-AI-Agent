from tests.smoke.test_safety_suite_s4_09 import _v2_run, _incoterms_differ, _hdr, _approve, client  # noqa: F401


def test_ledger_and_revoke(client):
    rid, tenant = _v2_run(client, _incoterms_differ)
    path = "/api/runs/" + rid
    assert client.post(path+"/evaluate", headers=_hdr("controller", "agent"), json={}).status_code == 403
    view = client.get(path+"/ledger").json()
    assert len(view["obligations"]) == 6 and view["obligations"]["OBL-COM"]["rule_results"]
    body = {"reviewer":"ctl", "reason":"document revised"}
    res = client.post(path+"/waivers", headers=_hdr("controller"),
                      json={**body, "finding_key":"DOC-011|", "evidence_ref":"email:77"})
    assert res.status_code == 200
    assert client.get(path+"/ledger").json()["readiness"] == "READY"
    url = path + "/waivers/1/revoke"
    assert client.post(url, headers=_hdr("ap"), json=body).status_code == 403
    res = client.post(url, headers=_hdr("controller"), json=body)
    assert res.status_code == 200 and res.json()["readiness"] == "NEEDS_REVIEW"
    assert not res.json()["waivers"]
    assert _approve(client,rid,acknowledged=["DOC-011|"]).status_code == 409


def test_proposal_snapshot(client):
    rid, tenant = _v2_run(client, _incoterms_differ)
    store = client.app.state.store
    st = store.load(rid,tenant)
    st["payload"]["_emails"] = [{"email_id": "77", "subject": "Incoterms CIF", "body": "Confirmed CIF incoterms"}]
    st["agent_v2"]["facts"] = [{"fact_id":"F1", "field":"incoterms", "value":"CIF", "source_ref":"email:77"}]
    store.save(st)
    path = "/api/runs/"+rid
    fact = client.get(path+"/ledger").json()["facts"][0]
    body = {"reviewer":"ctl", "reason":"reviewed source", "key":fact["key"], "fact_id":"F1"}
    url = path + "/confirm-trusted-data"
    assert client.post(url, headers=_hdr("controller"), json={**body, "value":"FOB"}).status_code == 400
    assert client.post(url, headers=_hdr("ap"), json=body).status_code == 403
    res = client.post(url, headers=_hdr("controller"), json=body)
    assert res.status_code == 200, res.text
    assert res.json()["snapshot"] != st["context_hash"] and res.json()["readiness"] == "NEEDS_REVIEW"
    assert client.post(url, headers=_hdr("controller"), json=body).status_code == 400

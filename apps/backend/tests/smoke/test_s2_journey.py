from tests.smoke.test_safety_suite_s4_09 import _v2_run, _incoterms_differ, _hdr, _approve, client  # noqa: F401


def test_ledger_and_revoke(client):
    rid, tenant = _v2_run(client, _incoterms_differ)
    path = "/api/runs/" + rid
    assert client.post(path+"/evaluate", headers=_hdr("controller", "agent"), json={}).status_code == 403
    view = client.get(path+"/ledger").json()
    assert len(view["obligations"]) == 6 and view["obligations"]["OBL-COM"]["rule_results"]
    assert isinstance(view["agent"]["fallback_used"], bool)
    for k in ("actual_variant", "requested_variant", "provider_mode", "stop_reason", "tasks", "template_fallback_tasks"):
        assert k in view["agent"]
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


def test_ledger_syncs_confirmed_facts_and_verification_snapshot_id(client):
    """After confirming a proposal, GET /ledger exposes redacted confirmed_facts and updated verification_snapshot_id."""
    rid, tenant = _v2_run(client, _incoterms_differ)
    store = client.app.state.store
    path = "/api/runs/" + rid

    before_ledger = client.get(path + "/ledger", headers=_hdr("controller")).json()
    assert before_ledger["confirmed_facts"] == []
    before_vsnap = before_ledger["verification_snapshot_id"]
    assert before_vsnap and isinstance(before_vsnap, str)

    st = store.load(rid, tenant)
    st["payload"]["_emails"] = [{"email_id": "77", "subject": "Incoterms CIF", "body": "Confirmed CIF incoterms"}]
    st["agent_v2"]["facts"] = [{
        "fact_id": "F1",
        "field": "incoterms",
        "value": "CIF",
        "previous_value": "FOB acct 0071001234567",
        "source_ref": "email:77",
    }]
    store.save(st)

    fact = client.get(path + "/ledger", headers=_hdr("controller")).json()["facts"][0]
    confirm_res = client.post(
        path + "/confirm-trusted-data",
        headers=_hdr("controller"),
        json={"reviewer": "ctl", "reason": "reviewed source", "key": fact["key"], "fact_id": "F1"},
    )
    assert confirm_res.status_code == 200, confirm_res.text
    confirm_body = confirm_res.json()

    after_ledger = client.get(path + "/ledger", headers=_hdr("controller")).json()
    st_after = store.load(rid, tenant)
    expected_vsnap = (st_after["payload"].get("_server_context") or {}).get("verification_snapshot_id")

    assert confirm_body["verification_snapshot_id"] == expected_vsnap
    assert confirm_body["confirmed_facts"] == after_ledger["confirmed_facts"]
    assert after_ledger["facts"] == []
    assert after_ledger["verification_snapshot_id"] == expected_vsnap
    assert after_ledger["verification_snapshot_id"] != before_vsnap
    assert len(after_ledger["confirmed_facts"]) == 1
    cf = after_ledger["confirmed_facts"][0]
    assert cf["fact_id"] == "F1"
    assert cf["field"] == "incoterms"
    assert cf["proposed_value"] == "CIF"
    assert cf["source_ref"] == "email:77"
    assert cf["confirmed_by"] == "ctl"
    assert cf["confirmed_role"] == "controller"
    assert "0071001234567" not in str(after_ledger["confirmed_facts"])
    assert "****4567" in str(cf.get("previous_value") or "")


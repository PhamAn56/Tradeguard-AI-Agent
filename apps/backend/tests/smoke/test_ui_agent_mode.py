"""REL-H6 / REL-H2 in a real browser: agent mode badge and the remember/revoke flow."""

from __future__ import annotations

import socket
import threading
import time

import pytest

pytest.importorskip("fastapi")
import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.api.v1.endpoints.web import create_app  # noqa: E402
from tests.smoke.test_safety import _launch_chromium, _load_playwright_sync_api  # noqa: E402
from tests.smoke.test_safety_suite_s4_09 import _incoterms_differ, _v2_run  # noqa: E402

TASK = [{"action": "Check the bill of lading", "owner": "AP", "rule_id": "DOC-011"}]
# (provider_mode, actual_variant, requested_variant, template tasks) -> (badge, fallback notice shown)
MODES = [
    (("live", "v2", "v2", None), ("modeLive", False)),
    (("live", "v2", "v2", TASK), ("modeLive", False)),  # template tasks do not turn a live run into a fallback
    (("deterministic_fallback", "v1_75_rule_scheduler", "v2", TASK), ("modeFallback", True)),
    (("deterministic", "v1_75_rule_scheduler", "v1_75", None), ("modeRule", False)),
    (("injected", "v2", "v2", None), ("modeMock", True)),
    (("live", "v1_75_rule_scheduler", "v2", None), ("modeFallback", True)),  # inconsistent data never reads as live
]


@pytest.fixture
def app(tmp_path):
    return create_app(str(tmp_path / "mode.sqlite"))


@pytest.fixture
def page(app):
    pw = _load_playwright_sync_api()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    try:
        with pw.sync_playwright() as play:
            browser = _launch_chromium(play)
            pg = browser.new_page(base_url=f"http://127.0.0.1:{port}")
            pg.set_default_timeout(10_000)
            yield pg
            browser.close()
    finally:
        server.should_exit = True


def test_badge_tells_live_v2_from_deterministic_runs(app, page):
    rid, tenant = _v2_run(TestClient(app), _incoterms_differ)
    store = app.state.store
    for (mode, variant, requested, tasks), (badge, notice) in MODES:
        st = store.load(rid, tenant)
        st["agent_v2"].update(provider_mode=mode, actual_variant=variant, requested_variant=requested,
                              template_fallback_tasks=tasks)
        store.save(st)
        page.goto(f"/?{time.time()}#/payment/{rid}")
        page.wait_for_selector("h1 [data-agent-mode]")
        shown = page.eval_on_selector_all("[data-agent-mode]", "els => els.map(e => e.dataset.agentMode)")
        assert set(shown) == {badge}, (mode, variant, shown)
        assert (page.locator(".pay-fallback-notice").count() == 1) is notice, (mode, variant)
        page.goto(f"/?{time.time()}#/run/{rid}")
        page.click("[data-tab='ailog']")
        page.wait_for_selector("#harnessBlock [data-agent-mode]")
        assert page.get_attribute("#harnessBlock [data-agent-mode]", "data-agent-mode") == badge


def test_note_is_remembered_and_controller_can_revoke_it(app, page):
    rid, tenant = _v2_run(TestClient(app), _incoterms_differ)
    page.goto(f"/#/run/{rid}")
    page.wait_for_selector("#feedbackDetails")
    page.evaluate("document.getElementById('feedbackDetails').open = true")
    page.fill("#fbNote", "Incoterms differ on every order of this supplier <img src=x onerror=window.__pwned=1>")
    page.click("#fbBtn")
    revoke = page.locator("[data-revoke-memory]")
    revoke.wait_for(state="attached")
    assert revoke.is_disabled()  # default role is finance_manager

    page.select_option("#roleSelect", "controller")
    page.evaluate("document.getElementById('feedbackDetails').open = true")
    page.on("dialog", lambda d: d.accept("entered for the wrong supplier"))
    revoke.click()
    revoke.wait_for(state="detached")
    body = store_lessons(app, tenant)
    assert [(m["status"], m["revoke_reason"]) for m in body] == [("revoked", "entered for the wrong supplier")]
    assert page.evaluate("window.__pwned") is None


def store_lessons(app, tenant):
    from app.memory.experience import list_all
    return list_all(app.state.store, tenant)

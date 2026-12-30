"""POST /ui/api/estimate/run must answer 200 once an estimate has finalized.

summarize() emits both `target` and `qa_summary`. Passing either again beside
the splat raises "got multiple values for keyword argument" AFTER the Drive
save, Gmail draft, Slack notice and Monday sync, so the form shows a 500 for an
estimate that went out, and a retry files a second one.

Drives the real route, summarize(), result_for() and log_event(). Only the
estimate flow (all outbound I/O) and the sign-in check are replaced.
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    import weasyprint  # noqa: F401
except Exception:  # noqa: BLE001 — native libs absent on dev boxes
    _wp = types.ModuleType("weasyprint")
    _wp.HTML = object
    _wp.CSS = object
    sys.modules["weasyprint"] = _wp

from fastapi.testclient import TestClient  # noqa: E402

from app import service  # noqa: E402

DATA = {
    "client": {"name": "Sample Builder", "email": "sample@example.com"},
    "job": {"name": "1 Sample St"},
    "estimate": {"identifier": ""},
}
LONG = "Email, amount and client all match the draft. " * 8  # over both length caps


def _run(monkeypatch, capsys, qa, mode="finalize"):
    calls = []

    def fake_flow(data, output_dir, **kw):
        calls.append(kw["mode"])
        wb = {
            "identifier": "EST-2026-0101-001",
            "client": {"name": "Sample Builder"},
            "amount_pretty": "$1,000.00",
            "gmail_draft_url": "https://mail.example/draft",
            "drive_status": "saved",
            "monday_status": "updated",
            "slack_notified": True,
        }
        if qa is not None:
            wb["qa"] = qa
        return wb

    monkeypatch.setattr(service, "process_estimate", fake_flow)
    monkeypatch.setattr(service, "require_feature", lambda *a, **k: "office@localhost")
    capsys.readouterr()
    client = TestClient(service.app, raise_server_exceptions=False)
    res = client.post("/ui/api/estimate/run", json={"data": DATA, "mode": mode})
    events = {}
    for line in capsys.readouterr().out.splitlines():
        if line.startswith("{"):
            e = json.loads(line)
            if e.get("event") == "portal_activity":
                events.setdefault(e["action"], []).append(e)
    return res, events, calls


@pytest.mark.parametrize("ok", [True, False])
def test_finalize_with_a_qa_summary_answers_200(monkeypatch, capsys, ok):
    res, events, calls = _run(monkeypatch, capsys, {"ok": ok, "summary": LONG})
    assert res.status_code == 200, res.text
    assert res.json()["ok"] is True
    assert res.json()["writeback"]["identifier"] == "EST-2026-0101-001"
    assert calls == ["finalize"]

    (qa_event,) = events["estimate.qa"]
    assert qa_event["target"] == "EST-2026-0101-001"
    assert qa_event["qa_ok"] is ok
    assert qa_event["result"] == ("ok" if ok else "error")
    assert qa_event["qa_summary"] == LONG[:240]

    (run_event,) = events["estimate.run"]
    assert run_event["result"] == ("ok" if ok else "partial")
    assert run_event["severity"] == "INFO"


@pytest.mark.parametrize("qa", [None, {"ok": True}, {"ok": True, "summary": ""}])
def test_finalize_without_a_qa_summary_answers_200(monkeypatch, capsys, qa):
    res, events, _ = _run(monkeypatch, capsys, qa)
    assert res.status_code == 200, res.text
    assert len(events["estimate.run"]) == 1


def test_preview_answers_200_and_logs_no_qa_event(monkeypatch, capsys):
    res, events, calls = _run(monkeypatch, capsys, {"ok": True, "summary": LONG}, "dry-run")
    assert res.status_code == 200, res.text
    assert calls == ["dry-run"]
    assert "estimate.qa" not in events

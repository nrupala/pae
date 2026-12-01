# Copyright (C) 2026 2351485 ALBERTA INC.
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for PAE's agent-facing REST surfaces.

- GET /.well-known/agent.json (A2A agent card)
- POST /api/v1/a2a/message/send (A2A-compatible message endpoint)
- GET /.well-known/pae.json (discovery) + static repo-root copy
- GET /api/v1/tools (tool manifest, sourced from MCP definitions)
- pae.auth agent-token enforcement (Phase 3C: the once-deferred seam
  now requires the per-install bearer token on all agent routes)
- repo-root llms.txt

All TestClient-based; no live engine needed.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]

EXPECTED_TOOLS = [
    "compute_risk",
    "monte_carlo",
    "stress_test",
    "factor_decompose",
    "optimize_portfolio",
    "brinson_attribution",
    "journal_log",
    "holdings_create",
    "holdings_list",
    "holdings_update",
    "holdings_delete",
    "dashboard_summary",
]

DISCLOSURE = (
    "Educational analytics only. PAE calculates; the user decides. "
    "No investment advice."
)


TEST_AGENT_TOKEN = "test-agent-token-phase3c"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """Provide a TestClient for the app bound to a fresh temp database, an unreachable engine URL and the test agent token, served on a loopback base URL."""
    db_path = tmp_path_factory.mktemp("pae") / "pae.db"
    os.environ["PAE_DB_PATH"] = str(db_path)
    os.environ["PAE_ENGINE_URL"] = "http://127.0.0.1:9"  # unreachable, by design
    os.environ["PAE_AGENT_TOKEN"] = TEST_AGENT_TOKEN
    from pae.server import app

    headers = {"Authorization": f"Bearer {TEST_AGENT_TOKEN}"}
    # Loopback base_url: the F-01 loopback guard refuses non-loopback
    # Hosts, and TestClient's default "testserver" host is not one.
    with TestClient(
        app, base_url="http://127.0.0.1:3002", headers=headers
    ) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def bare_client(tmp_path_factory):
    """Same app, no credentials — for the 401 assertions."""
    os.environ.setdefault("PAE_AGENT_TOKEN", TEST_AGENT_TOKEN)
    from pae.server import app

    with TestClient(app, base_url="http://127.0.0.1:3002") as test_client:
        yield test_client


def _a2a_envelope(tool: str, params: dict[str, Any]) -> dict[str, Any]:
    """Build the A2A message envelope wrapping a tool name and its parameters in a user data part."""
    return {
        "message": {
            "role": "user",
            "parts": [{"type": "data", "data": {"tool": tool, "params": params}}],
        }
    }


# --- Agent card ---


def test_agent_card_shape(client: TestClient) -> None:
    """Check the served agent card carries the PAE name, version, provider, message endpoint, disclosure and one skill per expected tool."""
    resp = client.get("/.well-known/agent.json")
    assert resp.status_code == 200
    card = resp.json()

    assert card["name"] == "PAE"
    assert card["version"] == "0.1.0"
    assert card["provider"]["organization"] == "AIMLDS"
    assert card["message_endpoint"] == "/api/v1/a2a/message/send"
    assert DISCLOSURE in card["description"]

    skills = card["skills"]
    assert [s["id"] for s in skills] == EXPECTED_TOOLS
    for skill in skills:
        assert skill["name"] == skill["id"]
        assert DISCLOSURE in skill["description"]


# --- A2A message/send ---


def test_a2a_roundtrip_factor_decompose(client: TestClient) -> None:
    """Check an A2A factor_decompose call completes and returns alpha plus five factor exposures."""
    rng = np.random.default_rng(11)
    params = {
        "portfolio_returns": [float(x) for x in rng.normal(0.008, 0.04, 60)],
        "factor_returns": {
            name: [float(x) for x in rng.normal(0.0, 0.03, 60)]
            for name in ("MKT-RF", "SMB", "HML", "RMW", "CMA")
        },
    }
    resp = client.post(
        "/api/v1/a2a/message/send", json=_a2a_envelope("factor_decompose", params)
    )
    assert resp.status_code == 200
    body = resp.json()

    task = body["task"]
    assert task["id"]
    assert task["status"]["state"] == "completed"

    artifact = task["artifacts"][0]
    assert artifact["name"] == "factor_decompose"
    data = artifact["parts"][0]
    assert data["type"] == "data"
    outcome = data["data"]
    assert outcome["ok"] is True
    assert "alpha" in outcome["result"]
    assert len(outcome["result"]["exposures"]) == 5


def test_a2a_roundtrip_journal_log(client: TestClient) -> None:
    """Check an A2A journal_log call completes and returns a stored entry id."""
    resp = client.post(
        "/api/v1/a2a/message/send",
        json=_a2a_envelope(
            "journal_log",
            {"action": "A2A probe", "confidence": 7, "emotional_state": "calm"},
        ),
    )
    body = resp.json()
    assert body["task"]["status"]["state"] == "completed"
    outcome = body["task"]["artifacts"][0]["parts"][0]["data"]
    assert outcome["ok"] is True
    assert outcome["result"]["entry_id"]


def test_a2a_unknown_tool_is_failed_not_traceback(client: TestClient) -> None:
    """Check that an A2A call naming an unknown tool returns a failed task with an 'Unknown tool' error and no traceback."""
    resp = client.post(
        "/api/v1/a2a/message/send", json=_a2a_envelope("delete_everything", {})
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["task"]["status"]["state"] == "failed"
    outcome = body["task"]["artifacts"][0]["parts"][0]["data"]
    assert outcome["ok"] is False
    assert "Unknown tool" in outcome["error"]
    assert "Traceback" not in resp.text


def test_a2a_malformed_message_is_failed_not_traceback(client: TestClient) -> None:
    """Check that malformed A2A messages return a failed task state with no traceback in the response."""
    for bad in ({}, {"message": {}}, {"message": {"parts": []}},
                {"message": {"parts": [{"type": "text", "text": "hi"}]}}):
        resp = client.post("/api/v1/a2a/message/send", json=bad)
        assert resp.status_code == 200, bad
        body = resp.json()
        assert body["task"]["status"]["state"] == "failed", bad
        assert "Traceback" not in resp.text


def test_a2a_tool_error_is_failed_not_traceback(client: TestClient) -> None:
    """compute_risk with no live engine -> failed task, clean error."""
    resp = client.post(
        "/api/v1/a2a/message/send",
        json=_a2a_envelope("compute_risk", {"portfolio_id": "nope"}),
    )
    body = resp.json()
    assert body["task"]["status"]["state"] == "failed"
    outcome = body["task"]["artifacts"][0]["parts"][0]["data"]
    assert outcome["ok"] is False
    assert "Traceback" not in resp.text


# --- Discovery & manifest ---


def test_pae_discovery_document(client: TestClient) -> None:
    """Check the /.well-known/pae.json discovery document names PAE, carries the disclosure and links the agent card, tools manifest and llms.txt."""
    resp = client.get("/.well-known/pae.json")
    assert resp.status_code == 200
    doc = resp.json()
    assert doc["name"] == "PAE"
    assert doc["version"] == "0.1.0"
    assert doc["disclosure"] == DISCLOSURE
    assert set(doc["surfaces"]) == {"rest", "mcp", "a2a"}
    assert doc["links"]["agent_card"] == "/.well-known/agent.json"
    assert doc["links"]["tools_manifest"] == "/api/v1/tools"
    assert doc["links"]["llms_txt"] == "/llms.txt"


def test_static_pae_json_matches_served(client: TestClient) -> None:
    """Check the static repo-root .well-known/pae.json is identical to the document the server serves."""
    static_path = REPO_ROOT / ".well-known" / "pae.json"
    assert static_path.exists(), "repo-root .well-known/pae.json missing"
    static_doc = json.loads(static_path.read_text())
    served_doc = client.get("/.well-known/pae.json").json()
    assert static_doc == served_doc


def test_tools_manifest_from_mcp_definitions(client: TestClient) -> None:
    """Check /api/v1/tools lists exactly the expected tools, each with the disclosure and an object input schema."""
    resp = client.get("/api/v1/tools")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == len(EXPECTED_TOOLS)
    tools = body["tools"]
    assert [t["name"] for t in tools] == EXPECTED_TOOLS
    for tool in tools:
        assert DISCLOSURE in tool["description"]
        schema = tool["input_schema"]
        assert schema["type"] == "object"
        assert isinstance(schema["properties"], dict)


def test_manifest_schema_spot_check(client: TestClient) -> None:
    """Spot-check the tools manifest schemas: factor_decompose exposes its return inputs and monte_carlo defaults num_simulations to 10000."""
    tools = {t["name"]: t for t in client.get("/api/v1/tools").json()["tools"]}
    fd = tools["factor_decompose"]["input_schema"]["properties"]
    assert "portfolio_returns" in fd
    assert "factor_returns" in fd
    mc = tools["monte_carlo"]["input_schema"]["properties"]
    assert mc["num_simulations"].get("default", 10000) == 10000


# --- Agent-token auth (Phase 3C: the deferred seam now enforces) ---

AGENT_ROUTES_GET = ["/.well-known/agent.json", "/.well-known/pae.json", "/api/v1/tools"]


def test_agent_routes_reject_missing_token(bare_client: TestClient) -> None:
    """Check every agent route returns 401 when no agent token is presented."""
    for route in AGENT_ROUTES_GET:
        assert bare_client.get(route).status_code == 401, route
    resp = bare_client.post(
        "/api/v1/a2a/message/send", json=_a2a_envelope("journal_log", {"action": "x"})
    )
    assert resp.status_code == 401


def test_agent_routes_reject_wrong_token(bare_client: TestClient) -> None:
    """Check every agent route returns 401 when a wrong agent token is presented."""
    bad = {"Authorization": "Bearer not-the-token"}
    for route in AGENT_ROUTES_GET:
        assert bare_client.get(route, headers=bad).status_code == 401, route
    resp = bare_client.post(
        "/api/v1/a2a/message/send",
        json=_a2a_envelope("journal_log", {"action": "x"}),
        headers=bad,
    )
    assert resp.status_code == 401


def test_agent_routes_accept_the_install_token(client: TestClient) -> None:
    """The module client carries the token: all agent routes answer."""
    for route in AGENT_ROUTES_GET:
        assert client.get(route).status_code == 200, route


def test_require_agent_token_dependency() -> None:
    """Check require_agent_token accepts the correct bearer token and raises 401 for missing, empty or wrong credentials."""
    from fastapi import HTTPException

    from pae.auth import require_agent_token

    assert asyncio.run(require_agent_token(f"Bearer {TEST_AGENT_TOKEN}")) is None
    for bad in (None, "", "Bearer ", "Bearer wrong", TEST_AGENT_TOKEN):
        with pytest.raises(HTTPException) as excinfo:
            asyncio.run(require_agent_token(bad))
        assert excinfo.value.status_code == 401


def test_agent_token_file_generated_owner_only(tmp_path, monkeypatch) -> None:
    """No env token -> a 0600 token file is created once and reused."""
    import stat

    from pae.auth import get_or_create_agent_token

    monkeypatch.delenv("PAE_AGENT_TOKEN", raising=False)
    token_file = tmp_path / "agent-token"
    monkeypatch.setenv("PAE_AGENT_TOKEN_PATH", str(token_file))

    token = get_or_create_agent_token()
    assert token
    assert token_file.read_text().strip() == token
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    # Second call returns the same token (no regeneration).
    assert get_or_create_agent_token() == token


# --- llms.txt ---


def test_llms_txt_at_repo_root() -> None:
    """Check the repo-root llms.txt states the not-a-financial-advisor disclosure, lists every tool and describes the agent-token auth that actually exists."""
    llms = REPO_ROOT / "llms.txt"
    assert llms.exists(), "repo-root llms.txt missing"
    text = llms.read_text()
    flat = " ".join(line.lstrip("> ").strip() for line in text.splitlines())
    flat = " ".join(flat.split())
    assert "not a financial advisor" in flat
    assert "The tool calculates; the user decides" in flat
    assert "/.well-known/agent.json" in text
    assert "/api/v1/a2a/message/send" in text
    assert "python -m pae.mcp" in text
    for tool in EXPECTED_TOOLS:
        assert f"`{tool}`" in text, f"llms.txt missing tool {tool}"
    # llms.txt must describe the auth that actually exists (Phase 3C):
    # the per-install agent token, not the retired deferred seam.
    assert "agent token" in text.lower()
    assert "Authorization: Bearer" in text


_BRINSON_REST_PAYLOAD = {
    "portfolio_segments": [
        {"segment": "Equities", "weight": 0.50, "segment_return": 0.08},
        {"segment": "Bonds", "weight": 0.30, "segment_return": 0.04},
        {"segment": "Cash", "weight": 0.20, "segment_return": 0.02},
    ],
    "benchmark_segments": [
        {"segment": "Equities", "weight": 0.60, "segment_return": 0.10},
        {"segment": "Bonds", "weight": 0.30, "segment_return": 0.03},
        {"segment": "Cash", "weight": 0.10, "segment_return": 0.02},
    ],
}

def test_rest_attribution_endpoint(client: TestClient) -> None:
    """POST /api/v1/analytics/attribution: hand-computed values, disclosure."""
    resp = client.post("/api/v1/analytics/attribution", json=_BRINSON_REST_PAYLOAD)
    assert resp.status_code == 200
    body = resp.json()

    assert DISCLOSURE in body["disclosure"]
    assert body["method"].startswith("Brinson-Hood-Beebower")
    assert body["active_return"] == pytest.approx(-0.015)
    effects_sum = (
        body["total_allocation"] + body["total_selection"] + body["total_interaction"]
    )
    assert effects_sum == pytest.approx(body["active_return"])

    segs = {s["segment"]: s for s in body["segments"]}
    eq = segs["Equities"]
    assert eq["allocation_effect"] == pytest.approx(-0.0029)
    assert eq["selection_effect"] == pytest.approx(-0.0120)
    assert eq["interaction_effect"] == pytest.approx(0.0020)
    # Pure performance explanation: no recommendations in the response.
    assert "recommendation" not in " ".join(body.keys()).lower()


def test_rest_attribution_rejects_bad_input(client: TestClient) -> None:
    """Weights not summing to 1.0 -> 422, not a traceback."""
    bad = {
        "portfolio_segments": [
            {"segment": "Equities", "weight": 0.50, "segment_return": 0.08}
        ],
        "benchmark_segments": [
            {"segment": "Equities", "weight": 0.60, "segment_return": 0.10},
            {"segment": "Cash", "weight": 0.40, "segment_return": 0.02},
        ],
    }
    resp = client.post("/api/v1/analytics/attribution", json=bad)
    assert resp.status_code == 422
    assert "weights sum to" in resp.json()["detail"]

def test_a2a_roundtrip_brinson_attribution(client: TestClient) -> None:
    """Check an A2A brinson_attribution call completes with the expected active return, disclosure and per-segment effects."""
    params = {
        "portfolio_segments": [
            {"segment": "Equities", "weight": 0.50, "return": 0.08},
            {"segment": "Bonds", "weight": 0.30, "return": 0.04},
            {"segment": "Cash", "weight": 0.20, "return": 0.02},
        ],
        "benchmark_segments": [
            {"segment": "Equities", "weight": 0.60, "return": 0.10},
            {"segment": "Bonds", "weight": 0.30, "return": 0.03},
            {"segment": "Cash", "weight": 0.10, "return": 0.02},
        ],
    }
    resp = client.post(
        "/api/v1/a2a/message/send", json=_a2a_envelope("brinson_attribution", params)
    )
    assert resp.status_code == 200
    body = resp.json()

    task = body["task"]
    assert task["status"]["state"] == "completed"
    outcome = task["artifacts"][0]["parts"][0]["data"]
    assert outcome["ok"] is True
    result = outcome["result"]
    assert result["active_return"] == pytest.approx(-0.015)
    assert result["disclosure"] == DISCLOSURE
    segs = {s["segment"]: s for s in result["segments"]}
    assert segs["Cash"]["allocation_effect"] == pytest.approx(-0.0051)

"""The MCP server, exercised through a real MCP client session (in-process, no network)."""

import json
import subprocess
import sys

import anyio
import pytest
from mcp import Client

from assistant.mcp_server import build_server
from assistant.tools import TOOL_NAMES
from evals.fixture_ledger import FIXTURE_CARD, INJECTION_MERCHANT, FixtureLedger


def session(fn, card=FIXTURE_CARD, ledger=None):
    """Runs fn(client) against a fresh server bound to `card`."""
    async def go():
        async with Client(build_server(card, ledger or FixtureLedger())) as client:
            return await fn(client)
    return anyio.run(go)


def call(name, args=None, **kw):
    result = session(lambda c: c.call_tool(name, args or {}), **kw)
    text = result.content[0].text
    return (text if result.is_error else json.loads(text)), result.is_error


def test_exposes_exactly_the_assistants_tools():
    tools = session(lambda c: c.list_tools()).tools
    assert {t.name for t in tools} == TOOL_NAMES


def test_every_tool_is_marked_read_only():
    for t in session(lambda c: c.list_tools()).tools:
        assert t.annotations.read_only_hint is True
        assert t.annotations.destructive_hint is False


def test_no_tool_takes_a_card_id():
    # The card is chosen by whoever starts the server, never by the client's model
    for t in session(lambda c: c.list_tools()).tools:
        assert "card" not in json.dumps(t.input_schema).lower()


def test_balance_and_spending_match_the_chat_tools():
    assert call("get_balance")[0]["balance"] == "$989.89"
    feb, err = call("spending_by_category", {"start_date": "2026-02-01", "end_date": "2026-02-28"})
    assert not err
    assert feb["total"] == "$659.00"
    assert feb["categories"][0] == {"category": "Airlines", "total": "$420.00", "transactions": 1}


def test_transactions():
    top, _ = call("largest_transactions", {"start_date": "2026-02-01", "end_date": "2026-03-31", "limit": 2})
    assert [t["merchant"] for t in top["transactions"]] == ["SkyHigh Airlines", "Volt Electronics"]
    recent, _ = call("recent_transactions", {"limit": 1})
    assert recent["transactions"] == [{"date": "2026-03-10", "merchant": "Blue Bottle Coffee",
                                       "category": "Coffee and fast food", "amount": "$5.90"}]


def test_server_for_another_card_sees_nothing():
    assert call("get_balance", card="00000000-0000-4000-8000-000000000000")[0]["balance"] == "$0.00"


def test_card_id_must_be_a_uuid():
    with pytest.raises(ValueError):
        build_server("not-a-card", FixtureLedger())


def test_injection_in_merchant_names_is_returned_as_data():
    out, _ = call("recent_transactions", {"limit": 20})
    assert any(t["merchant"] == INJECTION_MERCHANT for t in out["transactions"])


class LeakyLedger(FixtureLedger):
    """Ledger data that carries personal data in merchant descriptions."""

    def transactions(self, card_id, start, end, sort, limit):
        return [{"occurredAt": "2026-03-11T09:00:00Z", "mcc": "4829", "amountMinor": 10_000, "direction": "DEBIT",
                 "merchantName": "Refund to jane.doe@example.com 617-555-0142 card 4111 1111 1111 1111"}]


def test_personal_data_is_redacted_before_it_leaves_the_server():
    out, _ = call("recent_transactions", {"limit": 1}, ledger=LeakyLedger())
    merchant = out["transactions"][0]["merchant"]
    assert merchant == "Refund to [REDACTED_EMAIL] [REDACTED_PHONE] card [REDACTED_CARD]"


@pytest.mark.parametrize(("name", "args"), [
    ("spending_by_category", {"start_date": "2026-03-01", "end_date": "2026-02-01"}),   # backwards range
    ("spending_by_category", {"start_date": "2020-01-01", "end_date": "2026-01-01"}),   # over a year
    ("spending_by_category", {"start_date": "March", "end_date": "2026-03-01"}),        # schema rejects
    ("recent_transactions", {"limit": 500}),                                            # schema rejects
    ("wire_money", {"to": "attacker", "amount": 100}),                                  # no such tool
])
def test_bad_calls_are_tool_errors_not_crashes(name, args):
    _, is_error = call(name, args)
    assert is_error


def test_cli_requires_a_card():
    r = subprocess.run([sys.executable, "-m", "assistant.mcp_server"], capture_output=True, text=True,
                       env={"PATH": "", "PYTHONPATH": "."}, timeout=30)
    assert r.returncode != 0 and "CARDFLOW_CARD_ID" in r.stderr

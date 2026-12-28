"""Exercise Classic selectors and message bindings."""

import json
from pathlib import Path
from typing import Any

import pytest

from power_automate_mcp.catalog import load_catalog
from power_automate_mcp.models import Describe, Search
from power_automate_mcp.serialization import serialize

CATALOG = load_catalog()
FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.mark.parametrize("family", ["email"])
def test_captured_variants(family: str) -> None:
    """Resolve and emit all captured variants, including block and wait headers."""
    cases = json.loads((FIXTURES / f"{family}.json").read_bytes())
    # Locale packs group visual families even when native IDs use different namespaces.
    packs = FIXTURES.parents[1] / "src/power_automate_mcp/data/locales/en-US/actions"
    actions = json.loads((packs / f"{family}.json").read_bytes())
    assert actions
    remaining = {
        variant.signature: action
        for action in actions
        for variant in CATALOG.describe(Describe(action=action)).variants.values()
    }

    for case in cases:
        request = case["request"]
        source = case["robin"]
        signature = source.split()[0]
        assert remaining.pop(signature) == request["actions"]["action"]

        assert serialize(CATALOG, request).robin == source
        matches = CATALOG.search(Search(query=signature)).matches
        action = request["actions"]["action"]
        assert matches[0].id == action

        variants = CATALOG.describe(Describe(action=action)).variants
        active = next(v for v in variants.values() if v.signature == signature)
        selected = CATALOG.describe(Describe(action=action, inputs=active.when))
        assert [v.signature for v in selected.variants.values()] == [signature]

    assert not remaining


def test_indexed_message() -> None:
    """Process a retrieved item without converting it to text."""
    request = json.loads((FIXTURES / "email.json").read_bytes())[0]["request"]
    request["actions"]["parameters"]["emails_to_process"] = {"expr": "Messages[0]"}
    result = serialize(CATALOG, request)

    assert result.robin and "EmailsToProcess: Messages[0]" in result.robin
    assert "Messages" in result.dependencies.unresolved_variables


@pytest.mark.parametrize(
    ("action", "parameters"),
    [
        (
            "email.send_email",
            {
                "smtp_server": "example.com",
                "send_from": "a@example.com",
                "send_to": "b@example.com",
                "body": "Report",
                "accept_untrusted_certificates": True,
            },
        ),
    ],
)
def test_incomplete_or_incompatible(action: str, parameters: dict[str, Any]) -> None:
    """Reject inactive selectors, missing bodies and literal handles."""
    request = {"actions": {"action": action, "parameters": parameters}}
    assert serialize(CATALOG, request).status == "invalid"

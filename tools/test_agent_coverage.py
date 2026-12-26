"""Every control a person has in OtterCNC has an assistant tool, or a recorded reason it has none.

The controls are read from the page itself (the command registry: every `id: 'studio.…'` in
studio/js, including template ids) and from the user guide's steps (studio/qa/manual s1..s9). A new
command or guide step with no row in agentapi/coverage.py fails here; so does a row that names a
tool the MCP server does not have, a row with neither tools nor a reason, or a stale
docs/agent/coverage.md."""
import asyncio
import re
from pathlib import Path

from agentapi import coverage as C

HERE = Path(__file__).parent
JS = HERE / "studio" / "js"
MANUAL = HERE / "studio" / "qa" / "manual"


def page_commands() -> set[str]:
    ids = set()
    for p in JS.rglob("*.js"):
        s = p.read_text()
        ids |= set(re.findall(r"id: '(studio\.[a-zA-Z0-9._-]+)'", s))
        for t in re.findall(r"id: `(studio\.[a-zA-Z0-9._-]*)\$\{", s):  # `studio.control.jog.${...}`
            ids.add(t + "*")
    return ids


def guide_steps() -> set[str]:
    ids = set()
    for p in sorted(MANUAL.glob("s[0-9]_*.py")):
        s = p.read_text()
        ids |= set(re.findall(r'^\s*S\.(?:step|walk)\("([a-z0-9-]+)"', s, re.M))
        for t in re.findall(r'^\s*S\.(?:step|walk)\(f"([a-z0-9-]+)\{', s, re.M):  # f"lt-open-{t}"
            ids.add(t + "*")
    return ids


def mcp_tools() -> dict:
    from agentapi import client, mcp_server
    m = mcp_server.build(client.Client("http://localhost:9", "coverage-test"))
    return {t.name: t for t in asyncio.run(m.list_tools())}


def test_every_control_has_a_row():
    controls = page_commands() | guide_steps()
    assert len(controls) > 150, "the control lists were not found"
    missing = sorted(c for c in controls if C.lookup(c) is None and c not in C.BY_ID)
    assert not missing, f"controls with no tool and no recorded reason (add a row to agentapi/coverage.py): {missing}"


def test_rows_name_real_tools_and_say_why():
    tools = mcp_tools()
    for r in C.ROWS:
        assert r.tools or r.exempt or r.gap, f"{r.id}: no tool and no reason"
        for t in r.tools:
            assert t in tools, f"{r.id}: {t} is not an MCP tool"
    assert C.BEFORE_TOOLS <= set(tools), "a tool that existed before the audit was dropped"


def test_no_row_for_a_control_that_is_gone():
    controls = page_commands() | guide_steps()
    gone = [r.id for r in C.ROWS if r.id not in controls]
    assert not gone, f"rows for controls the page and guide no longer have: {gone}"


def test_the_doc_is_rendered_from_the_table():
    doc = (HERE.parent / "docs" / "agent" / "coverage.md").read_text()
    assert doc == C.render(), "docs/agent/coverage.md is stale: uv run python -m agentapi.coverage > ../docs/agent/coverage.md"


def test_tool_descriptions_say_when_and_what():
    """Each tool says when to use it in plain sentences; no em dashes."""
    for name, t in mcp_tools().items():
        d = t.description or ""
        assert "\u2014" not in d and "\u2013" not in d, f"{name}: em or en dash"
        assert len(d) >= 60, f"{name}: description too short to say when to use it"
        assert re.search(r"\b(use it|call this|use this)\b", d, re.I), f"{name}: does not say when to use it"


def test_every_control_has_a_tool_or_is_the_persons_on_purpose():
    """No control is left unreachable: each has a tool, or is the person's on purpose with the reason recorded
    (the router-on tick, re-arming, what happened at a stop, consent, adding a machine)."""
    c = C.counts()
    assert c["gap"] == 0, [r.id for r in C.ROWS if r.gap]
    assert c["with_tool_after"] + c["exempt"] == c["rows"]
    for cid in ("studio.control.rearm", "rc-why", "ck-finish"):
        assert C.BY_ID[cid].exempt and not C.BY_ID[cid].tools, cid
    assert C.BY_ID["ct-real"].note == C.TICK, "the real cut's router-on tick stays on the person's card"

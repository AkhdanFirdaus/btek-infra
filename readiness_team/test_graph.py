"""Assert-based self-checks for btek-readiness routing, tools, and ADK 2.x graph."""

from __future__ import annotations

from pathlib import Path

from google.adk import Agent, Workflow
from google.adk.workflow import JoinNode

from readiness_team.graph import DEFAULT_REPO_DIR, MAX_QUALITY_ROUNDS, build_readiness_workflow
from readiness_team.prompts import MODEL_ID, parse_json_payload
from readiness_team.tools import (
    collect_git_snapshot,
    route_specialists,
    run_readonly_checks,
    scan_diff_for_secrets,
)


def test_routing_rules() -> None:
    r_empty = route_specialists([])
    assert r_empty["active"] == [] and r_empty["rule_matched"] == "empty_diff_stop"

    r_docs = route_specialists(["README.md", "todo/plan.md"])
    assert r_docs["active"] == ["sec_verifier", "release_scribe"]
    assert "config_auditor" in r_docs["skipped"]

    r_pol = route_specialists(["policies/btek-docs-bucket.json"])
    assert r_pol["active"] == ["sec_verifier", "release_scribe"]

    r_infra = route_specialists(["compose.yaml", "Caddyfile", "README.md"])
    assert r_infra["active"] == ["config_auditor", "sec_verifier", "release_scribe"]
    assert r_infra["skipped"] == {}


def test_secret_scanner_redaction() -> None:
    sample_diff = """+++ b/mail/compose.yaml
@@ -1,3 +1,5 @@
+API_KEY=AIzaSyA12345678901234567890123456789012345
+DB_PASSWORD=super_real_secret_value_123
+++ b/.env.example
@@ -1,1 +1,2 @@
+DB_PASSWORD=CHANGE_ME_PLACEHOLDER_123
"""
    hits = scan_diff_for_secrets(sample_diff)
    assert len(hits) == 2, f"Expected 2 hits, got {hits}"
    serialized = str(hits)
    assert "AIzaSyA123456" not in serialized, "Raw key leaked!"
    assert "super_real_secret_value_123" not in serialized, "Raw password leaked!"
    assert all(h["redacted"] is True for h in hits)


def test_json_parser() -> None:
    parsed = parse_json_payload("```json\n{\"status\": \"PASS\", \"scores\": {\"overall\": 95}}\n```")
    assert parsed["status"] == "PASS"
    assert parsed["scores"]["overall"] == 95


def test_workflow_structure() -> None:
    wf = build_readiness_workflow(repo_dir=DEFAULT_REPO_DIR, target_ref="main..HEAD")
    assert isinstance(wf, Workflow)
    assert wf.graph is not None
    nodes = wf.graph.nodes
    # Verify agents are real ADK Agent nodes using exact verified Gemini 4 Neon model ID
    agent_nodes = {n.name: n for n in nodes if isinstance(n, Agent)}
    expected_agents = {
        "config_auditor",
        "sec_verifier",
        "release_scribe",
        "readiness_checker",
        "infra_lead_brief",
    }
    assert expected_agents.issubset(set(agent_nodes.keys())), f"Missing agents: {agent_nodes.keys()}"
    for name, ag in agent_nodes.items():
        assert ag.model == MODEL_ID == "gemini-4-neon", f"{name} wrong model: {ag.model}"
    # Verify real JoinNode exists and quality loop cap is 2
    assert any(isinstance(n, JoinNode) for n in nodes), "Missing JoinNode"
    assert MAX_QUALITY_ROUNDS == 2


def test_real_btek_infra_readonly_snapshot() -> None:
    snap = collect_git_snapshot(DEFAULT_REPO_DIR, target_ref="main..HEAD")
    assert snap["branch"] == "feat/mail"
    assert len(snap["changed_files"]) > 0
    checks = run_readonly_checks(DEFAULT_REPO_DIR, snap["changed_files"], snap["diff_text"])
    assert len(checks["commands_run"]) >= 2
    print("Real WSL checks on main..HEAD:", checks["commands_run"])


if __name__ == "__main__":
    test_routing_rules()
    test_secret_scanner_redaction()
    test_json_parser()
    test_workflow_structure()
    test_real_btek_infra_readonly_snapshot()
    print("ALL SELF-CHECKS PASSED")

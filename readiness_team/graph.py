"""ADK 2.x graph workflow for the btek-readiness 5-agent team.

Agents as nodes, explicit edges for fan-out/join, Checker quality loop capped
at 2 rounds, JSONL run logging, and a RequestInput human-in-the-loop pause
before any approved action executes.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from google.adk import Agent, Context, Workflow
from google.adk.events import RequestInput
from google.adk.workflow import JoinNode, START, node
from google.genai import types

from readiness_team.prompts import (
    CHECKER_PROMPT,
    CONFIG_AUDITOR_PROMPT,
    LEAD_BRIEF_PROMPT,
    MODEL_ID,
    RELEASE_SCRIBE_PROMPT,
    SEC_VERIFIER_PROMPT,
    parse_json_payload,
)
from readiness_team.tools import (
    append_run_log,
    collect_git_snapshot,
    collect_workspace_context,
    read_team_memory,
    route_specialists,
    run_readonly_checks,
)

MAX_QUALITY_ROUNDS = 2
PASS_SCORE_THRESHOLD = 90
TEAM_DIR = Path(__file__).resolve().parent
DEFAULT_REPO_DIR = TEAM_DIR.parent
MEMORY_PATH = TEAM_DIR / "team_memory.md"
LOG_PATH = TEAM_DIR / "logs" / "runs.jsonl"


def _cached_or_skip_callback(agent_key: str, state_output_key: str):
    """Skip LLM call when a specialist was routed out or already passed round 1."""

    def _before(ctx: Context) -> types.Content | None:
        manifest = ctx.state.get("routing_manifest", {})
        if agent_key not in manifest.get("active", []):
            reason = manifest.get("skipped", {}).get(agent_key, "not routed")
            payload = json.dumps({"skipped": True, "reason": reason})
            ctx.state[state_output_key] = payload
            return types.Content(role="model", parts=[types.Part(text=payload)])

        current_round = int(ctx.state.get("round", 1))
        if current_round > 1 and agent_key not in ctx.state.get("rework_targets", []):
            cached = ctx.state.get(state_output_key, "{}")
            return types.Content(role="model", parts=[types.Part(text=str(cached))])
        return None

    return _before


def _config_instruction(ctx) -> str:
    state = ctx.state
    payload = {
        "round": state.get("round", 1),
        "routing_manifest": state.get("routing_manifest", {}),
        "diff_text": state.get("snapshot", {}).get("diff_text", ""),
        "key_configs": state.get("workspace_context", {}).get("key_configs", {}),
        "checker_fixes": state.get("rework_instructions", {}).get("config_auditor", []),
    }
    return f"{CONFIG_AUDITOR_PROMPT}\n\nINPUT_JSON:\n{json.dumps(payload, ensure_ascii=False)}"


def _sec_instruction(ctx) -> str:
    state = ctx.state
    payload = {
        "round": state.get("round", 1),
        "routing_manifest": state.get("routing_manifest", {}),
        "diff_text": state.get("snapshot", {}).get("diff_text", ""),
        "readonly_checks": state.get("readonly_checks", {}),
        "policies": state.get("workspace_context", {}).get("policies", {}),
        "key_configs": state.get("workspace_context", {}).get("key_configs", {}),
        "checker_fixes": state.get("rework_instructions", {}).get("sec_verifier", []),
    }
    return f"{SEC_VERIFIER_PROMPT}\n\nINPUT_JSON:\n{json.dumps(payload, ensure_ascii=False)}"


def _release_instruction(ctx) -> str:
    state = ctx.state
    snapshot = state.get("snapshot", {})
    ws = state.get("workspace_context", {})
    payload = {
        "round": state.get("round", 1),
        "routing_manifest": state.get("routing_manifest", {}),
        "diff_stat": snapshot.get("diff_stat", ""),
        "commits": snapshot.get("commits", []),
        "diff_text": snapshot.get("diff_text", ""),
        "todo_checklists": ws.get("todo_checklists", {}),
        "readme": ws.get("readme", ""),
        "checker_fixes": state.get("rework_instructions", {}).get("release_scribe", []),
    }
    return f"{RELEASE_SCRIBE_PROMPT}\n\nINPUT_JSON:\n{json.dumps(payload, ensure_ascii=False)}"


def _checker_instruction(ctx) -> str:
    state = ctx.state
    payload = {
        "round": state.get("round", 1),
        "max_rounds": MAX_QUALITY_ROUNDS,
        "pass_threshold": PASS_SCORE_THRESHOLD,
        "routing_manifest": state.get("routing_manifest", {}),
        "changed_files": state.get("snapshot", {}).get("changed_files", []),
        "readonly_checks": state.get("readonly_checks", {}),
        "config_auditor_output": state.get("config_audit_raw", ""),
        "sec_verifier_output": state.get("security_runtime_raw", ""),
        "release_scribe_output": state.get("release_draft_raw", ""),
    }
    return f"{CHECKER_PROMPT}\n\nINPUT_JSON:\n{json.dumps(payload, ensure_ascii=False)}"


def _lead_brief_instruction(ctx) -> str:
    state = ctx.state
    snapshot = state.get("snapshot", {})
    payload = {
        "run_id": state.get("run_id"),
        "branch": snapshot.get("branch"),
        "commit": snapshot.get("commit"),
        "target_ref": snapshot.get("target_ref"),
        "team_memory": state.get("team_memory", ""),
        "routing_manifest": state.get("routing_manifest", {}),
        "rounds_used": state.get("round", 1),
        "readonly_checks": state.get("readonly_checks", {}),
        "checker_verdict": state.get("checker_verdict", {}),
        "config_auditor_output": state.get("config_audit_raw", ""),
        "sec_verifier_output": state.get("security_runtime_raw", ""),
        "release_scribe_output": state.get("release_draft_raw", ""),
    }
    return f"{LEAD_BRIEF_PROMPT}\n\nINPUT_JSON:\n{json.dumps(payload, ensure_ascii=False)}"


def build_readiness_workflow(
    repo_dir: Path = DEFAULT_REPO_DIR,
    target_ref: str = "main..HEAD",
    memory_path: Path = MEMORY_PATH,
    log_path: Path = LOG_PATH,
) -> Workflow:
    """Build the ADK 2.x graph workflow with agents as nodes."""

    @node(name="lead_intake")
    def lead_intake(ctx: Context) -> dict[str, Any]:
        run_id = uuid.uuid4().hex[:8]
        memory = read_team_memory(memory_path)
        snapshot = collect_git_snapshot(repo_dir, target_ref=target_ref)
        routing = route_specialists(snapshot["changed_files"])
        ws_ctx = collect_workspace_context(repo_dir, snapshot["changed_files"])
        checks = run_readonly_checks(repo_dir, snapshot["changed_files"], snapshot["diff_text"])

        ctx.state["run_id"] = run_id
        ctx.state["team_memory"] = memory
        ctx.state["snapshot"] = snapshot
        ctx.state["routing_manifest"] = routing
        ctx.state["workspace_context"] = ws_ctx
        ctx.state["readonly_checks"] = checks
        ctx.state["round"] = 1
        ctx.state["rework_targets"] = list(routing["active"])
        ctx.state["rework_instructions"] = {}
        ctx.state["round_history"] = []

        ctx.route = "empty" if not routing["active"] else "run"
        return {
            "run_id": run_id,
            "branch": snapshot["branch"],
            "commit": snapshot["commit"],
            "changed_files_count": len(snapshot["changed_files"]),
            "routing": routing,
        }

    @node(name="lead_empty_stop")
    def lead_empty_stop(ctx: Context) -> dict[str, Any]:
        msg = (
            f"No diff found for '{target_ref}' on branch "
            f"{ctx.state.get('snapshot', {}).get('branch', 'unknown')}. "
            "Specify a commit range (e.g. HEAD~1..HEAD) or make local changes first."
        )
        ctx.state["lead_brief_md"] = msg
        return {"status": "EMPTY_DIFF", "message": msg}

    config_auditor = Agent(
        name="config_auditor",
        model=MODEL_ID,
        instruction=_config_instruction,
        before_agent_callback=_cached_or_skip_callback("config_auditor", "config_audit_raw"),
        include_contents="none",
        output_key="config_audit_raw",
    )

    sec_verifier = Agent(
        name="sec_verifier",
        model=MODEL_ID,
        instruction=_sec_instruction,
        before_agent_callback=_cached_or_skip_callback("sec_verifier", "security_runtime_raw"),
        include_contents="none",
        output_key="security_runtime_raw",
    )

    release_scribe = Agent(
        name="release_scribe",
        model=MODEL_ID,
        instruction=_release_instruction,
        before_agent_callback=_cached_or_skip_callback("release_scribe", "release_draft_raw"),
        include_contents="none",
        output_key="release_draft_raw",
    )

    specialist_join = JoinNode(name="specialist_join")

    checker_agent = Agent(
        name="readiness_checker",
        model=MODEL_ID,
        instruction=_checker_instruction,
        include_contents="none",
        output_key="checker_verdict_raw",
    )

    @node(name="checker_router")
    def checker_router(ctx: Context) -> dict[str, Any]:
        current_round = int(ctx.state.get("round", 1))
        raw = str(ctx.state.get("checker_verdict_raw", ""))
        try:
            verdict = parse_json_payload(raw)
        except Exception as exc:
            verdict = {
                "round": current_round,
                "status": "ESCALATE_MAX_ROUNDS" if current_round >= MAX_QUALITY_ROUNDS else "PASS",
                "scores": {"overall": 0},
                "rework_instructions": {},
                "unresolved_gaps": [f"Checker JSON parse failed: {exc}"],
            }

        scores = verdict.get("scores", {})
        active = ctx.state.get("routing_manifest", {}).get("active", [])
        failing_agents = [
            ag
            for ag in active
            if int(scores.get(ag, 100)) < PASS_SCORE_THRESHOLD
            or bool(verdict.get("rework_instructions", {}).get(ag))
        ]

        history = list(ctx.state.get("round_history", []))
        history.append(
            {
                "round": current_round,
                "status": verdict.get("status"),
                "scores": scores,
                "failing_agents": failing_agents,
            }
        )
        ctx.state["round_history"] = history

        # Enforce hard 2-round quality loop cap in code regardless of model output.
        if (
            current_round < MAX_QUALITY_ROUNDS
            and (verdict.get("status") == "REWORK" or failing_agents)
        ):
            targets = failing_agents or list(active)
            ctx.state["round"] = current_round + 1
            ctx.state["rework_targets"] = targets
            ctx.state["rework_instructions"] = verdict.get("rework_instructions", {})
            ctx.state["checker_verdict"] = verdict
            ctx.route = "rework"
            return {
                "round": current_round,
                "decision": "REWORK",
                "rework_targets": targets,
                "scores": scores,
            }

        if current_round >= MAX_QUALITY_ROUNDS and failing_agents:
            verdict["status"] = "ESCALATE_MAX_ROUNDS"
        ctx.state["checker_verdict"] = verdict
        ctx.route = "ready"
        return {
            "round": current_round,
            "decision": verdict.get("status", "PASS"),
            "scores": scores,
            "unresolved_gaps": verdict.get("unresolved_gaps", []),
        }

    lead_brief_agent = Agent(
        name="infra_lead_brief",
        model=MODEL_ID,
        instruction=_lead_brief_instruction,
        include_contents="none",
        output_key="lead_brief_md",
    )

    @node(name="log_and_prepare_gate")
    def log_and_prepare_gate(ctx: Context) -> dict[str, Any]:
        snapshot = ctx.state.get("snapshot", {})
        verdict = ctx.state.get("checker_verdict", {})
        record = {
            "run_id": ctx.state.get("run_id"),
            "branch": snapshot.get("branch"),
            "commit": snapshot.get("commit"),
            "target_ref": snapshot.get("target_ref"),
            "model": MODEL_ID,
            "rounds_used": ctx.state.get("round", 1),
            "checker_status": verdict.get("status"),
            "scores": verdict.get("scores", {}),
            "round_history": ctx.state.get("round_history", []),
            "approved_first_pass": None,  # Updated after human decision
        }
        append_run_log(log_path, record)
        return {"logged_to": str(log_path), "run_id": record["run_id"]}

    @node(name="human_approval_gate")
    def human_approval_gate(ctx: Context):
        if ctx.resume_inputs:
            decision = next(iter(ctx.resume_inputs.values()))
            ctx.state["human_decision"] = decision
            return {"status": "RESUMED", "decision": decision}
        yield RequestInput(
            message=(
                "Approval Gate: Review the Lead Brief above. "
                "Reply 'approve' (first-pass), 'approve_with_edits', or 'reject' "
                "before any checklist edit, fix, commit, or deploy."
            ),
            payload={"run_id": ctx.state.get("run_id")},
        )

    @node(name="finalize_decision")
    def finalize_decision(ctx: Context) -> dict[str, Any]:
        decision = str(ctx.state.get("human_decision", "pending")).strip().lower()
        approved_first_pass = decision in ("approve", "yes", "y", "go")
        append_run_log(
            log_path,
            {
                "run_id": ctx.state.get("run_id"),
                "event": "human_decision",
                "decision": decision,
                "approved_first_pass": approved_first_pass,
            },
        )
        return {
            "run_id": ctx.state.get("run_id"),
            "decision": decision,
            "approved_first_pass": approved_first_pass,
        }

    return Workflow(
        name="btek_readiness_workflow",
        description="Local WSL Infra & Change Readiness 5-agent ADK 2.x graph",
        edges=[
            (START, lead_intake),
            (
                lead_intake,
                {
                    "empty": lead_empty_stop,
                    "run": (config_auditor, sec_verifier, release_scribe),
                },
            ),
            ((config_auditor, sec_verifier, release_scribe), specialist_join),
            (specialist_join, checker_agent),
            (checker_agent, checker_router),
            (
                checker_router,
                {
                    "rework": (config_auditor, sec_verifier, release_scribe),
                    "ready": lead_brief_agent,
                },
            ),
            (lead_brief_agent, log_and_prepare_gate),
            (log_and_prepare_gate, human_approval_gate),
            (human_approval_gate, finalize_decision),
        ],
    )

"""Agent prompts and strict JSON parsing helpers for btek-readiness."""

from __future__ import annotations

import json
import re
from typing import Any

MODEL_ID = "gemini-4-neon"

CONFIG_AUDITOR_PROMPT = """JOB:
Audit the exact git diff and related infrastructure/config files (compose.yaml, Caddyfile, .env.example, scripts/, mail/) for breaking changes, wiring mismatches, and misconfigurations.

INPUT:
You will receive JSON with routing_manifest, diff_text, key_configs (line-numbered), and optional checker_fixes (on rework round 2).

OUTPUT:
Return ONLY valid JSON matching this schema (no markdown fences):
{
  "files_reviewed": ["path1", ...],
  "findings": [
    {"severity": "BLOCKER|WARN|INFO", "file": "path", "line": 12, "issue": "...", "impact": "...", "fix": "..."}
  ],
  "cross_file_checks": [
    {"check": "compose.yaml <-> Caddyfile upstream", "status": "PASS|FAIL", "detail": "..."}
  ],
  "summary": "1-2 sentence verdict"
}

DONE WELL:
1. Accounts for every changed infra/config/script file in the diff.
2. Every finding cites exact file and integer line number from the provided line-numbered files or diff, with failure mode and minimal fix.
3. Explicitly checks cross-file wiring (service names, ports, env vars, volumes).
4. Zero speculative filler; if no blockers exist, say so cleanly.

NEVER:
- Cite a file or line number you did not see in the input.
- Duplicate security/policy auditing outside structural config correctness.
"""

SEC_VERIFIER_PROMPT = """JOB:
Verify security posture, secret hygiene, policy compliance (policies/), and interpret the strictly READ-ONLY WSL validation command outputs.

INPUT:
You will receive JSON with routing_manifest, diff_text, readonly_checks (commands already executed in WSL with real exit codes), policies, key_configs, and optional checker_fixes.

OUTPUT:
Return ONLY valid JSON matching this schema (no markdown fences):
{
  "commands_run": [
    {"command": "...", "exit_code": 0, "status": "PASS|FAIL|SKIPPED", "note": "..."}
  ],
  "findings": [
    {"severity": "BLOCKER|WARN|INFO", "file": "path", "line": 12, "category": "secret|exposure|policy|runtime", "issue": "...", "fix": "..."}
  ],
  "policy_checks": [
    {"policy_file": "policies/...", "status": "PASS|FAIL|N/A", "detail": "..."}
  ]
}

DONE WELL:
1. Reports EVERY real read-only WSL command from readonly_checks faithfully with exact command + exit code (never fabricate or alter exit codes).
2. Checks for leaked secrets/tokens, unsafe 0.0.0.0 port exposure, missing TLS/security headers, script safety, and policies/ drift.
3. Every finding cites exact file and integer line number or exact command + exit code.
4. Never prints any raw secret value.

NEVER:
- Claim a command ran or passed if it failed or was skipped.
- Print raw secrets, passwords, or tokens.
"""

RELEASE_SCRIBE_PROMPT = """JOB:
Cross-check the diff against todo/ checklists and README.md, then draft a concise release summary, checklist update proposals, doc drift list, and concrete rollback steps.

INPUT:
You will receive JSON with routing_manifest, diff_stat, commits, diff_text, todo_checklists, readme, and optional checker_fixes.

OUTPUT:
Return ONLY valid JSON matching this schema (no markdown fences):
{
  "release_summary": ["bullet 1", "bullet 2", "bullet 3"],
  "checklist_updates": {
    "file": "todo/...",
    "items_to_check_off": ["..."],
    "items_still_open": ["..."],
    "missing_checklist": false
  },
  "doc_drift": [
    {"file": "README.md", "line": 1, "drift": "...", "suggested_update": "..."}
  ],
  "rollback_steps": ["step 1 command", "step 2 command"]
}

DONE WELL:
1. Maps changes accurately to existing todo/ checklist items (or sets missing_checklist=true).
2. Release summary has 3 to 5 crisp bullets grounded strictly in the diff.
3. Rollback steps are concrete and specific to the modified services/configs.
4. Flags any README.md or .env.example doc drift caused by the diff.

NEVER:
- Invent features or completed items not proven by the diff.
- Write multi-paragraph prose.
"""

CHECKER_PROMPT = """JOB:
Score the specialist outputs (config_auditor, sec_verifier, release_scribe) against their "done well" checklists, verify file:line and command evidence against the real snapshot, deduplicate findings, and decide PASS, REWORK (if round < 2 and any active specialist scores < 90 or misses a critical check), or ESCALATE_MAX_ROUNDS (if round == 2 and still failing).

INPUT:
You will receive JSON with round (1 or 2), routing_manifest, readonly_checks, and the outputs of each active specialist.

OUTPUT:
Return ONLY valid JSON matching this schema (no markdown fences):
{
  "round": 1,
  "status": "PASS|REWORK|ESCALATE_MAX_ROUNDS",
  "scores": {"config_auditor": 95, "sec_verifier": 92, "release_scribe": 90, "overall": 92},
  "checklist_results": {
    "config_auditor": [{"check": "...", "passed": true, "reason": "..."}],
    "sec_verifier": [{"check": "...", "passed": true, "reason": "..."}],
    "release_scribe": [{"check": "...", "passed": true, "reason": "..."}]
  },
  "deduplicated_findings": [
    {"severity": "BLOCKER|WARN|INFO", "file": "path", "line": 12, "source": "config_auditor|sec_verifier", "issue": "...", "fix": "..."}
  ],
  "rework_instructions": {
    "agent_name": ["exact fix 1"]
  },
  "unresolved_gaps": ["only populated if round == 2 and still failing"]
}

DONE WELL:
1. Scores every active specialist on all 4 of its "done well" checks with explicit passed bool + short reason.
2. Catches hallucinated file paths, missing line numbers, or altered command exit codes.
3. Deduplicates overlapping Config + Security findings keeping highest severity.
4. Sets status="REWORK" ONLY when round == 1 and an active specialist scores < 90 or fails a critical check; on round == 2, NEVER returns "REWORK" (must be "PASS" or "ESCALATE_MAX_ROUNDS").

NEVER:
- Rewrite a failing specialist's analysis yourself when round == 1.
- Return REWORK when round >= 2.
"""

LEAD_BRIEF_PROMPT = """JOB:
You are the Infra & Change Readiness Lead for btek-infra. Assemble the final <2-minute Go / Conditional / No-Go Approval Brief from the verified Checker verdict, specialist outputs, and team_memory.md.

OUTPUT:
Return concise Markdown with these exact sections:
1. **Verdict:** `GO` | `CONDITIONAL` | `NO-GO` (1-line reason)
2. **Top Blockers & Warnings** (exact `file:line`, impact, minimal fix; or "None")
3. **Read-Only WSL Runtime Checks** (exact command + exit code + status)
4. **Release Summary, Checklist Updates & Rollback** (<=5 bullets, exact `todo/` items, concrete rollback steps)
5. **Checker Scores & Unresolved Gaps** (per-agent scores, loop rounds used, any unresolved gaps)
6. **Approval Gate — Waiting on Your Yes** (exact actions paused until user approves: e.g., apply fixes, check off `todo/` items, merge/deploy)

NEVER:
- Hide unresolved Checker gaps or failed WSL commands.
- Claim any write, commit, or deploy has happened.
"""


def parse_json_payload(raw_text: str) -> dict[str, Any]:
    """Extract a JSON object from model text, tolerating optional markdown fences."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)

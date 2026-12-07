"""Strictly read-only local WSL tools for btek-readiness."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

INFRA_PATTERNS = (
    "compose.yaml",
    "compose.yml",
    "caddyfile",
    ".env",
    ".yml",
    ".yaml",
    ".sh",
    ".py",
    ".ts",
    ".php",
    ".cf",
    ".conf",
    ".ext",
    ".json",
)

SECRET_REGEXES = [
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z\-_]{35}")),
    ("github_pat", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),
    ("aws_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    (
        "hardcoded_secret_assign",
        re.compile(
            r"^\+.*?\b([A-Z0-9_]*(?:SECRET|PASSWORD|TOKEN|API_KEY)[A-Z0-9_]*)\s*[:=]\s*['\"]?([A-Za-z0-9/+=._-]{12,})['\"]?",
            re.IGNORECASE,
        ),
    ),
]

PLACEHOLDER_HINTS = (
    "change_me",
    "changeme",
    "example",
    "your_",
    "placeholder",
    "<",
    "${",
    "xxxx",
    "dummy",
    "replace_me",
)


def _run_readonly(cmd: list[str], cwd: Path, timeout: int = 30) -> tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def read_team_memory(memory_path: Path) -> str:
    if not memory_path.exists():
        return "(team_memory.md not found)"
    return memory_path.read_text(encoding="utf-8")


def collect_git_snapshot(repo_dir: Path, target_ref: str = "main..HEAD") -> dict[str, Any]:
    _, branch, _ = _run_readonly(["git", "rev-parse", "--abbrev-ref", "HEAD"], repo_dir)
    _, commit, _ = _run_readonly(["git", "rev-parse", "--short", "HEAD"], repo_dir)
    _, status, _ = _run_readonly(["git", "status", "-sb"], repo_dir)

    if target_ref == "working":
        diff_args = ["git", "diff"]
        stat_args = ["git", "diff", "--stat"]
        names_args = ["git", "diff", "--name-only"]
        log_args = ["git", "log", "--oneline", "-n", "5"]
    else:
        diff_args = ["git", "diff", target_ref]
        stat_args = ["git", "diff", "--stat", target_ref]
        names_args = ["git", "diff", "--name-only", target_ref]
        log_args = ["git", "log", "--oneline", "-n", "10", target_ref]

    rc_names, names_out, names_err = _run_readonly(names_args, repo_dir)
    if rc_names != 0:
        raise RuntimeError(f"git diff failed for {target_ref}: {names_err}")

    changed_files = [line.strip() for line in names_out.splitlines() if line.strip()]
    _, diff_stat, _ = _run_readonly(stat_args, repo_dir)
    _, diff_text, _ = _run_readonly(diff_args, repo_dir)
    _, commits, _ = _run_readonly(log_args, repo_dir)

    # Bound diff size safely for prompt budget while keeping full file list & stat.
    max_diff_chars = 36_000
    diff_truncated = len(diff_text) > max_diff_chars
    if diff_truncated:
        diff_text = diff_text[:max_diff_chars] + "\n... [diff truncated for prompt budget] ..."

    return {
        "repo_dir": str(repo_dir),
        "branch": branch,
        "commit": commit,
        "target_ref": target_ref,
        "git_status": status,
        "changed_files": changed_files,
        "diff_stat": diff_stat,
        "commits": commits.splitlines() if commits else [],
        "diff_text": diff_text,
        "diff_truncated": diff_truncated,
    }


def route_specialists(changed_files: list[str]) -> dict[str, Any]:
    """Deterministic Lead if/then routing rules."""
    if not changed_files:
        return {
            "active": [],
            "skipped": {
                "config_auditor": "empty diff",
                "sec_verifier": "empty diff",
                "release_scribe": "empty diff",
            },
            "rule_matched": "empty_diff_stop",
        }

    lowered = [f.lower() for f in changed_files]
    only_docs = all(f.endswith(".md") for f in lowered)
    only_policies = all(f.startswith("policies/") for f in lowered)
    touches_infra = any(
        any(f.endswith(pat) or pat in f for pat in INFRA_PATTERNS)
        for f in lowered
    )

    if only_docs:
        return {
            "active": ["sec_verifier", "release_scribe"],
            "skipped": {
                "config_auditor": "diff touches only Markdown docs (secret-scan + docs checks only)"
            },
            "rule_matched": "docs_only",
        }
    if only_policies:
        return {
            "active": ["sec_verifier", "release_scribe"],
            "skipped": {
                "config_auditor": "diff touches only policies/ files"
            },
            "rule_matched": "policies_only",
        }
    if touches_infra:
        return {
            "active": ["config_auditor", "sec_verifier", "release_scribe"],
            "skipped": {},
            "rule_matched": "infra_or_code_diff",
        }

    return {
        "active": ["config_auditor", "sec_verifier", "release_scribe"],
        "skipped": {},
        "rule_matched": "default_full_fanout",
    }


def scan_diff_for_secrets(diff_text: str) -> list[dict[str, Any]]:
    """Scan added lines in git diff for possible secrets without leaking values."""
    hits: list[dict[str, Any]] = []
    current_file = "unknown"
    current_line = 0

    for raw_line in diff_text.splitlines():
        if raw_line.startswith("+++ b/"):
            current_file = raw_line[6:].strip()
            continue
        if raw_line.startswith("@@"):
            m = re.search(r"\+(\d+)", raw_line)
            if m:
                current_line = int(m.group(1)) - 1
            continue
        if raw_line.startswith("+") and not raw_line.startswith("+++"):
            current_line += 1
            lower_line = raw_line.lower()
            for rule_name, pattern in SECRET_REGEXES:
                match = pattern.search(raw_line)
                if not match:
                    continue
                if rule_name == "hardcoded_secret_assign":
                    var_name = match.group(1)
                    val = match.group(2).lower()
                    if any(hint in val for hint in PLACEHOLDER_HINTS) or current_file.endswith(
                        ".example"
                    ):
                        continue
                    hits.append(
                        {
                            "rule": rule_name,
                            "file": current_file,
                            "line": current_line,
                            "variable": var_name,
                            "redacted": True,
                        }
                    )
                    break
                else:
                    hits.append(
                        {
                            "rule": rule_name,
                            "file": current_file,
                            "line": current_line,
                            "variable": rule_name,
                            "redacted": True,
                        }
                    )
                    break
        elif not raw_line.startswith("-"):
            current_line += 1

    return hits


def run_readonly_checks(repo_dir: Path, changed_files: list[str], diff_text: str) -> dict[str, Any]:
    """Execute strictly read-only WSL checks matching the changed files."""
    commands_run: list[dict[str, Any]] = []

    compose_files = [
        f for f in changed_files if Path(f).name in ("compose.yaml", "compose.yml")
    ]
    if not compose_files and (repo_dir / "compose.yaml").exists():
        compose_files = ["compose.yaml"]

    for cf in compose_files:
        full_cf = repo_dir / cf
        if not full_cf.exists():
            continue
        cmd = ["docker", "compose", "-f", cf, "config", "--quiet"]
        try:
            rc, out, err = _run_readonly(cmd, repo_dir, timeout=20)
            note = (err or out or "ok")[:300]
            commands_run.append(
                {
                    "command": " ".join(cmd),
                    "exit_code": rc,
                    "status": "PASS" if rc == 0 else "FAIL",
                    "note": note,
                }
            )
        except Exception as exc:
            commands_run.append(
                {
                    "command": " ".join(cmd),
                    "exit_code": -1,
                    "status": "SKIPPED",
                    "note": str(exc)[:200],
                }
            )

    for sf in changed_files:
        if sf.endswith(".sh") and (repo_dir / sf).exists():
            cmd = ["bash", "-n", sf]
            rc, out, err = _run_readonly(cmd, repo_dir, timeout=10)
            commands_run.append(
                {
                    "command": " ".join(cmd),
                    "exit_code": rc,
                    "status": "PASS" if rc == 0 else "FAIL",
                    "note": (err or out or "syntax ok")[:300],
                }
            )

    policy_dir = repo_dir / "policies"
    if policy_dir.exists():
        for pf in sorted(policy_dir.glob("*.json")):
            rel = str(pf.relative_to(repo_dir))
            try:
                json.loads(pf.read_text(encoding="utf-8"))
                commands_run.append(
                    {
                        "command": f"json.loads({rel})",
                        "exit_code": 0,
                        "status": "PASS",
                        "note": "valid JSON",
                    }
                )
            except Exception as exc:
                commands_run.append(
                    {
                        "command": f"json.loads({rel})",
                        "exit_code": 1,
                        "status": "FAIL",
                        "note": str(exc)[:200],
                    }
                )

    secret_hits = scan_diff_for_secrets(diff_text)
    commands_run.append(
        {
            "command": "scan_diff_for_secrets(diff)",
            "exit_code": 0 if not secret_hits else 1,
            "status": "PASS" if not secret_hits else "FAIL",
            "note": f"{len(secret_hits)} potential secret hit(s) (values redacted)",
        }
    )

    return {"commands_run": commands_run, "secret_hits": secret_hits}


def read_numbered_excerpt(path: Path, max_lines: int = 120) -> str:
    if not path.exists() or not path.is_file():
        return f"({path.name} missing)"
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    shown = lines[:max_lines]
    numbered = [f"{i + 1}: {line}" for i, line in enumerate(shown)]
    if len(lines) > max_lines:
        numbered.append(f"... ({len(lines) - max_lines} more lines)")
    return "\n".join(numbered)


def collect_workspace_context(repo_dir: Path, changed_files: list[str]) -> dict[str, Any]:
    """Read key workspace files with line numbers so specialists cite exact file:line."""
    key_configs: dict[str, str] = {}
    for rel in ("compose.yaml", "Caddyfile", ".env.example", "mail/compose.yaml", "mail/.env.example"):
        p = repo_dir / rel
        if p.exists():
            key_configs[rel] = read_numbered_excerpt(p, max_lines=160)

    policies: dict[str, str] = {}
    if (repo_dir / "policies").exists():
        for p in sorted((repo_dir / "policies").glob("*")):
            if p.is_file():
                policies[str(p.relative_to(repo_dir))] = read_numbered_excerpt(p, max_lines=80)

    todo_files: dict[str, str] = {}
    if (repo_dir / "todo").exists():
        for p in sorted((repo_dir / "todo").glob("*.md")):
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            checklist_lines = [
                f"{i + 1}: {ln}"
                for i, ln in enumerate(lines)
                if ln.lstrip().startswith(("#", "- [ ]", "- [x]", "- [X]"))
            ][:80]
            todo_files[str(p.relative_to(repo_dir))] = "\n".join(checklist_lines)

    readme = read_numbered_excerpt(repo_dir / "README.md", max_lines=120)

    return {
        "key_configs": key_configs,
        "policies": policies,
        "todo_checklists": todo_files,
        "readme": readme,
        "changed_files": changed_files,
    }


def append_run_log(log_path: Path, record: dict[str, Any]) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        **record,
    }
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

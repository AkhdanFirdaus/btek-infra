"""One-command CLI runner for the btek-readiness ADK 2.x graph."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from google.adk.runners import InMemoryRunner
from google.genai import types

from readiness_team.graph import DEFAULT_REPO_DIR, build_readiness_workflow


def _print_banner(title: str) -> None:
    print(f"\n{'=' * 72}\n{title}\n{'=' * 72}")


async def run_team(repo_dir: Path, target_ref: str, decision: str | None) -> int:
    if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        print(
            "ERROR: GEMINI_API_KEY is not set in this WSL environment.\n"
            "Set it in your own WSL shell (never paste keys in chat), e.g.:\n"
            "  export GEMINI_API_KEY='your-key'\n"
            "  ./readiness_team/run.sh main..HEAD",
            file=sys.stderr,
        )
        return 2

    workflow = build_readiness_workflow(repo_dir=repo_dir, target_ref=target_ref)
    runner = InMemoryRunner(node=workflow, app_name="btek_readiness")
    user_id = "local_engineer"
    session = await runner.session_service.create_session(
        app_name="btek_readiness", user_id=user_id
    )

    interrupt_call = None
    _print_banner(f"btek-readiness ADK 2.x Run | ref={target_ref}")

    async for ev in runner.run_async(
        user_id=user_id,
        session_id=session.id,
        new_message=types.Content(
            role="user",
            parts=[types.Part(text=f"Run readiness review for {target_ref}")],
        ),
    ):
        if ev.output is not None:
            print(f"[{ev.author}] output: {json.dumps(ev.output, ensure_ascii=False)[:600]}")
        if ev.content and ev.content.parts:
            for part in ev.content.parts:
                if getattr(part, "text", None):
                    print(f"\n--- [{ev.author}] ---\n{part.text}")
        if hasattr(ev, "get_function_calls"):
            for call in ev.get_function_calls():
                if call.name == "adk_request_input":
                    interrupt_call = call

    final_session = await runner.session_service.get_session(
        app_name="btek_readiness", user_id=user_id, session_id=session.id
    )
    verdict = final_session.state.get("checker_verdict", {})
    _print_banner("Checker Score Summary")
    print(json.dumps(verdict.get("scores", {}), indent=2))

    if interrupt_call is not None:
        _print_banner("HUMAN APPROVAL GATE PAUSED")
        print(interrupt_call.args.get("message", "Approval required."))
        if decision is None and sys.stdin.isatty():
            decision = input("Enter decision [approve / approve_with_edits / reject / skip]: ").strip()
        if decision and decision.lower() != "skip":
            resume_content = types.Content(
                role="user",
                parts=[
                    types.Part(
                        function_response=types.FunctionResponse(
                            id=interrupt_call.id,
                            name=interrupt_call.name,
                            response={"result": decision},
                        )
                    )
                ],
            )
            async for ev in runner.run_async(
                user_id=user_id,
                session_id=session.id,
                new_message=resume_content,
            ):
                if ev.output is not None:
                    print(f"[{ev.author}] resumed: {json.dumps(ev.output, ensure_ascii=False)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the btek-readiness ADK 2.x agent team.")
    parser.add_argument(
        "--ref",
        default="main..HEAD",
        help="Git diff ref (default: main..HEAD, or 'working' for unstaged diff)",
    )
    parser.add_argument(
        "--repo",
        default=str(DEFAULT_REPO_DIR),
        help="Path to local git repository (default: btek-infra root)",
    )
    parser.add_argument(
        "--decision",
        default=None,
        help="Optional non-interactive approval gate decision (approve|approve_with_edits|reject|skip)",
    )
    args = parser.parse_args()
    return asyncio.run(run_team(Path(args.repo), args.ref, args.decision))


if __name__ == "__main__":
    raise SystemExit(main())

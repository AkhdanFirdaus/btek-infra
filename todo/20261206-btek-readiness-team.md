# btek-readiness AI Agent Team Checklist

- [x] Create isolated WSL virtualenv (`readiness_team/.venv`) and install `google-adk` 2.x (`2.16.0`)
- [x] Verify installed ADK 2.x graph APIs (`Workflow`, `START`, `JoinNode`, `RequestInput`) and `gemini-4-neon` model ID
- [x] Create 5 Antigravity workspace skills under `.agents/skills/` (`infra-lead`, `config-auditor`, `sec-verifier`, `release-scribe`, `readiness-checker`)
- [x] Create `readiness_team/team_memory.md` and JSONL run logger (`readiness_team/logs/runs.jsonl`)
- [x] Build read-only local WSL tools (`git`, `docker compose config`, secret/policy scan, `todo/` reader)
- [x] Wire ADK 2.x `Workflow` graph (parallel fan-out, join, Checker rework loop capped at 2 rounds, HITL pause before any write)
- [x] Add one-command runner (`readiness_team/run.sh`) and unit self-checks (`readiness_team/test_graph.py`)
- [x] Run v1 end-to-end on real `btek-infra` `feat/mail` diff and inspect every node output and score
- [x] Schedule weekly improvement loop automation (Mondays 09:00 WIB, proposal-only)
- [ ] Iterate v2 and v3 from real run findings and compare versions side by side
- [ ] Launch: clean up, write README, push to new GitHub repo (on "ship it"), and deliver 7-day plan

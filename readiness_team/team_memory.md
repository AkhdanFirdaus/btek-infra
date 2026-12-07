# btek-readiness Team Memory

> Read by `infra-lead` before every run. Keep under 50 lines. Only append new lessons after explicit user approval.

## Repo Conventions
- Default runner is WSL2 at `/home/bteklabs/rnd/btek-infra` (`python3`, `docker`, `~/.bun/bin/bun`).
- Infrastructure core files: `compose.yaml`, `Caddyfile`, `.env.example`, `mail/`, `policies/`, `scripts/`, `todo/`.
- Never edit `todo/*.md` or repo files before human approval at the Lead gate.
- Never print raw secret values from `.env` or environment variables.

## Known False Positives & Calibration
- `.env.example` contains placeholder values (`CHANGE_ME`, `example.com`) — do not flag placeholders as leaked secrets unless they look like real keys/tokens.
- `Caddyfile` internal Docker service names (e.g., `roundcube:80`) are valid when matching service names in `compose.yaml`.

## Approved Weekly Lessons
- *(None yet — populated via the Monday 09:00 WIB weekly improvement loop after user approval.)*

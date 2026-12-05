# R9-A — re-verification of second-repo-audit findings F1–F11

Base: `main` at `f8fce38` (post-R8), plus the persisted-plan commit `6a865bb` (docs only, no code changes). Python 3.14 venv drift ("623 collected / 36 errors") is ignored as instructed; all checks below use the pinned Python 3.11 environment or repo files.

**Source limitation (stated, not invented):** the document containing F1–F11 is not present in the repository. `grep -rIn --exclude-dir=.git --exclude-dir=.venv --exclude-dir=.venv311 -E '\bF(1|2|...|11)\b' docs backend/*.md README* .github` returned only `docs/closure/PLAN_R9.md` (now archived as
`docs/archive/PLAN_R9.md`). Smart memory search (`claude_mem_search` for "second repo audit F1 F11 findings Helix-CX R8") returned "No observations found". F1, F2, F3, F4, F5, F6, F8 and F10 are reproduced from the descriptions written verbatim in `docs/closure/PLAN_R9.md`. F7, F9 and F11 have no description available; they are marked NOT VERIFIED (source unavailable), not guessed.

| ID | Finding (as described in PLAN_R9) | Status | Command run | Output / evidence |
| --- | --- | --- | --- | --- |
| F1 | mypy not runnable / not enforced | REPRODUCED | `grep -n -i mypy .github/workflows/ci.yml backend/pyproject.toml` | `backend/pyproject.toml:78: "mypy>=1.8.0"`, `backend/pyproject.toml:145:[tool.mypy]`; **no CI line** |
| F1 | — | REPRODUCED | `cd backend && .venv311/bin/mypy app` | `app/agents/contracts.py: error: Source file found twice under different module names: "contracts" and "app.agents.contracts"` … `Found 1 error in 1 file (errors prevented further checking)` |
| F2 | api/retention cannot reach external providers; `ecc-network` internal | REPRODUCED | `cd backend && env …stub… docker compose -f docker-compose.prod.yml config \| grep -A4 -E '^  (api\|retention\|db\|redis\|ollama):\|^networks:\|internal:'` | `api`, `retention`, `db`, `redis`, `ollama` each show `ecc-network: null`; `networks: ecc-network: driver: bridge, internal: true`. No egress network exists. |
| F3 | dead `./init-scripts` mount | REPRODUCED | `grep -n init-scripts backend/docker-compose.prod.yml backend/docker-compose.yml; ls -la backend/init-scripts` | `backend/docker-compose.prod.yml:39: - ./init-scripts:/docker-entrypoint-initdb.d:ro`; `backend/docker-compose.yml:18` same; `ls: cannot access 'backend/init-scripts': No such file or directory` |
| F4 | `UVICORN_WORKERS` ignored by CMD | REPRODUCED | `tail -3 backend/Dockerfile; grep -n UVICORN_WORKERS backend/Dockerfile` | `ENV … UVICORN_WORKERS=${WORKERS:-2}`; `CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]` — hard-coded `2`, ENV never consumed |
| F5 | stale "chat purge not implemented" comment | REPRODUCED | `grep -RIn --exclude-dir=__pycache__ -E 'not implemented\|purge' backend/app \| head -60` | `backend/app/core/config.py:627-630`: `the chat purge under the same per-tenant RLS; the purge is not implemented yet.` — but `backend/app/services/retention.py:461 _purge_chat_tenant`, `:714 chat = await _purge_chat_tenant(...)`, `:755 action="retention.chat_purge"` show it IS implemented |
| F6 | access-token window undocumented | REPRODUCED | `grep -n -i -E '30 minutes\|30 min\|ACCESS_TOKEN_EXPIRE\|access.token\|token lifetime' SECURITY.md THREAT_MODEL.md` | no matches (exit 1). `backend/docker-compose.prod.yml:68` sets `ACCESS_TOKEN_EXPIRE_MINUTES: ${...:-30}` |
| F8 | no single dated test-count source | REPRODUCED | `grep -RIn --exclude-dir=.git ... -E '1066 passed\|11 skipped\|test-count' docs .github README* …` | stale `903 passed, 11 skipped` in `.github/workflows/ci.yml:63`; `README.md:19` explicitly says no frozen count; several dated counts in `docs/closure/evidence.md` (`1061`, `1063`, `1066`) — no one canonical file |
| F10 | no dependabot.yml / CODEOWNERS | REPRODUCED | `find .github -maxdepth 2 -type f -print` | only `.github/workflows/ci.yml` |
| F7 | description unavailable | NOT VERIFIED | `grep … F7 …` / `claude_mem_search(…)` | no audit source in repo or memory; not guessed |
| F9 | description unavailable | NOT VERIFIED | same | same |
| F11 | description unavailable | NOT VERIFIED | same | same |

Reproduced: 8. Already fixed: 0. Not a finding: 0. Not verified (source unavailable): 3.

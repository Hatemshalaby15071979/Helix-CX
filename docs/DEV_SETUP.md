# Development setup (single bootstrap)

This repository has exactly **one** supported way to build a development
environment. Use it. Anything else (a hand-made `python -m venv` + `pip install
-e`, a system Python, a 3.12/3.13/3.14 interpreter) is drift and is the cause of
the "works on my machine" class of failures recorded as finding **F9**.

## Prerequisites

- [`uv`](https://docs.astral.sh/uv/) — it manages the Python toolchain and the
  locked environment.
- Python **3.11**. You do not need it pre-installed: `uv` can download a managed
  CPython 3.11 (`uv python install 3.11`).
- For the full test suite only: PostgreSQL 16 with `pgvector` and a real Redis.
  The quick checks below do not need them.

## Bootstrap

From the repository root:

```bash
cd backend
uv sync --frozen --extra dev --python 3.11
```

- `--frozen` installs exactly what `uv.lock` pins; it never re-resolves.
- `--extra dev` adds `pytest`, `ruff`, `mypy`, `selenium` and the rest of the
  development tools. Without it the test suite cannot even be collected.
- `--python 3.11` forces the interpreter. `pyproject.toml` declares
  `requires-python = ">=3.11"`, and CI runs 3.11, so 3.11 is the supported
  baseline. `uv` creates `backend/.venv` and pins it to 3.11.

If a `backend/.venv` already exists at the wrong version, `uv` recreates it.
You can also remove it first:

```bash
rm -rf backend/.venv
cd backend && uv sync --frozen --extra dev --python 3.11
```

## Verify the environment

```bash
scripts/dev_check.sh
```

It exits non-zero with a readable message when:

- `uv` is missing;
- `backend/.venv` is absent or is not Python 3.11;
- `backend/uv.lock` is out of sync with `backend/pyproject.toml`;
- the venv cannot `import app.main` or is missing `pytest` (dev extra not
  installed).

On success it prints `OK: environment ready`.

## Run the tests

```bash
cd backend
uv run --frozen pytest -q
```

The suite reads `TEST_DATABASE_URL` and `REDIS_URL_TEST`; when they are unset it
falls back to SQLite for the unit tests and skips the live-service tests. To run
the full suite against real services, point those variables at a PostgreSQL 16
(with `pgvector`) and a Redis, as CI does — see `docs/PHASE_8_OPERATIONS_RUNBOOK.md`
and the dated commands in `docs/closure/evidence.md`
(clean-room) for the exact role and database setup.

## What drift looks like

A `backend/.venv` built with Python 3.14 (the system interpreter) sitting next
to a `backend/.venv311` built with 3.11 is the F9 symptom. The 3.14 environment
is missing the locked dependencies and fails at import time with errors such as
`ImportError: cannot import name 'InsecureKeyLengthWarning' from 'jwt.warnings'`
or `ModuleNotFoundError: No module named 'selenium'`. The fix is always the
bootstrap above, not `pip install` into the stray environment.

Stray virtual environments are git-ignored (`.venv*/`, `venv*/`), so they can
never be committed by accident.

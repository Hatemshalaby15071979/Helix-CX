# GitHub repository hardening checklist (manual owner action)

This checklist is prepared for a repository owner. No repository settings were changed by this work. Record screenshots/exported settings and UTC review date in the owner's change record; never include secret values.

- [ ] Confirm repository visibility is **Private**; confirm access list is limited to named maintainers and reviewed.
- [ ] Protect `main`: require pull requests, require at least one independent approval where staffing permits, dismiss stale approvals after new commits, require conversation resolution, disallow force pushes and branch deletion.
- [ ] Require the exact current CI workflow/check name from a successful run on the current default branch; verify it covers lint, migrations, full tests, image/security checks; require branches to be up to date if operationally feasible.
- [ ] Restrict who can bypass protections; record explicit exception owners and review cadence.
- [ ] Enable secret scanning and push protection if available; review any existing alerts and rotate exposed credentials. Keep secret values out of issues, logs, artifacts and test output.
- [ ] Enable Dependabot alerts and security updates; configure grouped update PRs only if review coverage is adequate; require CI for dependency changes.
- [ ] Enable dependency graph and private vulnerability reporting if available.
- [ ] Review GitHub Actions permissions: default to read-only contents, grant write only to the job that requires it, pin third-party actions to verified full commit SHAs, and review workflow changes.
- [ ] Review environment protections and deployment approvals for production; keep production secrets scoped to protected environments.
- [ ] Verify audit log/access review, 2FA/SSO policy where available, and recovery-owner coverage.
- [ ] Re-check settings quarterly and after repository ownership or release-process changes.

**Evidence fields:** repository owner; UTC review date; visibility; required check name; branch-rule identifiers; secret-scanning state; Dependabot state; exceptions; reviewer; follow-up date. Mark unchecked items NOT VERIFIED; this checklist does not itself close deployment authorization.

# Phase 9 — Screen-Reader / Assistive-Technology Evidence and Manual Checklist

## What was actually executed
- **Screen reader:** Orca 50.3 (AT-SPI 2.60.4), launched with `orca --replace` and confirmed registered on the AT-SPI desktop.
- **Browser:** Google Chrome 158 (headless with `--force-renderer-accessibility`, `DISPLAY=:0`, Wayland session).
- **Method:** direct AT-SPI desktop inspection of Chrome's accessible tree while Orca was running.
- **Evidence:** `backend/evaluation/a11y/atspi_evidence.json` (login page tree), `atspi_workflow_evidence.json`.
- **Verified accessible objects on the login page:** `document web`, `heading` (تسجيل الدخول), labelled `entry` (البريد الإلكتروني), `password text` (كلمة المرور), labelled `entry` (المؤسسة), `button` (دخول), `landmark`, `form`, `notification`.
- **Verified:** Orca registered = true; Chrome accessible tree present = true.

## Limitation (explicit)
- Orca speech output was **not** captured or listened to; no human assistive-technology user session was performed.
- Driving form interactions through the Python AT-SPI interface (`queryEditableText`/`queryAction`) was attempted and failed with AttributeError in the available gi bindings; therefore authenticated-page screen-reader navigation was **not** driven via AT-SPI.
- Previously executed evidence (Phase 8) remains valid: axe-core on 5 pages, CDP accessibility tree names, keyboard-only workflows, skip link, focus order, RTL/LTR, reduced motion, text scaling.

**Conclusion: accessibility remains PARTIAL. Do not claim screen-reader acceptance.**

## Reproducible manual acceptance checklist (for a human operator)
Environment: desktop session with Orca (or NVDA/JAWS) + Chrome/Firefox, AT-SPI enabled.

| # | Workflow | Expected screen-reader result | PASS/FAIL/NA |
|---|---|---|---|
| 1 | Load `/login` | Page title announced; "تسجيل الدخول" heading; email/password/tenant labels announced | |
| 2 | Tab into email | "البريد الإلكتروني" announced; focus visible | |
| 3 | Tab into password | "كلمة المرور" announced as password | |
| 4 | Submit empty form | Validation message announced via live region | |
| 5 | Log in | Navigation to workspace announced; new page title | |
| 6 | Heading navigation (H) | Workspace headings announced in logical order | |
| 7 | Landmark navigation (D / R) | nav/main landmarks announced | |
| 8 | Workspace conversation list | Items announced with status and language | |
| 9 | Send a message via keyboard | Composer label announced; sending state announced; new message announced | |
| 10 | Agent activity update | Status changes announced without stealing focus | |
| 11 | Approval Center | Table headers/cells announced; approve/reject buttons named | |
| 12 | Approve with keyboard | Confirmation/durable state announced; no false success | |
| 13 | Supervisor dashboard | Metric cards announced; "not available" states clear | |
| 14 | Admin console | Role-gated content; no secret values ever announced | |
| 15 | Voice workspace | "Start/Stop/Interrupt" buttons named; state announced via role=status | |
| 16 | Language switch to English | Document language/direction change announced | |
| 17 | RTL layout | Reading order matches Arabic flow | |
| 18 | Barge-in / interruption | Interrupted status announced; stale audio not played | |

Required operator: trained screen-reader user. Record date, SR/browser versions, and defects. Until this checklist is completed by a human, status stays PARTIAL.

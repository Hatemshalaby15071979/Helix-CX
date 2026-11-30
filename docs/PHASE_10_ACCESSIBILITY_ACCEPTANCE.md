# Phase 10 — Accessibility Acceptance Evidence

## Scope and honesty statement
This document records the **strongest truthful** accessibility evidence available in this
environment. It does not claim a human screen-reader usability session or spoken
Orca output verification, neither of which was performed.

## Validation performed and evidence
| Validation | Method | Result | Evidence |
|---|---|---|---|
| Automated rules | axe-core 4.10.2 in real headless Chrome across 5 primary pages | PASS (no serious/critical button-name, image-alt, label violations) | `tests/test_phase8_accessibility.py`, Phase 7/8 runs |
| Keyboard-only workflows | Selenium Tab/Enter, login, skip link, focus order, nav | PASS | `test_keyboard_only_login_and_navigation`, `test_focus_visible_and_logical_order` |
| Browser accessibility tree | CDP `Accessibility.getFullAXTree` | PASS (accessible names for nav/language controls) | `test_accessible_names_in_ax_tree` |
| AT-SPI tree | Orca 50.3 registered + Chrome 158 `--force-renderer-accessibility`; direct AT-SPI desktop inspection | PASS for login page: heading, labelled entries, password text, button, landmark, form, notification | `backend/evaluation/a11y/atspi_evidence.json`, `atspi_workflow_evidence.json` |
| RTL/LTR | `documentElement.dir`, label consistency, layout assertions | PASS | `test_rtl_ltr_layout_and_text_scaling`, browser E2E |
| Text scaling 150% | computed horizontal overflow | PASS after fixing wrapping defects | `test_rtl_ltr_layout_and_text_scaling` |
| Reduced motion | CDP emulated media + computed transition | PASS | `test_reduced_motion_emulation` |
| Color contrast | axe `color-contrast` rule | PASS (automated only) | axe runs |
| Dynamic announcements | ARIA live region inspection | PARTIAL (DOM-level only, not spoken) | `test_live_regions_and_status_announcements` |
| Modal/focus management | structural review; no modal in primary screens | NOT RUN | no workflow to exercise |
| Actual Orca speech output | investigated: speech-dispatcher not running; `spd-say`/espeak-ng present | NOT RUN | no spoken announcement captured |
| Human screen-reader review | requires trained assistive-technology user | NOT RUN | checklist in `docs/PHASE_9_SCREEN_READER_CHECKLIST.md` |

## Defects found and fixed (Phases 8–10)
1. Skip link did not move focus: `<main>` lacked `tabindex="-1"` — fixed.
2. Focus outline overridden by Bootstrap: strengthened `:focus-visible` rules with `!important`.
3. 110px horizontal overflow at 150% text scaling: wrapping rules added for technical IDs/tables.
4. Inline `onclick`/`oninput` handlers blocked by CSP: converted to `data-*` + external listeners (browser E2E confirmed language switching).

## Limitations preventing PASS
- No human assistive-technology user session; no spoken Orca output captured.
- AT-SPI interaction API (`queryEditableText`/`queryAction`) could not drive authenticated workflows in the available gi bindings; AT-SPI evidence covers the login page tree only.
- Accessibility tree inspection (CDP/AT-SPI) is not proof of spoken output or human usability.
- No real-device responsive testing.

## Decision
**Accessibility status: PARTIAL.** Automated, keyboard and accessible-tree evidence is
strong; genuine screen-reader acceptance remains outstanding and is explicitly blocked on
a human assistive-technology session. Remaining human tasks are enumerated in the Phase 9
manual checklist (18 workflows).

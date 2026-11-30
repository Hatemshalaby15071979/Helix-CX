# Phase 8 — Accessibility Findings Matrix

Validation methods used: (1) automated axe-core 4.10.2 in real headless Chrome;
(2) keyboard-only Selenium workflows; (3) Chrome DevTools Protocol
`Accessibility.getFullAXTree` (the same tree screen readers consume);
(4) computed-style checks for focus, reduced motion, text scaling;
(5) RTL/LTR direction assertions.

**Screen reader:** Orca 50.3 is installed, but it cannot drive headless Chrome's
AT-SPI tree in this environment. No screen-reader acceptance is claimed.

| Requirement | Method | Result | Evidence | Defect / limitation | Remaining action |
|---|---|---|---|---|---|
| Accessible names for controls | axe + AX tree | PASS | `test_accessible_names_in_ax_tree`, axe recheck on 5 pages | none | manual SR review |
| Keyboard-only login/navigation | Selenium Tab/Enter | PASS | `test_keyboard_only_login_and_navigation` | none | manual SR review |
| Skip link activation | Selenium keyboard | PASS (after fix) | skip link focuses `#main-content` | main landmark lacked `tabindex="-1"` — fixed | none |
| Visible focus order | computed outline + tab sequence | PASS (after fix) | `test_focus_visible_and_logical_order` | focus outline was overridden — strengthened CSS with `!important` | none |
| Form labels / error association | axe (`label` rule) | PASS | axe recheck across pages | none | manual review |
| Dynamic HTMX status updates | ARIA live region inspection | PASS | `test_live_regions_and_status_announcements` | none | verify with real agent stream |
| Voice control status | role=status + aria-live | PASS | same test on `/voice` | none | real voice provider unavailable |
| RTL/LTR layouts | `documentElement.dir` assertions | PASS | `test_rtl_ltr_layout_and_text_scaling`, Phase 7 E2E | none | none |
| Text scaling 150% | computed overflow | PASS (after fix) | `test_rtl_ltr_layout_and_text_scaling` | 110px horizontal overflow — fixed with wrapping rules | real-device recheck |
| Color contrast | axe `color-contrast` rule | PASS | axe recheck | automated only | manual contrast review |
| Reduced motion | CDP emulated media + computed transition | PASS | `test_reduced_motion_emulation` | none | none |
| Modal focus management | static/structural | NOT RUN | no modal in current primary screens | no modal workflow to exercise | add test if modal introduced |
| Screen reader (Orca) | attempted AT-SPI | NOT RUN | Orca present, headless Chrome not AT-SPI accessible | environment limitation | run manual SR session on deployed UI |

Final status: **PARTIAL** — all automated and keyboard checks pass; manual
screen-reader and real-device review remain outstanding. This is intentional:
automated checks are not a substitute for assistive-technology review.

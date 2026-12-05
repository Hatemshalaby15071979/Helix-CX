# E2 accessibility self-test — owner script

> **Developer self-test, not a trained user's judgement.** A screen-reader
> specialist must still do an independent review for E2 to become
> `INDEPENDENTLY_SIGNED`. This guide produces `SELF-ASSESSED` at best, and only
> after **you** fill in the result table.

**Environment verified on this machine (2026-12-05):** Orca 50.3, AT-SPI2 2.60.4,
session Wayland (ubuntu), Firefox installed at `/usr/bin/firefox`.

## Before you start

1. Start the app and log in as `admin@example.com` (the E2E seed password is in
   `backend/tests/test_browser_e2e.py`; do not paste it into any document).
2. Set the interface language to Arabic (default) and leave it there for steps
   1–18. Repeat steps 3, 6 and 13 once in English if you want the LTR pass.
3. Start Orca with a debug log:

   ```bash
   orca --debug-file "$HOME/orca-e2e-$(date +%F).log" -r
   ```

   `--debug-file FILE` and `-r` (replace a running instance) are the flags this
   Orca build documents in `orca --help`. `--debug` writes a timestamped file
   instead, if you prefer.
4. Start recording **before** step 1:
   - Screen: GNOME's built-in recorder is `Ctrl+Alt+Shift+R` (Wayland). It
     writes to `~/Videos`. If your session has no recorder, check the pipeline
     with `gst-launch-1.0 pipewiresrc ! videoconvert ! autovideosink` before
     relying on it.
   - Audio: `ffmpeg -f pulse -i default "$HOME/orca-e2e-audio.wav"` in a second
     terminal. Stop with `q`. Verify the file has sound before you rely on it.
5. Keep Orca's speech on. Do not use the mouse except where a step says so.

## The 18 workflows

For each step: press `Tab` from the top of the page, listen, and act only with
the keyboard. Record **Pass** only if the spoken output matches the expectation
and the focus is visible.

| # | Page | Do this | Expected spoken output |
|---|---|---|---|
| 1 | `/login` | Tab through the form, type nothing, press Enter on the submit button | Field labels announced with their role ("edit text", "button"); the error message is announced, not only shown |
| 2 | `/` | Tab through the dashboard | Page heading announced first; skip link is the first stop and works |
| 3 | `/workspace` | Tab into the conversation list, move with arrow keys | List announced with item count; each item reads its subject and status |
| 4 | `/workspace/conversations/{id}` | Tab through the message region | Message author and text announced in order; live region announces new messages |
| 5 | same | Type a message, press the send button with Enter | Send confirmation announced; focus returns to the composer |
| 6 | `/customers` | Tab through the table | Column headers announced with each cell; row count announced |
| 7 | `/customers/new` | Fill one field, submit empty first | Required-field error announced and associated with the field |
| 8 | `/customers/{id}` | Tab through the detail | Heading is the customer name; sections announced |
| 9 | `/knowledge` | Tab through the document list | Document name, status and date announced per item |
| 10 | `/knowledge/new` | Tab to the form, open the file picker | File input announced as a button with its label |
| 11 | `/knowledge/search` | Type a query, submit | Result count announced; each result reads its title and snippet |
| 12 | `/knowledge/upload` | Choose a small file, submit | Progress and completion announced; errors announced |
| 13 | `/approvals` | Tab through pending approvals | Each row reads action, requester and status; decision buttons are reachable |
| 14 | `/approvals/{id}/decision` | Approve with the keyboard | Confirmation announced; the row updates without losing focus |
| 15 | `/supervisor` | Tab through the panel | Metrics read with labels, not bare numbers |
| 16 | `/voice` | Tab to the start control | State announced (idle / connecting / active / error) |
| 17 | `/voice/sessions/create` | Start a session, then stop it | Each state change announced once, not repeatedly |
| 18 | `/admin` | Tab through the admin page | No secret values in the reading order; tables announced with headers |

## Result table — you fill this in

| # | Pass / Fail | What Orca actually said | Where focus went | Notes |
|---|---|---|---|---|
| 1 | | | | |
| 2 | | | | |
| 3 | | | | |
| 4 | | | | |
| 5 | | | | |
| 6 | | | | |
| 7 | | | | |
| 8 | | | | |
| 9 | | | | |
| 10 | | | | |
| 11 | | | | |
| 12 | | | | |
| 13 | | | | |
| 14 | | | | |
| 15 | | | | |
| 16 | | | | |
| 17 | | | | |
| 18 | | | | |

## What to attach

- The filled table above (edit this file in a commit, or paste it into the
  evidence entry).
- The recording file name and duration.
- The Orca log: `$HOME/orca-e2e-<date>.log`. Do not attach it if it contains
  personal data; grep it for the page names instead.

## How E2 moves

| State | Condition |
|---|---|
| `OPEN` | today |
| `SELF-ASSESSED` | your filled table exists, the recording exists, and no step is an unexplained Fail |
| `INDEPENDENTLY_SIGNED` | a named screen-reader specialist repeats the pass and signs |

## Automated coverage that already exists

`pytest tests/test_phase8_accessibility.py tests/test_browser_e2e.py -q` runs
axe-core on five pages plus keyboard, focus-order, live-region, RTL/LTR and
reduced-motion checks in headless Chrome. It is evidence of the markup, not of
what a person hears. `pa11y` is not installed on this machine and was not run.

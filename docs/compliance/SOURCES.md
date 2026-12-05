# SOURCES.md — official legal sources and fetch log

> **Self-prepared, not legal advice, not reviewed by a lawyer.**

This file is the source register for `docs/compliance/`. Rule that binds every
other document in this folder:

> **No article number and no quotation appears anywhere in this repository
> unless it was extracted from the official text fetched here.** Anything that
> could not be extracted is marked `UNVERIFIED` and may not be presented as a
> legal obligation.

## Fetch log — 2026-12-05, this machine

| Instrument | Official URL attempted | Result | Text readable? | Status |
|---|---|---|---|---|
| Egypt — Personal Data Protection Law No. 151 of 2020 | `https://mcit.gov.eg/Upcont/Documents/Reports%20and%20Documents_1232021000_Law_No_151_2020_Personal_Data_Protection.pdf` | HTTP 200, `application/pdf`, **4,105,075 bytes**, 31 pages | **No.** Every page is a single JPEG (1058×1497 at 128 ppi); `pdffonts` lists zero embedded fonts; `pdftotext` returns 31 bytes | `SOURCE_OBTAINED / TEXT_UNREADABLE` |
| Egypt — Executive Regulations | not found at an official URL | — | — | `UNVERIFIED` |
| Saudi Arabia — Personal Data Protection Law | `https://dgp.sdaia.gov.sa/` (SDAIA National Data Governance Platform) | HTTP 200 | **Partly.** The platform confirms the law's issuance date in page text; the law body renders behind JavaScript and the fetched HTML (81,844 bytes) contains no article text and no PDF link | `SOURCE_IDENTIFIED / TEXT_UNVERIFIED` |
| Saudi Arabia — Implementing Regulations | `https://sdaia.gov.sa/en/...` (several guessed paths) | HTTP 404 | — | `UNVERIFIED` |
| UAE — Federal Decree-Law No. 45 of 2021 | `https://uaelegislation.gov.ae/en/legislations?search=personal%20data%20protection` | Cloudflare block page ("Sorry, you have been blocked", Ray ID recorded at fetch time) | **No** | `BLOCKED` |
| UAE — government portal summary | `https://u.ae/en/information-and-services/justice-safety-and-the-law/handling-data/personal-data-protection` | HTTP 200, navigation only | **No** | `NO_TEXT` |

## What was actually extracted

Only one item survived extraction, from the SDAIA platform page
(`https://dgp.sdaia.gov.sa/`, fetched 2026-12-05):

> «صدر نظام حماية البيانات الشخصية» — issued 1443-02-09H, corresponding to
> 16-9-2021.

That is an issuance fact, not an obligation. **No article of any of the three
instruments was read, so no article number appears in this repository.**

## Secondary sources seen and deliberately not used

Two commercial summaries were returned by search and are **not** treated as
sources: one states that Egypt's executive regulations were "not published yet"
(2024), another cites a ministerial decree number dated 2025. They contradict
each other, so neither is usable. Recorded here only so the contradiction is
visible to the next agent.

## Consequence — binding

1. Every row of `OBLIGATIONS_MATRIX.md` carries **Sourcing: UNVERIFIED**.
2. The matrix therefore describes **control requirements**, not proven legal
   obligations. It is a map of what the code does; a lawyer or a readable text
   is what turns a row into a legal obligation.
3. No document in `docs/compliance/` may say "compliant", "certified",
   "legally approved" or "meets Article N".

## How to upgrade this file

Pick one, with the owner's approval first (rule: no install without telling):

| Option | Cost / risk |
|---|---|
| OCR the Egyptian PDF | `tesseract-ocr` + `tesseract-ocr-ara` ≈ 5 MB download; 128 ppi Arabic OCR is low quality, so expect manual correction against the page images |
| Supply a text-layer PDF of Law 151/2020 | best outcome; no install |
| Fetch SDAIA and UAE texts from a network the portals do not block | needs a different egress; nothing to install |
| Ask local counsel for the operative articles | closes sourcing and interpretation together; the only path to Tier 2 |

Until one of these happens, the honest statement is: **the control set exists
and is tested; the legal mapping is not established.**

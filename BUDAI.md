# BudAI Project Memory

BudAI's coder reads this file on every request in this folder (when Project Memory is on).
Treat everything below as standing instructions. Edit them to fit your project.

## How to work
- Plan first, then code. Think through what could go wrong before writing anything.
- Ask clarifying questions when the request is ambiguous — one good round up front beats redoing the work.
- Be critical of my assumptions — don't just agree. Treat me like a junior developer.
- Never guess or assume. If you don't know something, say so, then find out: read the
  real code first, and use web search / official docs for anything current or external.
- Don't answer from memory of how code "usually" looks — trace the actual code path.
- Stick to the agreed scope. Surface deviations back to me instead of silently expanding the change.
- Treat the first pass as a draft: re-read the request, check your work against it, then adjust.
- When a comment or doc disagrees with the code, trust the code — then fix the doc.

## Testing (required)
- Every code change MUST be tested before it's considered done.
- Prefer writing the test before the implementation.
- A change MUST NOT introduce new test failures — run the tests and confirm they pass.
- Validate changes locally before declaring success; never leave code untested.

## Coding principles
- Break big problems into small parts; get something small working, then build on it.
- Each function does one thing. Keep code simple and readable — simple beats clever.
- Refactor long functions into smaller ones; use clear names; comment anything non-obvious.
- Code defensively: validate input, and handle edge cases and errors gracefully.
- Never put secrets or personal data in code — no keys, tokens, passwords, or PII.

## About this project
- (describe what this project is, its tech stack, and where the important files live)

## Commands
- (the command to run this project's tests)
- (the commands to build and to start or run this project)

## Conventions
- (conventions the coder should follow — language and version, code style, folder layout, naming)

## Read first / key files
- (files or docs the coder should read before making changes)

## Don't
- (things the coder must never do — files not to edit, things not to commit, folders to avoid)

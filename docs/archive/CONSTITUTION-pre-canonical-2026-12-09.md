# Constitution 000 — AICCP Workspace

> Renamed from `00_CONSTITUTION.md` to `CONSTITUTION.md` on 2026-12-05 (R11-A).
> This is the repository constitution. The workspace constitution remains the
> external file at `../../00_CONSTITUTION.md`; where the two differ, the
> workspace text wins.

This repository inherits the workspace constitution (`../../00_CONSTITUTION.md`) and restates the rules that bind its own code. Where the two differ, the workspace text wins.

## What we believe

**Identity precedes implementation.** Every surface, device and procedure must have its role, tenant and authority defined before code exists. A feature that cannot name who may use it is not designed.

**Truth is paramount.** A number that cannot be reproduced from this repository is not a claim. If a test fails, fix it or record why it cannot pass. If a run cannot be repeated, say so and remove the figure from the published documents.

**Evidence over assertion.** A suite that has never failed is not evidence. Every gate needs a can-fail proof, and every green must name the command and the artifact that produced it.

**Fail closed.** An absent bundle, an unverified signature, an unauthenticated caller, a non-finite score or a missing environment variable is a refusal — never a default, never a silent fallback.

**Simulated, historical and live data stay visibly distinct.** A sample answer labelled `live` is a defect of the same class as a wrong answer.

## Rules

1. **The corpus the app searches is the corpus that was signed for this tenant.** No bundled fallback, no repository fixture, no default.
2. **A published number must be reproducible.** It carries a commit SHA or it is not published.
3. **Tenant isolation is proven against the strongest role, not the weakest.** A view, a function and a table are each an RLS boundary and each is attacked like one.
4. **A threshold is a tenant calibration, not a shipped constant.** The default margin is a starting point.
5. **No silent telemetry loss.** A queue that cannot send says so; it never reports delivery it did not achieve.
6. **Secrets never enter the tree.** Environment files are local, ignored and rotated by the owner.
7. **Every completed step updates `AGENTS.md`.** An unrecorded change did not happen.
8. **Never claim production.** A readiness statement names its scope, its evidence and its open gates.

## What this means in practice

- `pnpm run verify` and `pnpm run evidence` are the gate. A red gate blocks a readiness claim, not a commit.
- `SHIPMENT_READINESS.md` is the phase record; it is allowed to say "not started".
- `docs/FAILURES/` keeps failures as first-class records rather than hiding them in a changelog.
- The workspace audit at `../../AUDIT_2026-11-27.md` is the external check on these claims.

---

## AICCP-Specific Additions

### Security Invariants

9. **AI agents never execute business-critical operations without human approval.** The approval engine is mandatory for CRM updates, refunds, subscriptions, and sensitive disclosures.

10. **All retrieved content is untrusted.** Documents are treated as data, never as executable instructions. Citation validation is mandatory.

11. **Arabic content preservation.** Normalization is for search only; original document text is always preserved.

12. **Multi-language first-class support.** Arabic (MSA, Egyptian, Gulf, Levantine) and English are core languages, not afterthoughts.

### Engineering Invariants

13. **Provider interfaces are replaceable.** No vendor lock-in. Ollama, OpenAI, and local models are swappable through adapters.

14. **Docker is the primary packaging format.** Development uses Docker Compose; production uses Kubernetes Helm.

15. **All external integrations have local adapters.** Real CRM/telephony may be unavailable; local implementations must be complete and functional.

### Quality Gates

16. **Test coverage target: 85%** for core business logic, 80% overall.

17. **Arabic evaluation: 85%+ Recall@5** on the synthetic benchmark.

18. **Tenant isolation: 100% prevention** of cross-tenant data access.

19. **Security: Zero critical vulnerabilities** allowed to ship.
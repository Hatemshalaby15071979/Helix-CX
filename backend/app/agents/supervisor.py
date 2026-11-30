"""Supervisor Agent: intent classification and bounded, validated delegation.

Routing is a server-side decision. An LLM may propose an intent, but the proposal
is untrusted and is validated against an allowlist, the caller's permissions,
and explicit delegation limits before any task is constructed.
"""

from __future__ import annotations

import re
import uuid

from app.agents.contracts import (
    AgentError,
    AgentErrorCode,
    AgentResult,
    AgentRole,
    AgentTask,
    SupervisorPlan,
)

# Server-owned intent allowlist. Unknown proposals fall back to the safe path.
INTENT_ALLOWLIST = frozenset(
    {
        "knowledge",
        "crm_inquiry",
        "general_support",
        "complaint",
        "combined",
    }
)
INTENT_TO_AGENTS: dict[str, tuple[AgentRole, ...]] = {
    "knowledge": (AgentRole.KNOWLEDGE, AgentRole.CUSTOMER_SUPPORT),
    "crm_inquiry": (AgentRole.CRM,),
    "general_support": (AgentRole.CUSTOMER_SUPPORT,),
    "complaint": (AgentRole.ESCALATION,),
    "combined": (AgentRole.CRM, AgentRole.KNOWLEDGE),
}

MAX_DELEGATIONS = 4
MAX_TASKS_PER_PLAN = 4

# Deterministic, bilingual keyword classification. This is the authoritative
# signal; an LLM proposal can only narrow/confirm it, never bypass it.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "complaint",
        re.compile(
            r"شكوى|تصعيد|مشكلة لم تحل|غاضب|مشرف|complaint|escalat|"
            r"unresolved|manager|human agent|speak to",
            re.I,
        ),
    ),
    (
        "crm_inquiry",
        re.compile(
            r"حسابي|طلباتي|حالتي|حالاتي|حالة طلبي|معلوماتي|فاتور|بياناتي|بيانات الحساب|"
            r"أدفع|الدفع|my account|my case|last support case|my order|customer record|"
            r"account details|bill|invoice|pay|payment",
            re.I,
        ),
    ),
    (
        "knowledge",
        re.compile(
            r"سياسة|استرجاع|ضمان|أوقات الخدمة|متاحة الآن|policy|refund|warranty|"
            r"service hours|available now",
            re.I,
        ),
    ),
]

CRM_CAPABILITY = "customer:read"
WRITE_CAPABILITY = "customer:write"


def detect_language(text: str) -> str:
    """Detect the customer's language, defaulting to Arabic (platform default)."""
    arabic = len(re.findall(r"[\u0600-\u06FF]", text or ""))
    latin = len(re.findall(r"[A-Za-z]", text or ""))
    if arabic == 0 and latin > 0:
        return "en"
    return "ar" if arabic >= latin else "en"


def classify_intent(message: str, *, proposed_intent: str | None = None) -> str:
    """Classify with server rules; accept only allowlisted LLM proposals."""
    text = message or ""
    detected = "general_support"
    for intent, pattern in _PATTERNS:
        if pattern.search(text):
            detected = intent
            break

    # Combined signals from both CRM and knowledge vocabulary.
    crm_hit = bool(_PATTERNS[1][1].search(text))
    knowledge_hit = bool(_PATTERNS[2][1].search(text))
    strong_billing = bool(re.search(r"فاتور|invoice|bill", text, re.I))
    strong_policy = bool(re.search(r"سياسة|policy|refund|استرجاع", text, re.I))
    if crm_hit and knowledge_hit:
        detected = "combined" if (strong_policy or not strong_billing) else "crm_inquiry"

    # A complaint signal dominates all others.
    if _PATTERNS[0][1].search(text):
        detected = "complaint"

    if proposed_intent and proposed_intent in INTENT_ALLOWLIST:
        # An allowlisted proposal may refine only when it doesn't weaken a
        # stronger mandatory signal (complaint / escalation).
        if detected not in {"complaint", "combined"}:
            detected = proposed_intent
    return detected


def _capabilities(role: AgentRole, principal_permissions: frozenset[str]) -> frozenset[str]:
    """Intersect the role's needs with the caller's verified permissions."""
    needed = {CRM_CAPABILITY} if role in {AgentRole.CRM, AgentRole.ESCALATION} else set()
    return frozenset(needed & set(principal_permissions))


def build_plan(
    *,
    message: str,
    conversation_id,
    tenant_id,
    requester_id,
    parent_execution_id,
    principal_permissions: frozenset[str],
    proposed_intent: str | None = None,
    existing_delegations: int = 0,
    seen_signatures: frozenset[tuple[str, str, str]] = frozenset(),
) -> SupervisorPlan:
    """Build a validated, bounded plan. Never raises for untrusted input."""
    intent = classify_intent(message, proposed_intent=proposed_intent)
    language = detect_language(message)
    if existing_delegations >= MAX_DELEGATIONS:
        return SupervisorPlan(
            intent=intent,
            language=language,
            tasks=[],
            requires_escalation=True,
            reason="delegation_limit",
        )

    tasks: list[AgentTask] = []
    for role in INTENT_TO_AGENTS.get(intent, INTENT_TO_AGENTS["general_support"]):
        if len(tasks) >= MAX_TASKS_PER_PLAN:
            break
        sig_seed = f"{parent_execution_id}:{role}:{intent}:{message[:4000]}"
        task = AgentTask(
            task_id=uuid.uuid5(uuid.NAMESPACE_URL, sig_seed),
            parent_execution_id=parent_execution_id,
            conversation_id=conversation_id,
            tenant_id=tenant_id,
            requester_id=requester_id,
            assigned_agent=role,
            intent=intent,
            validated_input={"message": message[:4000], "language": language},
            approved_capabilities=_capabilities(role, principal_permissions),
        )
        if task.signature() in seen_signatures:
            continue  # loop detection: do not re-delegate an identical task
        tasks.append(task)

    if not tasks:
        return SupervisorPlan(
            intent=intent,
            language=language,
            tasks=[],
            requires_escalation=True,
            reason="loop_detected",
        )
    return SupervisorPlan(intent=intent, language=language, tasks=tasks)


def failed_result(task: AgentTask, code: AgentErrorCode, detail: str) -> AgentResult:
    """A stable, user-safe failure result (no raw exception text)."""
    return AgentResult(
        agent=task.assigned_agent,
        task_id=task.task_id,
        status="failed",
        error=AgentError(code=code, detail=detail[:200]),
    )

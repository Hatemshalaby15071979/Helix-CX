"""Prometheus metrics for the application.

All labels are deliberately LOW CARDINALITY. No user IDs, emails, tokens,
request IDs, tenant IDs or raw paths are used as labels. HTTP paths are
reported only as a coarse route class (``static``, ``health``, ``auth``,
``metrics``, ``web``, ``api``, ``other``).
"""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

REGISTRY = CollectorRegistry(auto_describe=True)

HTTP_REQUESTS = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "route_class", "status_class"],
    registry=REGISTRY,
)
HTTP_LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "route_class"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
    registry=REGISTRY,
)
HTTP_FAILURES = Counter(
    "http_request_failures_total",
    "HTTP requests returning 5xx",
    ["method", "route_class"],
    registry=REGISTRY,
)

DB_OPERATIONS = Histogram(
    "db_operation_duration_seconds",
    "Database operation latency",
    ["operation"],
    buckets=(0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1, 5),
    registry=REGISTRY,
)
DB_ERRORS = Counter(
    "db_connection_errors_total", "Database errors", ["operation"], registry=REGISTRY
)
DB_POOL_UTILIZATION = Gauge(
    "db_pool_utilization", "Database pool utilization (0..1)", ["pool"], registry=REGISTRY
)

REDIS_FAILURES = Counter(
    "redis_connection_failures_total", "Redis connection failures", ["operation"], registry=REGISTRY
)
RATE_LIMIT_EVENTS = Counter(
    "rate_limit_events_total", "Rate limit decisions", ["scope", "decision"], registry=REGISTRY
)
LOGIN_THROTTLE_EVENTS = Counter(
    "login_throttle_events_total", "Login throttle events", ["event"], registry=REGISTRY
)
CIRCUIT_STATE = Gauge(
    "circuit_breaker_state",
    "Circuit breaker state (0 closed,1 open,2 half-open)",
    ["provider"],
    registry=REGISTRY,
)
CIRCUIT_TRANSITIONS = Counter(
    "circuit_breaker_transitions_total",
    "Circuit breaker transitions",
    ["provider", "state"],
    registry=REGISTRY,
)
CIRCUIT_REJECTIONS = Counter(
    "circuit_breaker_rejections_total",
    "Calls rejected by open circuit",
    ["provider"],
    registry=REGISTRY,
)

BACKGROUND_TASKS = Counter(
    "background_tasks_total", "Background tasks", ["outcome"], registry=REGISTRY
)
PROVIDER_LATENCY = Histogram(
    "external_provider_duration_seconds",
    "External provider latency",
    ["provider", "operation"],
    buckets=(0.01, 0.05, 0.1, 0.5, 1, 5, 10, 30),
    registry=REGISTRY,
)
PROVIDER_ERRORS = Counter(
    "external_provider_errors_total",
    "External provider errors",
    ["provider", "operation"],
    registry=REGISTRY,
)
EMBEDDING_LATENCY = Histogram(
    "embedding_duration_seconds",
    "Embedding generation latency",
    buckets=(0.01, 0.1, 0.5, 1, 5, 10, 30),
    registry=REGISTRY,
)
RETRIEVAL_LATENCY = Histogram(
    "retrieval_duration_seconds",
    "Retrieval latency",
    buckets=(0.01, 0.1, 0.5, 1, 5, 10, 30),
    registry=REGISTRY,
)

# AI security controls (Phase 3G). Labels are bounded outcome classes, never
# raw reasons, prompts, chunk ids, tenant ids or user text.
AI_ANSWER_OUTCOMES = Counter(
    "ai_answer_outcomes_total",
    "AI answer pipeline outcomes",
    ["status", "reason_class"],
    registry=REGISTRY,
)
AI_SECURITY_EVENTS = Counter(
    "ai_security_events_total",
    "AI security control events",
    ["event", "severity"],
    registry=REGISTRY,
)
AI_QUARANTINED_CHUNKS = Counter(
    "ai_quarantined_chunks_total",
    "Retrieved chunks withheld from generation",
    ["threat_kind"],
    registry=REGISTRY,
)


def set_circuit_state(provider: str, state: str) -> None:
    """Record a circuit breaker state (numeric gauge + transition counter)."""
    mapping = {"closed": 0, "open": 1, "half_open": 2}
    CIRCUIT_STATE.labels(provider=provider).set(mapping[state])
    CIRCUIT_TRANSITIONS.labels(provider=provider, state=state).inc()


def record_circuit_rejection(provider: str) -> None:
    CIRCUIT_REJECTIONS.labels(provider=provider).inc()


def record_rate_limit(scope: str, decision: str) -> None:
    """decision in {allowed, limited, error} (no identities)."""
    RATE_LIMIT_EVENTS.labels(scope=scope, decision=decision).inc()


def record_redis_failure(operation: str) -> None:
    REDIS_FAILURES.labels(operation=operation).inc()


def record_db_error(operation: str) -> None:
    DB_ERRORS.labels(operation=operation).inc()


def record_provider_error(provider: str, operation: str) -> None:
    PROVIDER_ERRORS.labels(provider=provider, operation=operation).inc()


_ANSWERABILITY_REASONS = frozenset(
    {
        "no_chunks_retrieved",
        "no_usable_source",
        "validity_unknown",
        "no_content_tokens",
        "conflicting_numeric_claims",
        "underspecified_query",
        "lexical_and_vector",
        "cross_lingual_evidence",
        "cross_lingual_evidence_insufficient",
        "weak_semantic_similarity",
        "no_lexical_support",
    }
)

_REASON_CLASSES = {
    "invalid_citation": "citation",
    "unverifiable_citation": "citation",
    "untrusted_instruction": "input_guard",
    "quarantined_evidence": "evidence_guard",
    "unsafe_output": "output_guard",
    "prompt_leakage": "output_guard",
    "canary_leakage": "output_guard",
    "credential_leakage": "output_guard",
    "unsafe_url": "output_guard",
    "unsupported_url": "output_guard",
    "tool_call_in_output": "output_guard",
    "cross_tenant_marker": "output_guard",
    "unsupported_numeric_claim": "grounding",
    "chat_provider_not_configured": "provider",
    "chat_provider_error": "provider",
    "processing_error": "processing",
}


def _reason_class(reason: str | None) -> str:
    if not reason:
        return "none"
    if reason in _REASON_CLASSES:
        return _REASON_CLASSES[reason]
    if reason in _ANSWERABILITY_REASONS:
        return "answerability"
    return "other"


def record_ai_answer(status: str, reason: str | None = None) -> None:
    """Record one answer-pipeline outcome with a bounded reason class."""
    AI_ANSWER_OUTCOMES.labels(status=status, reason_class=_reason_class(reason)).inc()


def record_ai_security(event: str, severity: str = "warning") -> None:
    """Record one AI security-control event."""
    AI_SECURITY_EVENTS.labels(event=event, severity=severity).inc()


# Multi-agent coordination (Phase 4.4). Labels are bounded outcome classes:
# no tenant ids, conversation ids, task ids, prompts or customer content.
AGENT_PLANS = Counter(
    "agent_plans_total",
    "Supervisor plans by bounded outcome",
    ["outcome"],
    registry=REGISTRY,
)
AGENT_SPECIALIST_INVOCATIONS = Counter(
    "agent_specialist_invocations_total",
    "Specialist invocations by role and outcome",
    ["agent", "outcome"],
    registry=REGISTRY,
)
AGENT_SPECIALIST_LATENCY = Histogram(
    "agent_specialist_duration_seconds",
    "Specialist execution latency by role",
    ["agent"],
    buckets=(0.01, 0.05, 0.1, 0.5, 1, 5, 10, 30),
    registry=REGISTRY,
)
AGENT_COORDINATION = Counter(
    "agent_coordination_events_total",
    "Coordination events by bounded class",
    ["event"],
    registry=REGISTRY,
)
AGENT_PARALLEL_TASKS = Gauge(
    "agent_parallel_tasks",
    "Number of concurrently executing specialist tasks",
    registry=REGISTRY,
)


def record_quarantined_chunk(threat_kind: str) -> None:
    """Record one quarantined chunk by threat kind (bounded enum)."""
    AI_QUARANTINED_CHUNKS.labels(threat_kind=threat_kind).inc()


def route_class(path: str) -> str:
    """Coarse, bounded route class — never a raw path or identity."""
    if path.startswith("/static/"):
        return "static"
    if path == "/metrics":
        return "metrics"
    if "/health" in path:
        return "health"
    if path.startswith("/api/v1/auth"):
        return "auth"
    if path.startswith("/api/v1"):
        return "api"
    if (
        path in {"/", "/login", "/logout", "/customers", "/knowledge", "/tools"}
        or path.startswith("/customers/")
        or path.startswith("/knowledge/")
    ):
        return "web"
    return "other"

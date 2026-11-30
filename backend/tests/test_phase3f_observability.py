"""Phase 3F-A/D: Prometheus metrics + OpenTelemetry tracing tests."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.main import app
from app.observability.metrics import (
    HTTP_FAILURES,
    HTTP_LATENCY,
    HTTP_REQUESTS,
    REGISTRY,
    record_db_error,
    record_redis_failure,
    route_class,
    set_circuit_state,
)
from app.observability.tracing import configure_tracing, get_tracer, is_enabled


async def _client(**headers):
    return AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver", headers=headers
    )


# ---------------- A: metrics ----------------
def test_metrics_registered():
    names = {m.name for m in REGISTRY.collect()}
    assert "http_requests" in names or "http_requests_total" in names
    assert "http_request_duration_seconds" in names
    assert "http_request_failures" in names or "http_request_failures_total" in names
    assert "db_operation_duration_seconds" in names
    assert "redis_connection_failures" in names or "redis_connection_failures_total" in names
    assert "rate_limit_events" in names or "rate_limit_events_total" in names
    assert "circuit_breaker_state" in names
    assert "external_provider_duration_seconds" in names
    assert "embedding_duration_seconds" in names
    assert "retrieval_duration_seconds" in names


def test_low_cardinality_route_classes():
    for p in (
        "/api/v1/auth/token",
        "/api/v1/customers/aaaaaaaa",
        "/static/x.js",
        "/metrics",
        "/api/v1/health",
    ):
        assert len(route_class(p)) < 20
    assert route_class("/api/v1/customers/<uuid>") == "api"
    assert route_class("/static/vendor/htmx.min.js") == "static"


def test_no_identity_labels_in_metrics():
    # Counter label names must never be identity-bearing
    for metric in REGISTRY.collect():
        labels = set(metric.samples[0].labels.keys()) if metric.samples else set()
        assert not (labels & {"user_id", "email", "tenant_id", "request_id", "token", "ip", "path"})
        assert not any("raw_path" in x for x in labels)


def test_error_recording_does_not_raise():
    record_db_error("query")
    record_redis_failure("get")
    set_circuit_state("ollama", "half_open")
    set_circuit_state("ollama", "closed")
    HTTP_FAILURES.labels(method="GET", route_class="api").inc()
    HTTP_LATENCY.labels(method="GET", route_class="api").observe(0.01)


@pytest.mark.asyncio
async def test_http_instrumentation_records_request(monkeypatch):
    monkeypatch.setattr(settings, "METRICS_REQUIRE_AUTH", False)
    before = HTTP_REQUESTS.labels(
        method="GET", route_class="health", status_class="2xx"
    )._value.get()
    async with await _client() as c:
        r = await c.get("/api/v1/health")
    assert r.status_code == 200
    after = HTTP_REQUESTS.labels(
        method="GET", route_class="health", status_class="2xx"
    )._value.get()
    assert after > before


@pytest.mark.asyncio
async def test_metrics_endpoint_default_requires_auth(monkeypatch):
    monkeypatch.setattr(settings, "METRICS_REQUIRE_AUTH", True)
    monkeypatch.setattr(settings, "METRICS_AUTH_TOKEN", "test-metrics-token")
    async with await _client() as c:
        r = await c.get("/metrics")
    assert r.status_code == 404
    async with await _client(**{"x-metrics-token": "test-metrics-token"}) as c:
        r = await c.get("/metrics")
    assert r.status_code == 200
    assert b"http_requests_total" in r.content


@pytest.mark.asyncio
async def test_metrics_endpoint_disabled(monkeypatch):
    monkeypatch.setattr(settings, "METRICS_ENABLED", False)
    async with await _client() as c:
        r = await c.get("/metrics")
    assert r.status_code == 404


# ---------------- D: tracing ----------------
def _reset_tracer_provider():
    from opentelemetry import trace

    trace._TRACER_PROVIDER = None


def test_disabled_telemetry_mode(monkeypatch):
    _reset_tracer_provider()
    monkeypatch.setattr(settings, "OTEL_ENABLED", False)
    from app.observability import tracing

    tracing._started = False
    assert configure_tracing() is False
    assert is_enabled() is False
    tracer = get_tracer("test")
    with tracer.start_as_current_span("test-span") as span:
        assert span is not None


def test_tracer_creates_span_when_enabled(monkeypatch):
    from app.observability import tracing

    _reset_tracer_provider()
    monkeypatch.setattr(settings, "OTEL_ENABLED", True)
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    monkeypatch.setattr(tracing, "_exporter", lambda: InMemorySpanExporter())
    tracing._started = False
    assert configure_tracing() is True
    with get_tracer("test").start_as_current_span("unit-span") as span:
        assert span.get_span_context().trace_id != 0
    # reset for other tests
    monkeypatch.setattr(settings, "OTEL_ENABLED", False)
    tracing._started = False


def test_otel_security_settings_are_config_only():
    fields = set(type(settings).model_fields)
    for f in (
        "OTEL_ENABLED",
        "OTEL_SERVICE_NAME",
        "OTLP_ENDPOINT",
        "OTEL_EXPORTER_OTLP_PROTOCOL",
        "OTEL_TRACES_SAMPLER",
        "OTEL_TRACES_SAMPLER_ARG",
        "OTEL_EXPORT_TIMEOUT_MS",
        "OTEL_EXPORTER_OTLP_HEADERS",
    ):
        assert f in fields
    assert "http://localhost:4318" not in str(settings.OTLP_ENDPOINT)

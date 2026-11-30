"""OpenTelemetry tracing configuration (disabled by default).

Tracing is opt-in: no hardcoded collector, no credentials, no secrets in
attributes. W3C Trace Context is propagated. Instrumentation is registered at
startup once. A successful OTLP export is NOT claimed without a collector.
"""

from __future__ import annotations

import logging

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.core.config import settings

_log = logging.getLogger(__name__)
_started = False


def _sampler():
    from opentelemetry.sdk.trace.sampling import ALWAYS_ON, ParentBased, TraceIdRatioBased

    name = settings.OTEL_TRACES_SAMPLER.lower()
    if name in {"always_on", "always-on"}:
        return ALWAYS_ON
    if name in {"always_off", "always-off"}:
        from opentelemetry.sdk.trace.sampling import ALWAYS_OFF

        return ALWAYS_OFF
    try:
        ratio = float(settings.OTEL_TRACES_SAMPLER_ARG)
    except ValueError:
        ratio = 1.0
    return ParentBased(TraceIdRatioBased(ratio))


def _exporter():
    protocol = settings.OTEL_EXPORTER_OTLP_PROTOCOL.lower()
    headers: dict[str, str] = {}
    raw = settings.OTEL_EXPORTER_OTLP_HEADERS.strip()
    if raw:
        # k=v,k2=v2 ; values are treated as opaque secrets and never logged
        for part in raw.split(","):
            if "=" in part:
                k, v = part.split("=", 1)
                headers[k.strip()] = v.strip()
    if protocol in {"http/protobuf", "http/proto", "http"}:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        return OTLPSpanExporter(
            endpoint=settings.OTLP_ENDPOINT or None,
            headers=headers or None,
            timeout=settings.OTEL_EXPORT_TIMEOUT_MS / 1000,
        )
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

    return OTLPSpanExporter(
        endpoint=settings.OTLP_ENDPOINT or None,
        headers=headers or None,
        timeout=settings.OTEL_EXPORT_TIMEOUT_MS / 1000,
    )


def configure_tracing() -> bool:
    """Initialise OTel once. Returns True when enabled + provider installed."""
    global _started
    if _started:
        return trace.get_tracer_provider().__class__.__name__ != "NoOpTracerProvider"
    _started = True
    if not settings.OTEL_ENABLED:
        # Do not install a provider: OTel allows set_tracer_provider only once.
        _log.info("Telemetry disabled (OTEL_ENABLED=false); no exporter configured")
        return False

    provider = TracerProvider(
        resource=Resource.create({"service.name": settings.OTEL_SERVICE_NAME}),
        sampler=_sampler(),
    )
    try:
        provider.add_span_processor(BatchSpanProcessor(_exporter()))
    except Exception as exc:  # exporter config failure: do not break app startup
        _log.error("OTLP exporter configuration failed; tracing disabled: %s", type(exc).__name__)
        return False
    trace.set_tracer_provider(provider)

    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        from opentelemetry.instrumentation.redis import RedisInstrumentor
        from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

        FastAPIInstrumentor().instrument()
        SQLAlchemyInstrumentor().instrument()
        RedisInstrumentor().instrument()
        HTTPXClientInstrumentor().instrument()
    except Exception as exc:
        _log.warning("Optional OTel instrumentation unavailable: %s", type(exc).__name__)
    return True


def get_tracer(name: str = "aiccp"):
    return trace.get_tracer(name)


def get_tracer_provider_class() -> str:
    return trace.get_tracer_provider().__class__.__name__


def is_enabled() -> bool:
    return (
        settings.OTEL_ENABLED and _started and get_tracer_provider_class() != "NoOpTracerProvider"
    )

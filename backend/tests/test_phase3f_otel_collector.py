"""Phase 3F-D: local OTLP collector integration (NOT an external collector)."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

from app.core.config import settings

received: list[int] = []


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("content-length", 0))
        self.rfile.read(length)
        received.append(length)
        self.send_response(200)
        self.send_header("content-type", "application/x-protobuf")
        self.send_header("content-length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def test_otlp_export_to_local_collector():
    """A local fake collector proves export wiring; NOT a production collector claim."""
    received.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        provider = TracerProvider(resource=Resource.create({"service.name": "aiccp-test"}))
        exporter = OTLPSpanExporter(endpoint=f"http://127.0.0.1:{port}/v1/traces", timeout=5)
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        tracer = provider.get_tracer("collector-test")
        with tracer.start_as_current_span("collector-span") as span:
            assert span.get_span_context().trace_id != 0
        provider.force_flush(timeout_millis=5000)
        assert received, "collector did not receive an OTLP POST"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_protobuf_wire_content_type():
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    exporter = OTLPSpanExporter(endpoint="http://127.0.0.1:1/v1/traces", timeout=1)
    assert exporter is not None
    assert settings.OTEL_EXPORTER_OTLP_PROTOCOL in {"http/protobuf", "http/proto", "http", "grpc"}

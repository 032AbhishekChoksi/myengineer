"""OpenTelemetry tracing and Prometheus metrics with bounded label cardinality."""

from __future__ import annotations

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import TraceIdRatioBased
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from starlette.responses import Response

from app.config import Settings

# Bounded-cardinality Prometheus metrics (never put user_id or task_id in labels)
TASKS_TOTAL = Counter(
    "myengineer_tasks_total", "Total tasks by intent and final status", ["intent", "status"]
)
TASK_DURATION_SECONDS = Histogram(
    "myengineer_task_duration_seconds", "Task duration in seconds", ["intent"]
)
QUEUE_DEPTH = Gauge("myengineer_queue_depth", "Current queued tasks")
LEASE_LOSSES_TOTAL = Counter("myengineer_lease_losses_total", "Expired worker leases recovered")
LLM_REQUESTS_TOTAL = Counter(
    "myengineer_llm_requests_total",
    "LLM calls by provider, model, and status",
    ["provider", "model", "status"],
)
LLM_TOKENS_TOTAL = Counter("myengineer_llm_tokens_total", "LLM tokens", ["provider", "direction"])
TOOL_ERRORS_TOTAL = Counter("myengineer_tool_errors_total", "Tool execution errors", ["tool_name"])
RATE_LIMIT_REJECTS_TOTAL = Counter(
    "myengineer_rate_limit_rejects_total", "Rate limit rejections", ["bucket"]
)
AUTH_FAILURES_TOTAL = Counter(
    "myengineer_auth_failures_total", "Authentication failures", ["reason"]
)
WS_CONNECTIONS_ACTIVE = Gauge("myengineer_ws_connections_active", "Active WebSocket connections")


def configure_observability(app: FastAPI, settings: Settings) -> None:
    """Configure OpenTelemetry tracing (no prompts/code/secrets in spans)."""
    if not settings.otel_enabled:
        return
    resource = Resource.create(
        {"service.name": "myengineer-api", "service.version": settings.app_version}
    )
    provider = TracerProvider(
        resource=resource,
        sampler=TraceIdRatioBased(max(0.0, min(1.0, settings.otel_sample_rate))),
    )
    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(app)


def metrics_response() -> Response:
    """Render Prometheus metrics exposition format."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

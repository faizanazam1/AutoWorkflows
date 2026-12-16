"""Builds the trace and metric providers from the standard OTEL_* environment variables only.

The rule is the same for both signals (spec "Exporters"): an OTLP exporter is installed when the
signal's endpoint is set and non-empty, the signal-specific variable or the generic one:
  traces:  OTEL_EXPORTER_OTLP_TRACES_ENDPOINT or OTEL_EXPORTER_OTLP_ENDPOINT
  metrics: OTEL_EXPORTER_OTLP_METRICS_ENDPOINT or OTEL_EXPORTER_OTLP_ENDPOINT
When neither is set, the signal has no exporter: traces get no provider (the Worker emits no
spans) and metrics stay on the no-op instruments of infra/metrics.py. No AW-specific setting is
involved. The OTLP exporters read the rest of their configuration (headers, protocol, service
name, intervals) from the same OTEL_* variables themselves, so an OTLP backend needs only env vars.
"""

import os
from dataclasses import dataclass

from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from autoworkflows.infra.tracing import new_tracer_provider

GENERIC_ENDPOINT = "OTEL_EXPORTER_OTLP_ENDPOINT"
TRACES_ENDPOINT = "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"
METRICS_ENDPOINT = "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT"


def _endpoint_set(signal_variable: str, environ: dict[str, str]) -> bool:
    """True when the signal's variable, or the generic one, holds a non-empty value. An empty
    value counts as unset, as the OpenTelemetry specification says."""
    return bool(
        environ.get(signal_variable, "").strip() or environ.get(GENERIC_ENDPOINT, "").strip()
    )


def traces_enabled(environ: dict[str, str] | None = None) -> bool:
    return _endpoint_set(TRACES_ENDPOINT, dict(os.environ) if environ is None else environ)


def metrics_enabled(environ: dict[str, str] | None = None) -> bool:
    return _endpoint_set(METRICS_ENDPOINT, dict(os.environ) if environ is None else environ)


@dataclass(frozen=True)
class Telemetry:
    """The providers to hand to the Worker and the metrics module. Each is None when its
    signal's OTEL_* endpoint is unset."""

    tracer_provider: TracerProvider | None
    meter_provider: MeterProvider | None

    def shutdown(self) -> None:
        """Flush what is buffered and stop the exporters. Call once, at process shutdown."""
        if self.tracer_provider is not None:
            self.tracer_provider.shutdown()
        if self.meter_provider is not None:
            self.meter_provider.shutdown()


def build_telemetry(environ: dict[str, str] | None = None) -> Telemetry:
    """Providers for the signals whose OTEL_* endpoint is set. Nothing is installed globally."""
    tracer_provider: TracerProvider | None = None
    if traces_enabled(environ):
        tracer_provider = new_tracer_provider(BatchSpanProcessor(OTLPSpanExporter()))
    meter_provider: MeterProvider | None = None
    if metrics_enabled(environ):
        reader = PeriodicExportingMetricReader(OTLPMetricExporter())
        meter_provider = MeterProvider(metric_readers=[reader])
    return Telemetry(tracer_provider=tracer_provider, meter_provider=meter_provider)

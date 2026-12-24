"""HTML panel of the operational context."""

from collections import defaultdict
from functools import cache

from jinja2 import Environment, PackageLoader, StrictUndefined, Template

from ...kernel.serialization import iso, to_json, without_none
from ..responses import AttemptSummary, OperationalContext, Telemetry

_TELEMETRY_DETAIL = {
    "log": ("level", "message", "context", "traceId", "data"),
    "metric": ("metricKind", "name", "value", "traceId", "tags"),
    "span": ("spanName", "status", "traceId", "attributes", "errorMessage"),
}


def render_operational_panel(context: OperationalContext) -> str:
    services: defaultdict[str, list[Telemetry]] = defaultdict(list)
    for event in context.telemetry_events:
        services[event.service_name].append(event)
    return _template().render(context=context, services=services)


@cache
def _template() -> Template:
    environment = Environment(
        loader=PackageLoader("document_parser.api.http"),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    environment.filters |= {
        "iso": iso,
        "pretty": lambda value: to_json(value, indent=2),
        "versions": _versions,
        "error": _error,
        "detail": _telemetry_detail,
    }
    return environment.get_template("operational_panel.html")


def _versions(attempt: AttemptSummary) -> dict[str, object]:
    return without_none(
        {
            "pipelineVersion": attempt.pipeline_version,
            "promptVersion": attempt.prompt_version,
            "modelVersion": attempt.model_version,
            "normalizationVersion": attempt.normalization_version,
            "latencyMs": attempt.latency_ms,
        }
    )


def _error(attempt: AttemptSummary) -> dict[str, object]:
    return without_none({"errorCode": attempt.error_code, "errorDetails": attempt.error_details})


def _telemetry_detail(event: Telemetry) -> dict[str, object]:
    document = event.to_document()
    return {key: document[key] for key in _TELEMETRY_DETAIL[event.kind] if key in document}

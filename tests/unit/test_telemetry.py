import json
import logging

from opentelemetry.sdk.trace import TracerProvider

from telemetry import JsonFormatter


def record(**extra):
    logger = logging.getLogger("prueba")
    return logger.makeRecord("prueba", logging.INFO, "", 0, "hola %s", ("ñ",), None, extra=extra)


def test_log_is_one_json_line_with_its_fields():
    line = JsonFormatter().format(record(region="ERCO"))
    entry = json.loads(line)
    assert "\n" not in line
    assert (entry["message"], entry["level"], entry["region"]) == ("hola ñ", "INFO", "ERCO")
    assert "trace_id" not in entry


def test_log_inside_a_trace_carries_its_id():
    with TracerProvider().get_tracer("prueba").start_as_current_span("x") as span:
        entry = json.loads(JsonFormatter().format(record()))
    assert entry["trace_id"] == f"{span.get_span_context().trace_id:032x}"

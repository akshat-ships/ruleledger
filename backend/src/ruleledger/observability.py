"""Structured logs and metrics that never carry customer content.

Every log line is one JSON object: time, level, event, and only allow-listed fields with scalar values. Free text
(questions, rule text, file names, exception messages, tokens) has no field to go into, so it cannot leak through
logs by accident. Metrics are written as CloudWatch Embedded Metric Format lines on stdout: CloudWatch Logs turns
them into metrics with no extra permissions, and anywhere else they are ordinary JSON log lines.
"""

from datetime import UTC, datetime
import json
import logging
import sys
import time

# The only keys a log line may carry. Values must be numbers, booleans or short identifiers.
FIELDS = frozenset({'organization_id', 'workspace_id', 'request_id', 'method', 'route', 'status', 'duration_ms', 'stage',
                    'outcome', 'error', 'lane', 'attempts', 'job_kind', 'count'})
_IDENTIFIER_LIMIT = 120


def _clean(fields: dict) -> dict:
    out = {}
    for key, value in fields.items():
        if key not in FIELDS or value is None:
            continue
        if isinstance(value, bool) or isinstance(value, (int, float)):
            out[key] = value
        elif isinstance(value, str) and len(value) <= _IDENTIFIER_LIMIT and '\n' not in value:
            out[key] = value
    return out


class JsonFormatter(logging.Formatter):
    """One JSON object per line. The message must be a fixed event name; arguments and exceptions are dropped."""

    def format(self, record):
        line = {'time': datetime.fromtimestamp(record.created, UTC).isoformat(timespec='milliseconds'), 'level': record.levelname,
                'logger': record.name, 'event': record.msg if isinstance(record.msg, str) else 'unknown'}
        line.update(_clean(getattr(record, 'fields', {}) or {}))
        if record.exc_info and record.exc_info[0] is not None:
            line['error'] = record.exc_info[0].__name__  # the class only: messages and tracebacks can hold content
        return json.dumps(line, separators=(',', ':'))


def configure_logging(level=logging.INFO):
    """JSON logs on stdout for the API and workers (container log drivers collect stdout)."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for noisy in ('uvicorn.access',):  # replaced by the API's own access event, which has no query strings
        logging.getLogger(noisy).disabled = True


def event(logger: logging.Logger, name: str, *, level=logging.INFO, **fields):
    logger.log(level, name, extra={'fields': fields})


def metric_line(namespace: str, dimensions: dict, metrics: dict, *, timestamp_ms=None) -> str:
    """CloudWatch Embedded Metric Format. metrics: {name: (value, unit)}. Dimension values must be identifiers."""
    dims = {k: v for k, v in dimensions.items() if isinstance(v, str) and len(v) <= _IDENTIFIER_LIMIT}
    values = {name: value for name, (value, _) in metrics.items() if isinstance(value, (int, float)) and not isinstance(value, bool)}
    document = {'_aws': {'Timestamp': timestamp_ms if timestamp_ms is not None else int(time.time() * 1000),
                         'CloudWatchMetrics': [{'Namespace': namespace, 'Dimensions': [sorted(dims)],
                                                'Metrics': [{'Name': name, 'Unit': metrics[name][1]} for name in sorted(values)]}]},
                **dims, **values}
    return json.dumps(document, separators=(',', ':'))


def emit_metrics(namespace: str, dimensions: dict, metrics: dict, *, stream=None):
    (stream or sys.stdout).write(metric_line(namespace, dimensions, metrics) + '\n')
    (stream or sys.stdout).flush()

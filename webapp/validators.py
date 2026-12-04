"""Validation of uploaded log files (US-02): extension, structure, lines and columns."""
import csv
import json
import re

COLUMNS = ["timestamp", "level", "service", "event", "message", "order_id", "user_id",
           "session_id", "product_id", "amount", "payment_method", "response_ms", "client_ip"]
TS = r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?"
TS_RE = re.compile("^%s$" % TS)
# same shape as the grok pattern of the TXT pipeline: <timestamp> [LEVEL] service: message
TXT_RE = re.compile(r"^(%s) \[([A-Za-z]+)\] (.*?): (.*)$" % TS)
MAX_ERRORS = 10                         # only the first errors are reported
PREVIEW_LINES = 10


def _finish(fmt, lines, valid, errors, header_lines=0, reason=None):
    data_lines = len(lines) - header_lines
    invalid = data_lines - valid
    accepted = reason is None and valid > 0
    if accepted is False and reason is None:
        reason = "No valid line found in the file"
    return {
        "format": fmt, "accepted": accepted, "reason": reason,
        "total_lines": data_lines, "valid_lines": valid, "invalid_lines": invalid,
        "errors": errors[:MAX_ERRORS], "lines": lines,
        "lines_expected": data_lines, "preview": lines[:PREVIEW_LINES],
    }


def _csv(text):
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines or [c.strip() for c in next(csv.reader([lines[0]]))] != COLUMNS:
        return _finish("csv", lines, 0, [], 1 if lines else 0,
                       "The first line must be the header: " + ",".join(COLUMNS))
    valid, errors = 0, []
    for n, line in enumerate(lines[1:], start=2):
        row = next(csv.reader([line]))
        if len(row) != len(COLUMNS):
            errors.append({"line": n, "error": "%d columns instead of %d" % (len(row), len(COLUMNS))})
        elif not TS_RE.match(row[0].strip()):
            errors.append({"line": n, "error": "invalid timestamp: %s" % row[0]})
        else:
            valid += 1
    return _finish("csv", lines, valid, errors, header_lines=1)


def _json(text):
    errors = []
    if text.lstrip().startswith("["):                 # a JSON array becomes JSON Lines
        try:
            items = json.loads(text)
        except ValueError as exc:
            return _finish("json", [], 0, [], 0, "Invalid JSON: %s" % exc)
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            return _finish("json", [], 0, [], 0, "The array must contain only objects")
        lines = [json.dumps(i, separators=(",", ":"), ensure_ascii=False) for i in items]
    else:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    valid = 0
    for n, line in enumerate(lines, start=1):
        try:
            obj = json.loads(line)
        except ValueError:
            errors.append({"line": n, "error": "not valid JSON"})
            continue
        ts = obj.get("timestamp") if isinstance(obj, dict) else None
        if not isinstance(ts, str) or not TS_RE.match(ts):
            errors.append({"line": n, "error": "missing or invalid timestamp"})
        else:
            valid += 1
    return _finish("json", lines, valid, errors)


def _txt(text):
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    valid, errors = 0, []
    for n, line in enumerate(lines, start=1):
        if TXT_RE.match(line):
            valid += 1
        else:
            errors.append({"line": n, "error": "expected: <timestamp> [LEVEL] service: message"})
    return _finish("txt", lines, valid, errors)


def validate_upload(fmt, text):
    """Returns a dict: accepted, reason, counts, first errors, normalized lines, preview."""
    return {"csv": _csv, "json": _json, "txt": _txt}[fmt](text)

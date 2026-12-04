"""Search and export of logs in Elasticsearch (US-10, US-11, US-12)."""
import csv
import hashlib
import io
import json
import re
import time

from flask import Blueprint, Response, abort, current_app, g, jsonify, request, stream_with_context

from auth import login_required
from extensions import ctx
from util import parse_date, utcnow

bp = Blueprint("logs", __name__, url_prefix="/api/v1/logs")
INDEX = "shopflow-logs-*"
TEXT_FIELDS = ["message^2", "event", "order_id", "user_id", "session_id", "product_id", "service"]
SORT_TYPES = {"@timestamp": "date", "level": "keyword", "service": "keyword", "event": "keyword",
              "response_ms": "integer", "amount": "float"}
EXPORT_COLUMNS = ["@timestamp", "level", "service", "event", "message", "order_id", "user_id",
                  "session_id", "product_id", "amount", "payment_method", "response_ms",
                  "http_status", "client_ip", "file_id"]
MAX_EXPORT_ROWS = 10000       # Elasticsearch allows from + size up to 10,000
MAX_PAGE_SIZE = 200
PARTIAL_FIELDS = ["event", "service"]          # a single word can match a part of these values
SINGLE_WORD = re.compile(r"^[A-Za-z0-9_]+$")


def _list_arg(name):
    """level=ERROR,CRITICAL and level=ERROR&level=CRITICAL both work."""
    values = []
    for raw in request.args.getlist(name):
        values += [v.strip() for v in raw.split(",") if v.strip()]
    return values


def parse_filters():
    """Read q, level, service, from, to from the URL into a dict."""
    args = request.args
    flt = {"q": args.get("q", "").strip(),
           "levels": sorted({v.upper() for v in _list_arg("level")}),
           "services": sorted(set(_list_arg("service"))),
           "date_from": args.get("from", ""), "date_to": args.get("to", "")}
    if flt["date_from"]:
        parse_date(flt["date_from"])            # answers 400 when the date is not valid
    if flt["date_to"]:
        parse_date(flt["date_to"])
    return flt


def text_clause(text):
    """Forgiving free-text search. A log matches when ANY of these is true:
    1. the exact words are found (the original search),
    2. the words are found in the message with up to 2 typos (q=payent or q=paiement finds "Payment"),
    3. for a single word, it appears inside an event or service name (q=payment finds PAYMENT_TIMEOUT)."""
    should = [
        {"simple_query_string": {"query": text, "fields": TEXT_FIELDS, "default_operator": "and"}},
        {"match": {"message": {"query": text, "fuzziness": "AUTO", "operator": "and"}}},
    ]
    if SINGLE_WORD.match(text):
        should += [{"wildcard": {field: {"value": "*%s*" % text.lower(), "case_insensitive": True}}}
                   for field in PARTIAL_FIELDS]
    return {"bool": {"should": should, "minimum_should_match": 1}}


def build_query(flt):
    must, filters = [], []
    if flt["q"]:
        must.append(text_clause(flt["q"]))
    if flt["levels"]:
        filters.append({"terms": {"level": flt["levels"]}})
    if flt["services"]:
        filters.append({"terms": {"service": flt["services"]}})
    if flt["date_from"] or flt["date_to"]:
        rng = {}
        if flt["date_from"]:
            rng["gte"] = parse_date(flt["date_from"])
        if flt["date_to"]:
            rng["lte"] = parse_date(flt["date_to"])
        filters.append({"range": {"@timestamp": rng}})
    if not must and not filters:
        return {"match_all": {}}
    return {"bool": {"must": must, "filter": filters}}


def parse_sort():
    field = request.args.get("sort", "@timestamp")
    if field not in SORT_TYPES:
        abort(400, description="sort must be one of: " + ", ".join(sorted(SORT_TYPES)))
    order = "asc" if request.args.get("order", "desc") == "asc" else "desc"
    return [{field: {"order": order, "unmapped_type": SORT_TYPES[field]}}], field, order


def _search(query, sort, offset, size):
    res = ctx().es.search(index=INDEX, query=query, sort=sort, from_=offset, size=size,
                          track_total_hits=True)
    total = res["hits"]["total"]["value"]
    items = [dict(hit["_source"], id=hit["_id"]) for hit in res["hits"]["hits"]]
    return total, items


@bp.get("")
@login_required
def search():
    flt = parse_filters()
    query = build_query(flt)
    sort, sort_field, order = parse_sort()
    if request.args.get("format") == "csv":
        return export_csv(query)
    try:
        page = max(int(request.args.get("page", 1)), 1)
        size = min(max(int(request.args.get("size", 50)), 1), MAX_PAGE_SIZE)
    except ValueError:
        return jsonify(error="bad_paging", message="page and size must be numbers"), 400
    offset = (page - 1) * size
    if offset + size > MAX_EXPORT_ROWS:
        return jsonify(error="too_deep", message="Refine the search: only the first 10,000 results can be paged"), 400

    redis, started = ctx().redis, time.time()
    key_source = json.dumps([flt, sort_field, order, page, size], sort_keys=True)
    cache_key = "cache:search:" + hashlib.sha1(key_source.encode()).hexdigest()
    cached = redis.get(cache_key)
    if cached:
        body, hit = json.loads(cached), True
    else:
        total, items = _search(query, sort, offset, size)
        body, hit = {"total": total, "page": page, "size": size, "items": items}, False
        redis.setex(cache_key, current_app.config["SEARCH_CACHE_TTL"], json.dumps(body))
    duration = int((time.time() - started) * 1000)
    if page == 1:                                    # one history entry per search, not per page
        ctx().db.searches.insert_one({
            "user_id": g.user["id"], "query_text": flt["q"],
            "filters": {"levels": flt["levels"], "services": flt["services"],
                        "date_from": flt["date_from"], "date_to": flt["date_to"]},
            "results_count": body["total"], "duration_ms": duration, "executed_at": utcnow()})
    return jsonify(dict(body, cached=hit, took_ms=duration))


def export_csv(query):
    """Download the results of the current search as CSV (first 10,000 rows)."""
    sort, _, _ = parse_sort()
    app = current_app._get_current_object()

    def generate():
        with app.app_context():
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(EXPORT_COLUMNS)
            yield buf.getvalue()
            sent, chunk = 0, 1000
            while sent < MAX_EXPORT_ROWS:
                _, items = _search(query, sort, sent, chunk)
                buf.seek(0), buf.truncate()
                for it in items:
                    writer.writerow([it.get(col, "") for col in EXPORT_COLUMNS])
                yield buf.getvalue()
                sent += chunk
                if len(items) < chunk:
                    break

    name = "shopflow-logs-%s.csv" % utcnow().strftime("%Y%m%d-%H%M%S")
    return Response(stream_with_context(generate()), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=%s" % name})


@bp.get("/<log_id>")
@login_required
def one_log(log_id):
    res = ctx().es.search(index=INDEX, query={"ids": {"values": [log_id]}}, size=1)
    hits = res["hits"]["hits"]
    if not hits:
        return jsonify(error="not_found", message="Unknown log"), 404
    return jsonify(dict(hits[0]["_source"], id=hits[0]["_id"]))

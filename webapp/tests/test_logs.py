import json

from conftest import login

HITS = [{"id": "a1", "@timestamp": "2026-11-19T14:02:00.000Z", "level": "ERROR", "service": "payment-api",
         "event": "PAYMENT_TIMEOUT", "message": "Gateway timeout", "response_ms": 5000},
        {"id": "a2", "@timestamp": "2026-11-19T14:01:00.000Z", "level": "INFO", "service": "cart",
         "event": "ADD_TO_CART", "message": "Item added", "response_ms": 45}]


def test_search_builds_the_query_and_returns_items(analyst, es):
    es.hits = HITS
    body = analyst.get("/api/v1/logs?q=timeout&level=error,critical&service=payment-api"
                       "&from=2026-11-19&to=2026-11-19").get_json()
    assert body["total"] == 2 and body["items"][0]["id"] == "a1" and body["cached"] is False
    call = es.calls[0]
    should = call["query"]["bool"]["must"][0]["bool"]["should"]
    assert should[0]["simple_query_string"]["query"] == "timeout"
    filters = call["query"]["bool"]["filter"]
    assert {"terms": {"level": ["CRITICAL", "ERROR"]}} in filters
    assert {"terms": {"service": ["payment-api"]}} in filters
    assert {"range": {"@timestamp": {"gte": "2026-11-19||/d", "lte": "2026-11-19||/d"}}} in filters
    assert call["track_total_hits"] is True and call["from_"] == 0 and call["size"] == 50


def test_empty_search_matches_everything_sorted_by_date(analyst, es):
    analyst.get("/api/v1/logs")
    assert es.calls[0]["query"] == {"match_all": {}}
    assert es.calls[0]["sort"][0]["@timestamp"]["order"] == "desc"


def test_second_identical_search_comes_from_redis(analyst, es):
    es.hits = HITS
    analyst.get("/api/v1/logs?q=timeout")
    second = analyst.get("/api/v1/logs?q=timeout").get_json()
    assert second["cached"] is True and len(es.calls) == 1
    analyst.get("/api/v1/logs?q=timeout&page=2")
    assert len(es.calls) == 2                               # another page is another cache key


def test_paging_sorting_and_bad_values(analyst, es):
    analyst.get("/api/v1/logs?page=3&size=20&sort=response_ms&order=asc")
    assert es.calls[0]["from_"] == 40 and es.calls[0]["size"] == 20
    assert es.calls[0]["sort"] == [{"response_ms": {"order": "asc", "unmapped_type": "integer"}}]
    assert analyst.get("/api/v1/logs?size=9999").get_json()["size"] == 200
    assert analyst.get("/api/v1/logs?sort=password").status_code == 400
    assert analyst.get("/api/v1/logs?from=yesterday").status_code == 400
    assert analyst.get("/api/v1/logs?page=abc").status_code == 400
    assert analyst.get("/api/v1/logs?page=500&size=50").status_code == 400


def test_search_is_recorded_in_history_once_per_search(analyst, app, es):
    analyst.get("/api/v1/logs?q=timeout&level=ERROR")
    analyst.get("/api/v1/logs?q=timeout&level=ERROR&page=2")
    items = analyst.get("/api/v1/searches").get_json()["items"]
    assert len(items) == 1 and items[0]["query_text"] == "timeout"
    assert items[0]["filters"]["levels"] == ["ERROR"]


def test_history_is_private_and_can_be_deleted(client, analyst, es):
    analyst.get("/api/v1/logs?q=one")
    analyst.get("/api/v1/logs?q=two")
    items = analyst.get("/api/v1/searches").get_json()["items"]
    assert [i["query_text"] for i in items] == ["two", "one"]       # newest first
    assert analyst.delete("/api/v1/searches/" + items[0]["id"]).status_code == 204
    assert analyst.delete("/api/v1/searches/" + items[0]["id"]).status_code == 404
    other = client.application.test_client()
    login(other, "devops")
    assert other.get("/api/v1/searches").get_json()["items"] == []
    assert analyst.delete("/api/v1/searches").get_json()["deleted"] == 1


def test_csv_export(analyst, es):
    es.hits = HITS
    resp = analyst.get("/api/v1/logs?q=timeout&format=csv")
    assert resp.mimetype == "text/csv"
    assert "attachment; filename=shopflow-logs-" in resp.headers["Content-Disposition"]
    lines = resp.get_data(as_text=True).splitlines()
    assert lines[0].startswith("@timestamp,level,service,event,message")
    assert len(lines) == 3 and "PAYMENT_TIMEOUT" in lines[1]


def test_one_log_and_unknown_log(analyst, es):
    es.hits = HITS
    assert analyst.get("/api/v1/logs/a1").get_json()["event"] == "PAYMENT_TIMEOUT"
    assert es.calls[0]["query"] == {"ids": {"values": ["a1"]}}
    es.hits = []
    assert analyst.get("/api/v1/logs/zzz").status_code == 404


def _should(es):
    return es.calls[0]["query"]["bool"]["must"][0]["bool"]["should"]


def test_search_tolerates_typos_in_the_message(analyst, es):
    analyst.get("/api/v1/logs?q=paiement")
    assert {"match": {"message": {"query": "paiement", "fuzziness": "AUTO", "operator": "and"}}} in _should(es)


def test_single_word_also_matches_inside_event_and_service(analyst, es):
    analyst.get("/api/v1/logs?q=Payment")
    assert {"wildcard": {"event": {"value": "*payment*", "case_insensitive": True}}} in _should(es)
    assert {"wildcard": {"service": {"value": "*payment*", "case_insensitive": True}}} in _should(es)


def test_several_words_are_not_turned_into_wildcards(analyst, es):
    analyst.get("/api/v1/logs?q=gateway%20timeout")
    assert not any("wildcard" in clause for clause in _should(es))


def test_wildcard_characters_typed_by_the_user_are_not_passed_on(analyst, es):
    analyst.get("/api/v1/logs?q=pay*")
    assert not any("wildcard" in clause for clause in _should(es))

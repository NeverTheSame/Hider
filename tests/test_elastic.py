"""The Elasticsearch site map and response scrubber. Invented values only."""

from __future__ import annotations

import copy
import dataclasses
import json
import re
import stat

import pytest

from hider import elastic, esquery, eseval, pipeline

CFG = elastic.load(elastic.EXAMPLE)


def _session(tier2: str = "none") -> elastic.EsScrubber:
    return elastic.EsScrubber(CFG, tier2=tier2)


def _hit(source: dict, index: str = "logs-app-2026.08.20", _id: str = "abc123") -> dict:
    return {"_index": index, "_id": _id, "_score": None, "_source": source}


def _envelope(hits: list[dict], aggs: dict | None = None) -> dict:
    raw = {"took": 3, "timed_out": False,
           "hits": {"total": {"value": len(hits), "relation": "eq"}, "max_score": None,
                    "hits": hits}}
    if aggs is not None:
        raw["aggregations"] = aggs
    return {"id": "s1", "isPartial": False, "isRunning": False, "rawResponse": raw}


APP_DOC = {
    "@timestamp": "2026-08-20T10:00:00.000Z",
    "data_stream": {"dataset": "app.engine", "type": "logs", "namespace": "default"},
    "event": {"outcome": "failure"},
    "log": {"level": "error", "file": {"path": "/var/log/backup/ctr-amer-042/engine.log"}},
    "message": "Throttled by SharePoint for Fabrikam Industries: object "
               "7c1d2e3f-4a5b-4c6d-8e9f-0a1b2c3d4e5f on ctr-amer-042, user "
               "lena.moreau@fabrikam.com, site https://fabrikam.sharepoint.com/sites/Legal",
    "agent": {"name": "ctr-amer-042"},
    "host": {"name": "ctr-amer-042", "ip": "10.44.2.17", "mac": "00:1b:44:11:3a:b7"},
    "cloud": {"account": {"id": "482913650027"}, "instance": {"name": "i-0a1b2c3d4e5f6a7b"}},
    "labels": {"tenant_name": "Fabrikam Industries", "tenant_full_name": "Fabrikam Industries GmbH",
               "tenant_id": "0f9e8d7c-6b5a-4433-9221-0a1b2c3d4e5f", "resource_name": "LegalHold2026"},
    "job": {"id": "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d", "status": "Failed",
            "object_id": "7c1d2e3f-4a5b-4c6d-8e9f-0a1b2c3d4e5f", "name": "Legal Hold Sync",
            "status_message": "Access denied for lena.moreau@fabrikam.com",
            "counters": {"items": 120, "bytes": 4096, "errors": 3}},
    "tenant": {"users_in_tenant": 48213},
    "process": {"command_line": "engine.exe --tenant Fabrikam Industries"},
}
PLANTED = ["Fabrikam", "7c1d2e3f", "ctr-amer-042", "lena.moreau", "fabrikam.com", "10.44.2.17",
           "00:1b:44", "482913650027", "i-0a1b2c3d", "0f9e8d7c", "LegalHold2026", "9a8b7c6d",
           "Legal Hold Sync", "48213", "engine.exe"]
PLAN = elastic.Plan("logs-app-*")


# -- configuration -----------------------------------------------------------


def test_example_config_loads_and_classifies():
    assert CFG.rule("labels.tenant_name").kind == "identifier"
    assert CFG.rule("event.outcome").kind == "keep"       # glob
    assert CFG.rule("message").kind == "text"
    assert CFG.rule("user.password") is None               # unlisted
    assert CFG.rule("agent.name").shape is not None
    assert "labels.tenant_name" in CFG.source_includes()
    assert CFG.index_allowed("logs-app-2026.08.20")
    assert not CFG.index_allowed(".kibana_security_session_1")


@pytest.mark.parametrize("patch,needle", [
    ({"fields": {"@timestamp": "keep", "x": "secret"}}, "kind must be one of"),
    ({"fields": {"@timestamp": "keep", "x": {"kind": "identifier"}}}, "needs a type"),
    ({"fields": {"@timestamp": "keep", "x": {"kind": "keep", "type": "GUID"}}}, "only apply"),
    ({"fields": {"@timestamp": "keep", "x": {"kind": "identifier", "type": "JWT"}}}, "secret type"),
    ({"fields": {"@timestamp": "keep", "x": {"kind": "identifier", "type": "S",
                                             "shape": "(?P<a>[a-z]+)-\\d+"}}}, "go together"),
    ({"fields": {"@timestamp": "keep", "x": {"kind": "identifier", "type": "S",
                                             "shape": "(?P<a>[a-z]+)-\\d+", "label": "{a}-x"}}},
     "must include the ordinal"),
    ({"fields": {"@timestamp": "keep", "x": {"kind": "identifier", "type": "S",
                                             "shape": "(?P<a>[a-z]+)-(?P<n>\\d+)",
                                             "label": "{a}-{n}"}}}, "reserved"),
    # the label would itself match the shape: a pseudonym that looks real
    ({"fields": {"@timestamp": "keep", "x": {"kind": "identifier", "type": "S",
                                             "shape": "(?P<a>[a-z]+)-\\d+", "label": "{a}-{n}"}}},
     "can itself match"),
    ({"fields": {"@timestamp": "keep", "x": {"kind": "identifier", "type": "TENANT"}}},
     "already uses"),  # <Tenant-NN> is TENANT_ID's prefix
    ({"indices": []}, "indices"),
    ({"time_field": "message"}, "must be listed as keep"),
    ({"max_hits": 0}, "positive integer"),
    ({"poll_timeout_s": 0}, "poll_timeout_s"),
    ({"poll_timeout_s": 601}, "1..600"),
    ({"poll_timeout_s": "120"}, "poll_timeout_s"),
    ({"poll_timeout_s": True}, "poll_timeout_s"),
    ({"extra": 1}, "unknown keys"),
])
def test_malformed_config_is_a_startup_error(patch, needle):
    raw = json.loads(elastic.EXAMPLE.read_text())
    raw.update(patch)
    with pytest.raises(elastic.ConfigError, match=needle):
        elastic.parse(raw)


def test_local_settings_accept_elastic_as_object_or_path(tmp_path, monkeypatch):
    from hider import localcfg
    cfgfile = tmp_path / "es.json"
    cfgfile.write_text(elastic.EXAMPLE.read_text())
    local = tmp_path / "hider.local.json"
    local.write_text(json.dumps({"elastic": str(cfgfile)}))
    monkeypatch.setenv(localcfg.ENV, str(local))
    monkeypatch.delenv(elastic.ENV, raising=False)
    localcfg.settings.cache_clear()
    try:
        assert elastic.active().indices == CFG.indices
        local.write_text(json.dumps({"elastic": 7}))
        localcfg.settings.cache_clear()
        with pytest.raises(RuntimeError, match="dict or str"):
            elastic.active()
    finally:
        localcfg.settings.cache_clear()


# -- the scrubber ------------------------------------------------------------


def test_no_planted_value_survives_and_labels_are_consistent():
    s = _session()
    out = s.scrub_response(_envelope([_hit(APP_DOC)]), PLAN).output
    blob = json.dumps(out).lower()
    for v in PLANTED:
        assert v.lower() not in blob, v
    src = out["hits"]["hits"][0]["_source"]
    # the server keeps its role and region, and the same label everywhere
    assert src["agent"]["name"] == "ctr-amer-s01"
    assert src["host"]["name"] == "ctr-amer-s01"
    assert "ctr-amer-s01" in src["message"]
    assert "ctr-amer-s01" in src["log"]["file"]["path"]
    # the tenant has one label in the field and in the message
    org = src["labels"]["tenant_name"]
    assert org.startswith("<Org-") and org in src["message"]
    # the same GUID under two fields and in the text: one label
    assert src["job"]["object_id"] in src["message"]
    # identifiers that are numbers become labels, counters stay numbers
    assert src["tenant"]["users_in_tenant"].startswith("<Tenant_Size-")
    assert src["job"]["counters"] == {"items": 120, "bytes": 4096, "errors": 3}
    # the vault never holds a secret; the mapping is identifiers only
    assert all(v for v in s.mapping.values())


@pytest.mark.parametrize("field_value, written", [
    ("Harbor  Ridge Sync", "Harbor  Ridge Sync"),      # the field and the text both double the blank
    ("Harbor  Ridge Sync", "Harbor Ridge Sync"),       # the text writes one blank
    ("Harbor Ridge Sync", "Harbor   Ridge  Sync"),     # the text writes more blanks than the field
    ("Harbor Ridge Sync", "Harbor\tRidge Sync"),       # one other blank character, as before
    ("Sync Harbor  Ridge", "Sync Harbor  Ridge"),      # the doubled blank after the indexed word
])
def test_a_name_is_hidden_in_text_however_many_blanks_separate_its_words(field_value, written):
    doc = copy.deepcopy(APP_DOC)
    doc["job"]["name"] = field_value
    doc["message"] = f"Job {written} failed, see {written}."
    s = _session()
    src = s.scrub_response(_envelope([_hit(doc)]), PLAN).output["hits"]["hits"][0]["_source"]
    label = src["job"]["name"]
    assert label.startswith("<")
    assert src["message"] == f"Job {label} failed, see {label}."


def test_a_name_is_not_matched_across_a_line_break_and_more_blanks():
    doc = copy.deepcopy(APP_DOC)
    doc["job"]["name"] = "Harbor Ridge"
    doc["message"] = "moved to Harbor\n  Ridge road"
    s = _session()
    src = s.scrub_response(_envelope([_hit(doc)]), PLAN).output["hits"]["hits"][0]["_source"]
    assert "Harbor" in src["message"] and "Ridge" in src["message"]


def test_unlisted_fields_are_dropped_not_shown():
    s = _session()
    out = s.scrub_response(_envelope([_hit(APP_DOC)]), PLAN).output
    src = out["hits"]["hits"][0]["_source"]
    assert "process" not in src
    assert s.dropped == {"process.command_line": 1}
    # the dropped value does not get into the mapping either
    assert not any("engine.exe" in v for v in s.mapping.values())


def test_meta_fields_doc_id_is_labelled_and_index_checked():
    s = _session()
    out = s.scrub_response(_envelope([_hit(APP_DOC, _id="tenant-fabrikam-00017")]), PLAN).output
    assert out["hits"]["hits"][0]["_id"].startswith("<Doc_Id-")
    assert "fabrikam-00017" not in json.dumps(out)
    with pytest.raises(elastic.Refused) as e:
        s.scrub_response(_envelope([_hit(APP_DOC, index=".security-7")]), PLAN)
    assert e.value.code == "bad_index"


@pytest.mark.parametrize("name,allowed", [
    # a data stream's backing index is admitted when the stream matches
    (".ds-logs-app-default-2026.08.20-000001", True),
    (".ds-logs-worker-eu-2026.01.31-000042", True),
    (".ds-traces-apm-default-2026.08.20-1000000", True),  # generations grow past six digits
    (".ds-logs-app-2026-x-2026.08.20-000003", True),       # a stream name with a date-ish part
    ("logs-app-2026.08.20", True),                         # an ordinary index, as before
    # and nothing else that starts with .ds- or looks like one
    (".ds-logs-billing-default-2026.08.20-000001", False),  # stream not allowlisted
    (".ds-logs-app-2026.08.20-000001", False),     # stream logs-app is not logs-app-*
    (".ds-logs-app-default", False),               # no backing suffix
    (".ds-logs-app-default-2026.08.20-01", False), # generation is six digits or more
    (".ds-logs-app-default-20260820-000001", False),
    (".fs-logs-app-default-2026.08.20-000001", False),  # failure store: not the stream
    ("downsample-1h-.ds-logs-app-default-2026.08.20-000001", False),
    # partial-/restored- is Elasticsearch's own prefix for an index mounted
    # from a snapshot; the prefix is stripped and the stream behind it decides
    ("partial-.ds-logs-app-default-2026.08.20-000001", True),
    ("restored-.ds-traces-apm-default-2026.08.20-1000000", True),
    ("partial-.ds-logs-billing-default-2026.08.20-000001", False),  # stream not allowlisted
    ("partial-.ds-logs-app-default", False),               # no backing suffix inside
    ("restored-.ds-logs-app-default-2026.08.20-01", False),  # generation too short
    ("shrink-.ds-logs-app-default-2026.08.20-000001", False),  # shrink stays refused
    ("downsample-1m-.ds-logs-app-default-2026.08.20-000001", False),  # so does downsample
    ("partial-.fs-logs-app-default-2026.08.20-000001", False),  # failure store inside
    ("tempname-.ds-logs-app-default-2026.08.20-000001", False),  # unknown leading word

    (".ds-.kibana_security_session-2026.08.20-000001", False),
    ("logs-app", False),
])
def test_data_stream_backing_indices_are_checked_by_their_stream(name, allowed):
    assert CFG.index_allowed(name) is allowed


def test_a_page_from_a_data_stream_is_scrubbed_and_a_foreign_stream_is_refused():
    s = _session()
    out = s.scrub_response(_envelope([_hit(APP_DOC, index=".ds-logs-app-default-2026.08.20-000001")]),
                           PLAN).output
    assert out["hits"]["hits"][0]["_index"] == ".ds-logs-app-default-2026.08.20-000001"
    with pytest.raises(elastic.Refused) as e:
        s.scrub_response(_envelope([_hit(APP_DOC, index=".ds-audit-default-2026.08.20-000001")]),
                         PLAN)
    assert e.value.code == "bad_index"


@pytest.mark.parametrize("name,want", [
    ("partial-.ds-tempestite-default-2026.08.20-000042",
     "partial-.ds-L-L-9.9.9-9"),
    ("restored-.ds-tempestite-default-2026.08.20-000042",
     "restored-.ds-L-L-9.9.9-9"),
    ("shrink-tempestite-default-2026.08.20-000042",
     "shrink-L-L-9.9.9-9"),
    ("downsample-tempestite-default-1h-2026.08.20",
     "downsample-L-L-9L-9.9.9"),
    ("tempestite-backup-.ds-logs-2026.08.20-000001",
     "L-L-.L-L-9.9.9-9"),
    (".fs-tempestite-default-2026.08.20-000042",
     ".fs-L-L-9.9.9-9"),
    ("tempestite-default-2026.08.20",
     "L-L-9.9.9"),
])
def test_index_shape_keeps_only_declared_words_and_the_runs_of_the_rest(name, want):
    """A refused index name is written as its shape: Elasticsearch's own
    prefixes and stream markers as written, every other run of letters as L
    and of digits as 9. No letter run of the name survives."""
    shape = elastic.index_shape(name)
    assert shape == want
    declared = {"partial", "restored", "shrink", "downsample", "ds", "fs"}
    for run in re.findall(r"[A-Za-z]{2,}", name):
        if run not in declared:
            assert run not in shape
    assert name not in shape and name.lower() not in shape.lower()


def test_a_bad_index_refusal_keeps_its_message_and_carries_shapes_for_a_person():
    """The refusal a model receives is byte for byte what it always was; the
    shapes travel beside it, on the exception, for the decision log and the
    human surfaces only."""
    s = _session()
    hits = [_hit(APP_DOC, index="partial-.ds-tempestite-default-2026.08.20-000042"),
            _hit(APP_DOC, index="partial-.ds-tempestite-default-2026.08.20-000042"),
            _hit(APP_DOC, index=".fs-otherstream-default-2026.08.19-000007")]
    with pytest.raises(elastic.Refused) as e:
        s.scrub_response(_envelope(hits), PLAN)
    assert e.value.code == "bad_index"
    assert e.value.message == ("response withheld: a hit came from an index "
                               "outside the allowlist")
    assert e.value.detail == {"index_shapes": [
        {"index_shape": "partial-.ds-L-L-9.9.9-9", "hits": 2},
        {"index_shape": ".fs-L-L-9.9.9-9", "hits": 1}]}
    blob = json.dumps(e.value.detail)
    assert "tempestite" not in blob and "otherstream" not in blob


def test_index_shape_counts_cap_at_five_shapes_and_count_the_rest():
    raw = {"rawResponse": {"hits": {"hits": [
        _hit(APP_DOC, index="tempestite" + "-x" * n) for n in range(7)]}}}
    refuse_all = lambda name: False  # noqa: E731
    shapes = elastic._index_shape_counts(raw, refuse_all)
    assert len(shapes) == 6
    assert all(s["hits"] == 1 for s in shapes[:5])
    assert shapes[5] == {"index_shape": "<other>", "hits": 2}
    assert elastic._index_shape_counts({"rawResponse": {"hits": {"hits": "no"}}},
                                       refuse_all) == []
    assert elastic._index_shape_counts({}, refuse_all) == []


@pytest.mark.parametrize("name,want", [
    ("логи-клиент-000042", "L-L-9"),
    ("café-münchen-2026.08.20", "L-L-9.9.9"),
    ("tempestite-default-٣٤", "L-L-9"),
    ("partial-.ds-données-default-2026.08.20-000042", "partial-.ds-L-L-9.9.9-9"),
    ("tempestite default★", "L?L?"),
])
def test_index_shape_hides_letters_and_digits_of_any_script(name, want):
    """The rule was ASCII-only once: a name in another alphabet was written
    to the log whole (``логи-клиент-000042`` came out as ``логи-клиент-9``).
    Letters and digits of any script are runs like any other, and whatever
    is left that is not ASCII punctuation becomes ``?``."""
    import string

    shape = elastic.index_shape(name)
    assert shape == want
    rest = shape
    for word in ("partial-", ".ds-"):
        rest = rest.replace(word, "")
    assert all(ch in "L9?" or ch in string.punctuation for ch in rest)


def test_index_shapes_count_refused_names_only_wherever_the_reply_carries_them():
    """An allowed and a refused name can share a shape, so a name the
    allowlist admits is not counted: the line says what was refused. A hit
    under an aggregation is read like a page's own (a group read is refused
    there), and a document's own content never is."""
    cfg = elastic.load(elastic.EXAMPLE)
    allowed = ".ds-logs-app-default-2026.08.20-000001"
    refused = ".ds-tempestite-billing-default-2026.08.20-000042"
    assert cfg.index_allowed(allowed) and not cfg.index_allowed(refused)
    assert elastic.index_shape(allowed) == elastic.index_shape(refused)
    nested = {"_index": "partial-" + refused, "_id": "n1",
              "_source": {"_index": "quokkastream-never-read"},
              "fields": {"note": [{"_index": "quokkastream-never-read"}]}}
    raw = {"rawResponse": {
        "hits": {"hits": [_hit(APP_DOC, index=allowed), _hit(APP_DOC, index=allowed),
                          _hit(APP_DOC, index=refused)]},
        "aggregations": {"ranges": {"buckets": [
            {"key": 1, "sample": {"hits": {"hits": [nested]}}}]}}}}
    assert elastic._index_shape_counts(raw, cfg.index_allowed) == [
        {"index_shape": ".ds-L-L-L-9.9.9-9", "hits": 1},
        {"index_shape": "partial-.ds-L-L-L-9.9.9-9", "hits": 1}]


def test_poll_timeout_defaults_and_bounds():
    raw = json.loads(elastic.EXAMPLE.read_text())
    raw.pop("poll_timeout_s", None)
    assert elastic.parse(raw).poll_timeout_s == elastic.DEFAULT_POLL_TIMEOUT_S == 120
    raw["poll_timeout_s"] = elastic.MAX_POLL_TIMEOUT_S
    assert elastic.parse(raw).poll_timeout_s == 600
    raw["poll_timeout_s"] = 1.5
    assert elastic.parse(raw).poll_timeout_s == 1.5


def test_hit_decorations_are_dropped():
    hit = _hit(APP_DOC)
    hit["highlight"] = {"message": ["<em>Fabrikam</em> Industries"]}
    hit["sort"] = ["Fabrikam Industries"]
    hit["inner_hits"] = {"x": {"hits": {"hits": [{"_source": {"secret": "Fabrikam"}}]}}}
    s = _session()
    out = s.scrub_response(_envelope([hit]), PLAN).output
    h = out["hits"]["hits"][0]
    assert set(h) == {"_index", "_id", "_score", "_source"}
    assert "fabrikam" not in json.dumps(out).lower()


@pytest.mark.parametrize("raw,code", [
    ({"statusCode": 400, "error": "Bad Request",
      "message": "[parsing_exception] unknown field [Fabrikam Industries]"}, "upstream_error"),
    ({"error": {"type": "index_not_found_exception", "reason": "no such index [logs-fabrikam]"},
      "status": 404}, "upstream_error"),
    ({"id": "s1", "isPartial": True, "isRunning": True, "rawResponse": {"hits": {"hits": []}}},
     "incomplete"),
    ({"id": "s1", "isPartial": True, "isRunning": False,
      "rawResponse": {"hits": {"hits": [], "total": {"value": 0}}}}, "incomplete"),
    ({"rawResponse": {"timed_out": True, "hits": {"hits": []}}}, "incomplete"),
    ({"rawResponse": {"took": 1}}, "malformed"),
    ([], "malformed"),
])
def test_errors_and_incomplete_responses_are_refused_without_the_body(raw, code):
    s = _session()
    with pytest.raises(elastic.Refused) as e:
        s.scrub_response(raw, PLAN)
    assert e.value.code == code
    assert "fabrikam" not in str(e.value).lower()
    assert s.refusals == {code: 1}


def test_error_class_keeps_status_and_known_type_only():
    assert elastic.error_class({"statusCode": 404, "message": "[index_not_found_exception] x"}) \
        == "not_found:index_not_found_exception"
    assert elastic.error_class({"statusCode": 500, "message": "[made_up_exception] x"}) == "upstream_error"
    assert elastic.error_class({"statusCode": 429}) == "throttled"
    assert elastic.error_class({"hits": {}}) is None


def test_degraded_tier_refuses_the_whole_page():
    class Boom:
        name = "tier2"

        def detect(self, text, residue):
            raise RuntimeError("model missing")

    s = _session()
    s.pipe.tiers.append(Boom())
    with pytest.raises(elastic.Refused) as e:
        s.scrub_response(_envelope([_hit(APP_DOC)]), PLAN)
    assert e.value.code == "degraded"


def test_leak_check_refuses_rather_than_returning_a_partial_page(monkeypatch):
    s = _session()
    # Sabotage the sweep and the keep pass so a known value survives; the
    # leak check must catch it. This is the only way to reach the branch,
    # which is the point.
    monkeypatch.setattr(s, "_sweep", lambda node: node)
    monkeypatch.setattr(s, "_keep_value", lambda v: v)
    doc = copy.deepcopy(APP_DOC)
    doc["event"]["outcome"] = "Fabrikam Industries"   # keep field carrying a mapped value
    with pytest.raises(elastic.Refused) as e:
        s.scrub_response(_envelope([_hit(doc)]), PLAN)
    assert e.value.code == "leak"


def test_keep_field_equal_to_a_known_value_is_swept():
    s = _session()
    doc = copy.deepcopy(APP_DOC)
    doc["event"]["outcome"] = "Fabrikam Industries"
    out = s.scrub_response(_envelope([_hit(doc)]), PLAN).output
    assert out["hits"]["hits"][0]["_source"]["event"]["outcome"] == \
        out["hits"]["hits"][0]["_source"]["labels"]["tenant_name"]


def test_aggregation_bucket_keys_on_identifier_fields_are_labelled():
    s = _session()
    plan = elastic.Plan("logs-app-*", {
        "by_srv": elastic.AggPlan("terms", "agent.name", CFG.rule("agent.name"), {
            "last": elastic.AggPlan("top_hits")}),
        "by_tenant": elastic.AggPlan("terms", "labels.tenant_name", CFG.rule("labels.tenant_name")),
        "ds": elastic.AggPlan("terms", "data_stream.dataset", CFG.rule("data_stream.dataset")),
        "n": elastic.AggPlan("cardinality", "labels.tenant_id", CFG.rule("labels.tenant_id")),
        "first": elastic.AggPlan("min", "@timestamp", CFG.rule("@timestamp")),
    })
    aggs = {
        "by_srv": {"doc_count_error_upper_bound": 0, "sum_other_doc_count": 2, "buckets": [
            {"key": "ctr-emea-017", "doc_count": 9,
             "last": {"hits": {"total": {"value": 9, "relation": "eq"}, "hits": [_hit(APP_DOC)]}}}]},
        "by_tenant": {"buckets": [{"key": "Fabrikam Industries", "doc_count": 4},
                                  {"key": "Litware Partners", "doc_count": 1}]},
        "ds": {"buckets": [{"key": "app.engine", "doc_count": 5}]},
        "n": {"value": 2},
        "first": {"value": 1755684000000.0, "value_as_string": "2026-08-20T10:00:00.000Z"},
    }
    out = s.scrub_response(_envelope([], aggs), plan).output
    a = out["aggregations"]
    assert a["by_srv"]["buckets"][0]["key"] == "ctr-emea-s01"
    assert a["by_srv"]["sum_other_doc_count"] == 2
    assert a["by_srv"]["buckets"][0]["last"]["hits"]["hits"][0]["_source"]["agent"]["name"] == "ctr-amer-s02"
    assert a["by_tenant"]["buckets"][0]["key"].startswith("<Org-")
    assert a["by_tenant"]["buckets"][0]["key"] != a["by_tenant"]["buckets"][1]["key"]
    assert a["ds"]["buckets"][0]["key"] == "app.engine"
    assert a["n"] == {"value": 2}
    assert a["first"]["value_as_string"] == "2026-08-20T10:00:00.000Z"
    assert "fabrikam" not in json.dumps(out).lower() and "litware" not in json.dumps(out).lower()


# -- a stray sensitive value in a keep field ----------------------------------
#
# "keep" is a declaration, not a guarantee: a real level field held a
# SharePoint personal-site URL among its info/warn spellings. Keep values get
# tier 1 (and the sweep), never tier 2, both in hits and in bucket keys.


def _level_plan():
    return elastic.Plan("logs-worker-*", {
        "levels": elastic.AggPlan("terms", "log.level", CFG.rule("log.level"))})


def test_a_sharepoint_url_in_a_level_field_is_hidden_in_hits_and_bucket_keys():
    s = _session()
    doc = {"@timestamp": "2026-08-20T10:00:00.000Z", "log": {"level": eseval.KEEP_LEAK_VALUE},
           "message": "one site collection moved"}
    aggs = {"levels": {"buckets": [{"key": eseval.KEEP_LEAK_VALUE, "doc_count": 1},
                                   {"key": "info", "doc_count": 40}]}}
    out = s.scrub_response(_envelope([_hit(doc)], aggs), _level_plan()).output
    blob = json.dumps(out)
    for gone in ("lena", "bellpointe", eseval.KEEP_LEAK_SITE, eseval.KEEP_LEAK_WEB):
        assert gone not in blob
    # still one bucket, its key rewritten, its count kept; "info" untouched
    buckets = out["aggregations"]["levels"]["buckets"]
    assert len(buckets) == 2 and buckets[0]["doc_count"] == 1
    assert buckets[0]["key"].startswith("site: ") and buckets[1] == {"key": "info", "doc_count": 40}
    # the hit's value and the bucket key agree, so the field still correlates
    assert out["hits"]["hits"][0]["_source"]["log"]["level"] == buckets[0]["key"]


@pytest.mark.parametrize("value", [*eseval.KEEP_LEVEL_SPELLINGS, *eseval.KEEP_OUTCOME_SPELLINGS,
                                   "Warning", "fatal", "job-step", "HTTP 4xx", "app.engine",
                                   "worker.items", "8.4.1", "2026-08-20T10:00:00.000Z",
                                   "backup-engine"])
def test_ordinary_keep_values_come_back_exactly_as_written(value):
    s = _session()
    doc = {"@timestamp": "2026-08-20T10:00:00.000Z", "log": {"level": value},
           "message": "Worker heartbeat"}
    aggs = {"levels": {"buckets": [{"key": value, "doc_count": 3}]}}
    out = s.scrub_response(_envelope([_hit(doc)], aggs), _level_plan()).output
    assert out["hits"]["hits"][0]["_source"]["log"]["level"] == value
    assert out["aggregations"]["levels"]["buckets"][0]["key"] == value


def test_non_string_keep_values_are_untouched():
    s = _session()
    doc = {"@timestamp": "2026-08-20T10:00:00.000Z", "message": "ok",
           "job": {"counters": {"items": 482913650027, "bytes": 0}},
           "http": {"response": {"status_code": 429}}}
    out = s.scrub_response(_envelope([_hit(doc)]), PLAN).output
    src = out["hits"]["hits"][0]["_source"]
    assert src["job"]["counters"] == {"items": 482913650027, "bytes": 0}
    assert src["http"]["response"]["status_code"] == 429


# -- a learnt name inside a longer keep value --------------------------------
#
# With the vocabulary applied, a job called Harborsync turned the stream
# logs-agent.harborsync_events-prod into logs-agent.<Job-NN>_events-prod in
# the index, dataset and namespace. A learnt or harvested name replaces a
# keep value only when it is the whole value; a seeded one matches anywhere.

_STREAM_INDEX = eseval.backing_index(eseval.STREAM_INDEX)
_SCFG = eseval.stream_name_map()
_SPLAN = elastic.Plan(eseval.STREAM_INDEX)


def _ssession() -> elastic.EsScrubber:
    return elastic.EsScrubber(_SCFG, tier2="none")


def _stream_doc(**extra) -> dict:
    return {"@timestamp": "2026-08-20T10:00:00.000Z",
            "data_stream": {"dataset": "agent.harborsync_events", "type": "logs",
                            "namespace": "harborsync_events-prod"},
            "log": {"level": "info"},
            "message": "Harborsync finished 3 batches", "job": {"name": "Harborsync"}, **extra}


def _stream_plan():
    return elastic.Plan(eseval.STREAM_INDEX, {
        "ds": elastic.AggPlan("terms", "data_stream.dataset", _SCFG.rule("data_stream.dataset"))})


def test_a_learnt_name_inside_a_longer_keep_value_stays_readable():
    s = _ssession()
    s.label_for(_SCFG.rule("job.name"), "Harborsync")      # learnt before this page
    aggs = {"ds": {"buckets": [{"key": "agent.harborsync_events", "doc_count": 3,
                                "key_as_string": "agent.harborsync_events"}]}}
    out = s.scrub_response(_envelope([_hit(_stream_doc(), index=_STREAM_INDEX)], aggs),
                           _stream_plan()).output
    hit = out["hits"]["hits"][0]
    label = s.known["harborsync"]
    assert hit["_index"] == _STREAM_INDEX
    assert hit["_source"]["data_stream"]["dataset"] == "agent.harborsync_events"
    assert hit["_source"]["data_stream"]["namespace"] == "harborsync_events-prod"
    b = out["aggregations"]["ds"]["buckets"][0]
    assert b["key"] == b["key_as_string"] == "agent.harborsync_events"
    # text and identifier fields are untouched by the rule
    assert hit["_source"]["job"]["name"] == label
    assert hit["_source"]["message"] == f"{label} finished 3 batches"
    # marks never leave the scrubber
    assert type(hit["_index"]) is str and type(b["key"]) is str


def test_a_keep_value_that_is_the_whole_learnt_name_is_labelled():
    s = _ssession()
    doc = _stream_doc(service={"name": "  HARBORSYNC "})
    aggs = {"ds": {"buckets": [{"key": "Harborsync", "doc_count": 1}]}}
    out = s.scrub_response(_envelope([_hit(doc, index=_STREAM_INDEX)], aggs), _stream_plan()).output
    label = s.known["harborsync"]
    assert out["hits"]["hits"][0]["_source"]["service"]["name"] == label
    assert out["aggregations"]["ds"]["buckets"][0]["key"] == label


def test_a_seeded_name_still_matches_inside_a_keep_value():
    s = _ssession()
    label = s.seed("Harborsync", "JOB_NAME")
    aggs = {"ds": {"buckets": [{"key": "agent.harborsync_events", "doc_count": 3}]}}
    out = s.scrub_response(_envelope([_hit(_stream_doc(), index=_STREAM_INDEX)], aggs),
                           _stream_plan()).output
    hit = out["hits"]["hits"][0]
    assert "harborsync" not in json.dumps(out).lower()
    assert hit["_source"]["data_stream"]["dataset"] == f"agent.{label}_events"
    assert out["aggregations"]["ds"]["buckets"][0]["key"] == f"agent.{label}_events"
    assert label in hit["_index"]


def test_a_shape_tier_1_recognises_still_matches_inside_a_keep_value():
    s = _ssession()
    s.label_for(_SCFG.rule("job.name"), "Harborsync")
    doc = _stream_doc(service={"name": "moved to lena.moreau@fabrikam.com"})
    out = s.scrub_response(_envelope([_hit(doc, index=_STREAM_INDEX)]), _SPLAN).output
    assert "lena.moreau" not in json.dumps(out)


def test_seeded_labels_survive_a_saved_case(tmp_path):
    s = _ssession()
    label = s.seed("Harborsync", "JOB_NAME")
    s.save_session(tmp_path)
    r = elastic.EsScrubber.load_session(tmp_path, _SCFG, tier2="none")
    assert r.seeded_labels == {label}
    out = r.scrub_response(_envelope([_hit(_stream_doc(), index=_STREAM_INDEX)]), _SPLAN).output
    assert "harborsync" not in json.dumps(out).lower()


def test_unplanned_aggregation_is_refused():
    s = _session()
    with pytest.raises(elastic.Refused) as e:
        s.scrub_response(_envelope([], {"surprise": {"buckets": [{"key": "Fabrikam", "doc_count": 1}]}}),
                         PLAN)
    assert e.value.code == "unplanned_agg"
    with pytest.raises(elastic.Refused) as e:
        s.scrub_response(_envelope([]), elastic.Plan("logs-app-*", {"x": elastic.AggPlan("cardinality", "labels.tenant_id")}))
    assert e.value.code == "malformed"


def _no_index(**shards):
    env = _envelope([])
    env["rawResponse"]["_shards"] = {"total": 0, "successful": 0, "skipped": 0, "failed": 0,
                                     **shards}
    return env


_TERMS_PLAN = elastic.Plan("logs-app-*", {"x": elastic.AggPlan("terms", "labels.tenant_id")})


def test_a_pattern_that_matched_no_index_is_an_empty_answer_not_a_broken_reply():
    """Elasticsearch answers a pattern with no index behind it with zero
    shards, zero hits and no aggregations block. That was refused
    ``malformed``; it is a zero."""
    out = _session().scrub_response(_no_index(), _TERMS_PLAN).output
    assert out["hits"] == {"total": {"value": 0, "relation": "eq"}, "hits": []}
    assert "aggregations" not in out


@pytest.mark.parametrize("change", [
    lambda env: env["rawResponse"]["_shards"].update(total=3, successful=3),
    lambda env: env["rawResponse"]["_shards"].update(failed=1),
    lambda env: env["rawResponse"]["_shards"].update(total="0"),
    lambda env: env["rawResponse"]["_shards"].update(total=False),
    lambda env: env["rawResponse"].pop("_shards"),
    lambda env: env["rawResponse"]["hits"].update(total={"value": 4, "relation": "eq"}),
    lambda env: env["rawResponse"]["hits"].update(total={"value": 0, "relation": "gte"}),
])
def test_every_other_reply_without_its_aggregations_stays_refused(change):
    env = _no_index()
    change(env)
    with pytest.raises(elastic.Refused) as e:
        _session().scrub_response(env, _TERMS_PLAN)
    assert e.value.code == "malformed"
    assert str(e.value).startswith("response withheld: planned aggregations missing (shards ")


def test_the_refusal_for_missing_aggregations_carries_counts_and_nothing_from_the_reply():
    env = _no_index(total="Tailspin")
    env["rawResponse"]["hits"]["total"] = {"value": "Contoso", "relation": "eq"}
    with pytest.raises(elastic.Refused) as e:
        _session().scrub_response(env, _TERMS_PLAN)
    assert str(e.value) == "response withheld: planned aggregations missing (shards ?, hits ?)"
    env = _no_index(total=5, successful=5)
    with pytest.raises(elastic.Refused) as e:
        _session().scrub_response(env, _TERMS_PLAN)
    assert str(e.value) == "response withheld: planned aggregations missing (shards 5, hits 0)"


def test_bucket_and_hit_caps_are_enforced():
    s = _session()
    too_many = [_hit(APP_DOC, _id=f"d{i}") for i in range(CFG.max_hits + 1)]
    with pytest.raises(elastic.Refused) as e:
        s.scrub_response(_envelope(too_many), PLAN)
    assert e.value.code == "size_cap"


def test_bucket_cap_backstop_holds_for_what_the_grammar_pre_flight_cannot_predict():
    """esquery refuses a histogram that would overrun max_buckets before it is
    sent; this cap stays for a reply that has more anyway (a clock across a
    bucket edge from ours, an upstream that ignores the request)."""
    hist = elastic.Plan("logs-app-*", {"t": elastic.AggPlan("date_histogram", "@timestamp",
                                                            CFG.rule("@timestamp"))})

    def buckets(n):
        return {"t": {"buckets": [{"key": 1_787_227_200_000 + i * 3_600_000, "doc_count": 1}
                                  for i in range(n)]}}

    assert len(_session().scrub_response(_envelope([], buckets(CFG.max_buckets)), hist)
               .output["aggregations"]["t"]["buckets"]) == CFG.max_buckets
    with pytest.raises(elastic.Refused) as e:
        _session().scrub_response(_envelope([], buckets(CFG.max_buckets + 1)), hist)
    assert e.value.code == "size_cap"


def test_seed_and_resolve_label_and_session_round_trip(tmp_path):
    s = _session()
    lab = s.seed("Fabrikam Industries")
    srv = s.seed("ctr-apj-003", "SERVER_NAME")
    assert lab.startswith("<Org-") and srv == "ctr-apj-s01"
    assert s.resolve_label(lab) == ("Fabrikam Industries", "ORG_NAME")
    assert s.resolve_label(srv) == ("ctr-apj-003", "SERVER_NAME")
    assert s.resolve_label("<Org-99>") is None
    first = s.scrub_response(_envelope([_hit(APP_DOC)]), PLAN).output
    server_label = first["hits"]["hits"][0]["_source"]["agent"]["name"]
    assert server_label == "ctr-amer-s02"  # the seeded apj server took s01
    before = dict(s.mapping)
    d = s.save_session(tmp_path / "case")
    assert (d / "vault.json").exists() and (d / "session.json").exists()
    s2 = elastic.EsScrubber.load_session(d, CFG, tier2="none")
    assert s2.mapping == before
    # new values after a restore get new labels, never a reused one
    new = s2.seed("ctr-apj-250", "SERVER_NAME")
    assert new not in before and new.startswith("ctr-apj-s")
    out = s2.scrub_response(_envelope([_hit(APP_DOC)]), PLAN).output
    assert out["hits"]["hits"][0]["_source"]["agent"]["name"] == server_label


def _old_case_with_log_words(tmp_path):
    """A case as code before the log-vocabulary trim saved it: tier 2 had
    called the bare words "Info" and "ERROR" organisations, so they were
    vaulted and became known values, next to a real organisation that only
    contains a log word."""
    old = _session()
    words = {"Info": old._label("ORG_NAME", "Info"), "ERROR": old._label("ORG_NAME", "ERROR")}
    real = old._label("ORG_NAME", "Info Systems")
    assert old._find_known("Info") and old._find_known("error")  # the old state
    return old.save_session(tmp_path / "case"), words, real


def test_a_saved_case_does_not_bring_back_log_words_as_known_values(tmp_path):
    from hider import research

    d, words, real = _old_case_with_log_words(tmp_path)
    s = elastic.EsScrubber.load_session(d, CFG, tier2="none")
    doc = copy.deepcopy(APP_DOC)
    doc["log"]["level"] = "Info"
    doc["event"]["outcome"] = "error"
    doc["message"] = "Info: nightly job for Info Systems started, no ERROR"
    out = s.scrub_response(_envelope([_hit(doc)]), PLAN).output["hits"]["hits"][0]["_source"]
    # the log words are left alone, in keep fields and in message text
    assert out["log"]["level"] == "Info" and out["event"]["outcome"] == "error"
    assert out["message"] == f"Info: nightly job for {real} started, no ERROR"
    # a value that only contains a log word is still a known value
    assert s._find_known("for Info Systems") and not s._find_known("Info") \
        and not s._find_known("error")
    # the query side follows: a phrase with the word is no longer a known value
    esquery.compile_query({"index": "logs-app-*", "filters": [
        {"field": "message", "op": "phrase", "value": "Info started"}]}, CFG, s)
    # the old labels still unmask answers written before, and survive a re-save
    for value, label in words.items():
        assert s.mapping[label] == value
        assert research.unmask(f"see {label}", s.mapping)[0] == f"see {value}"
    s.save_session(d)
    again = json.loads((d / "session.json").read_text())["mapping"]
    assert {again[lab] for lab in words.values()} == set(words)


def test_text_longer_than_the_cap_is_truncated_then_scrubbed():
    s = _session()
    cfg = elastic.ElasticConfig(CFG.indices, CFG.fields, max_text_chars=60)
    s = elastic.EsScrubber(cfg, tier2="none")
    doc = copy.deepcopy(APP_DOC)
    doc["message"] = "x" * 100 + " Fabrikam Industries"
    out = s.scrub_response(_envelope([_hit(doc)]), PLAN).output
    msg = out["hits"]["hits"][0]["_source"]["message"]
    assert msg.endswith("[truncated]") and "Fabrikam" not in msg


def test_with_tier2_the_fixture_pages_come_out_clean():
    """The classifier adds spans, never removes protection: run the example
    fixture with tier 2 on and hold the same zero-leak property."""
    fx = eseval.generate(docs=120)
    engine = eseval.StubEngine(fx, CFG.indices)
    s = _session("classifier")
    eseval.learn_vocabulary(s, engine)  # what the bridge does before the first page
    body = {"size": 40, "query": {"match_all": {}}, "_source": {"includes": CFG.source_includes()}}
    for index in CFG.indices:
        raw = engine.search(index, body)
        out = s.scrub_response({"rawResponse": raw}, elastic.Plan(index)).output
        assert eseval._leaks(out, fx.truth) == []
    assert s.degraded == 0


# -- generic log vocabulary through the scrubber, sweep included --------------

_LOG_WORDS = ["Warning", "Info", "Error", "Debug", "Warn", "Critical", "Completed", "Failed",
              "Retry", "INFO", "ERROR"]
_SHAPES = [("{w} Lena Moreau signed in", "Lena Moreau"), ("user Lena Moreau {w}", "Lena Moreau"),
           ("Lena Moreau {w} on sync", "Lena Moreau"), ("{w} Contoso Holdings throttled",
                                                         "Contoso Holdings")]


@pytest.fixture(scope="module")
def tier2_scrubber_factory():
    return lambda: elastic.EsScrubber(CFG, tier2="classifier")


@pytest.mark.parametrize("shape,name", _SHAPES)
def test_log_vocabulary_survives_in_keep_fields_and_message_text(tier2_scrubber_factory, shape, name):
    """The word is in log.level and job.status (keep) and in the message; the
    name beside it is labelled. Before the tier 2 vocabulary rule the word
    became a known value and the sweep replaced it in the keep fields."""
    failures = []
    for w in _LOG_WORDS:
        s = tier2_scrubber_factory()
        doc = {"@timestamp": "2026-08-20T10:00:00Z", "log": {"level": w},
               "job": {"status": w}, "message": shape.format(w=w)}
        out = s.scrub_response(_envelope([_hit(doc)]), PLAN).output["hits"]["hits"][0]["_source"]
        if out["log"]["level"] != w or out["job"]["status"] != w:
            failures.append(f"{w}: keep fields became {out['log']['level']!r}/{out['job']['status']!r}")
        if not any(t.strip(":,") == w for t in out["message"].split()):
            failures.append(f"{w}: message lost it: {out['message']!r}")
        if any(part in out["message"] for part in name.split()):
            failures.append(f"{w}: name leaked: {out['message']!r}")
        if any(pipeline_word(v) for v in s.mapping.values()):
            failures.append(f"{w}: a log word was mapped: {sorted(s.mapping.values())}")
    assert not failures, failures


def pipeline_word(value: str) -> bool:
    from hider import pipeline
    return all(pipeline.is_log_word(t) for t in value.split())


@pytest.mark.parametrize("patch,why", [
    ({"isRunning": True}, "still running"),
    ({"isPartial": True}, "partial results"),
    ({"timed_out": True}, "timed out"),
])
def test_incomplete_refusals_say_how_to_narrow(patch, why):
    env = _envelope([_hit(APP_DOC)])
    if "timed_out" in patch:
        env["rawResponse"]["timed_out"] = True
    else:
        env.update(patch)
    with pytest.raises(elastic.Refused) as e:
        _session().scrub_response(env, PLAN)
    assert e.value.code == "incomplete" and why in e.value.message
    assert "shorter time window" in e.value.message and "phrase" in e.value.message
    assert "index pattern" in e.value.message


def test_a_job_named_only_in_free_text_is_labelled_on_a_fresh_case():
    """The es-eval leak: a status message names a job whose name is in no
    identifier field on the page, on the first call of a fresh case, so
    neither harvesting nor a session's memory can know it. The site map
    declares JOB_NAME an identifier, and the message introduces the name
    with the word "job": that reference is labelled, with the same label
    the name gets as a field value, so correlation survives."""
    doc = copy.deepcopy(APP_DOC)
    doc["job"]["name"] = "Mailbox Sweep"
    doc["job"]["status_message"] = ("Job Harbor Nightly (7c1d2e3f-4a5b-4c6d-8e9f-0a1b2c3d4e5f) "
                                    "scheduled on ctr-amer-042, 61 sites enqueued")
    doc["message"] = "Backup job Fernhill Weekly for tenant Fabrikam Industries completed with 3 warnings"
    s = _session()
    out = s.scrub_response(_envelope([_hit(doc)]), PLAN).output["hits"]["hits"][0]["_source"]
    blob = json.dumps(out)
    assert "Harbor Nightly" not in blob and "Fernhill Weekly" not in blob
    assert out["job"]["status_message"].startswith("Job <Job_Name-")
    # the reference and the field value share one label
    label = s._scrub_text("job Harbor Nightly queued").split()[1]
    assert s.label_for(CFG.rule("job.name"), "Harbor Nightly") == label
    # the word "job" before ordinary text stays ordinary
    for line in ("Scheduler tick: 3 jobs due, 2 running", "picked up job for the queue",
                 "job failed, see Retry policy", "Job Failed (timeout) on the worker"):
        assert s._scrub_text(line) == line


@pytest.mark.parametrize("line", [
    "Job Name: Harbor Nightly, Job Type: Full, Job Id 12",
    "Total count of failed items: 3 (Job Status = Warning)",
    "Job Details follow, Job Summary: none",
    "Job Sync: started",          # a key by its colon
    "Job Team is waiting",        # an ordinary word
])
def test_a_key_word_after_job_is_not_a_job_name_and_hides_nothing_later(line):
    """On a real cluster "Job Name: ..." made "Name" a job name, and the
    case then hid the words "name" and "type" in every later message."""
    s = _session()
    s._scrub_text(line)
    later = "the name and type of the job status: no details, no summary, sync team"
    assert s._scrub_text(later) == later
    for word in ("name", "type", "status", "details", "summary", "sync", "team"):
        assert jsonscrub_norm(word) not in s.known


def jsonscrub_norm(v: str) -> str:
    from hider import jsonscrub
    return jsonscrub._norm(v)


def test_a_job_named_after_the_word_job_is_still_labelled_beside_a_key():
    s = _session()
    out = s._scrub_text("Job Name: Harbor Nightly; Job Harbor Nightly (12) queued; job Fernhill started")
    assert "Harbor Nightly" not in out and "Fernhill" not in out
    assert out.startswith("Job Name: <Job_Name-")


def test_a_short_or_ordinary_name_found_in_text_is_masked_there_and_spreads_nowhere(monkeypatch):
    """A text tier (a profile entry, the classifier) that takes "IS" for an
    organisation must not make the case hide "is" from then on."""
    s = _session()
    real = s.pipe.detect

    def detect(line):
        found, degraded = real(line)
        for word, etype in (("IS", "ORG_NAME"), ("Harbor Ridge", "ORG_NAME")):
            i = line.find(word)
            if i >= 0:
                found = list(found) + [pipeline.Span(i, i + len(word), etype, 0.9, "tier1")]
        return found, degraded

    monkeypatch.setattr(s.pipe, "detect", detect)
    first = s._scrub_text("(Team: IS Department of Harbor Ridge)")
    assert " IS " not in first and "Harbor Ridge" not in first
    later = s._scrub_text("EWS is blocked by policy at harbor ridge")
    assert later.startswith("EWS is blocked by policy at <Org-")


def test_the_classifier_claims_nothing_inside_the_call_of_a_stack_frame():
    """On a real cluster tier 2 took a parameter type in a frame for an
    organisation; 0 of the 23 names it found in text in that case were a
    customer's. Tier 1 and the text after the call are not touched."""
    s = _session("classifier")
    frames = [
        "   at System.Net.Http.HttpClient.SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)",
        "   at Polly.Retry.AsyncRetryEngine.ImplementationAsync[TResult](Func`3 action, Context context, CancellationToken cancellationToken)",
        "   at Tailspin.Console.Sync.<>c__DisplayClass4_0.<RunAsync>b__0(ResilienceContext context, StatsReporter statsReporter)",
        "\tat com.tailspin.sync.Worker.run(Worker.java:120)",
    ]
    for line in frames:
        assert s._scrub_text(line) == line
    assert not any(v in ("cancellationtoken", "resiliencecontext") for v in s.known)
    # a shaped value in a frame is still tier 1's, and the path after the call is still read
    out = s._scrub_text("   at Tailspin.Sync.Run(String user = lena.moreau@fabrikam.com) in "
                        "C:\\Users\\lena.moreau\\src\\Sync.cs:line 12")
    assert "lena.moreau" not in out and "fabrikam.com" not in out
    # outside a frame the classifier works as before
    line = "Backup for Harbor Ridge Holdings was cancelled by the operator"
    assert s._scrub_text(line) == _session("classifier")._scrub_text(line)


# -- job names with no marker: the case's job-name vocabulary ------------------
#
# "Harbour Nightly finished with warnings": no "job" in front, so _JOB_REF
# cannot see it, and the job's own job.name field is on another document, so
# a fresh case's first page cannot harvest it. The bridge reads every job
# name from the cluster before that page (EsScrubber.vocabulary_request).


#: the build reads one field per request, job names first
VOCAB_ORDER = ["job.name", "labels.resource_name", "labels.site_name",
               "labels.tenant_full_name", "labels.tenant_name"]


def _vocab_reply(*names: str, more: bool = False) -> dict:
    """One composite page of one field. ``more`` claims a full page, so the
    build asks for another."""
    node = {"buckets": [{"key": {elastic.VOCABULARY_SOURCE: n}, "doc_count": 1} for n in names]}
    if names and more:
        node["after_key"] = {elastic.VOCABULARY_SOURCE: names[-1]}
    return {"isPartial": False, "isRunning": False, "rawResponse": {
        "took": 1, "timed_out": False, "hits": {"total": {"value": 0, "relation": "eq"}, "hits": []},
        "aggregations": {f"{elastic.VOCABULARY_AGG}_0": node}}}


def _count_reply(n: int) -> dict:
    """The distinct-count probe's reply: one cardinality value, which is
    what every field is asked for before it is paged."""
    return {"isPartial": False, "isRunning": False, "rawResponse": {
        "took": 1, "timed_out": False, "hits": {"total": {"value": 0, "relation": "eq"}, "hits": []},
        "aggregations": {elastic.VOCABULARY_COUNT_AGG: {"value": n}}}}


def _is_count(req: dict) -> bool:
    return elastic.VOCABULARY_COUNT_AGG in req["params"]["body"]["aggs"]


def _page_names(page: dict) -> int:
    agg = page["rawResponse"]["aggregations"][f"{elastic.VOCABULARY_AGG}_0"]
    return len(agg["buckets"])


def _build(cfg, *pages: dict, clock=None) -> elastic.VocabularyBuild:
    """Drive a build, answering each request with the next page; a page not
    given is an empty one (that field has no values). A field's distinct
    count is answered first, as the cluster answers it."""
    build = elastic.VocabularyBuild(cfg, 0.0, 86400.0, clock=clock)
    queue = list(pages)
    while build.pending():
        req = build.request()
        if _is_count(req):
            build.feed(_count_reply(_page_names(queue[0]) if queue else 0))
            continue
        build.feed(queue.pop(0) if queue else _vocab_reply())
    return build


def _learn(s, cluster: str, *names_by_field: dict, now: float | None = None):
    """Build from fixed pages and apply the result, as the bridge does."""
    build = _build(s.config, *names_by_field)
    return s.apply_vocabulary(cluster, build.result(), now=now)


def _for(field: str, *names: str, **kw) -> list[dict]:
    """Pages for a build where only ``field`` has values."""
    at = VOCAB_ORDER.index(field)
    return [_vocab_reply() for _ in range(at)] + [_vocab_reply(*names, **kw)]


def test_the_fixture_names_jobs_with_no_marker_on_documents_without_the_field():
    """The shapes es-eval must see: a name with no "job" before it, in a
    message whose document has no job field; its job.name is elsewhere."""
    fx = eseval.generate()
    for job, message, _ in eseval.UNMARKED_JOBS:
        assert job in message and not re.search(r"(?i)\bjob\s+" + re.escape(job), message)
        holders = [d for d in fx.docs if d.source.get("message") == message]
        assert len(holders) == 1 and "job" not in holders[0].source
        assert any(d.source.get("job", {}).get("name") == job for d in fx.docs)
        assert fx.truth[job] == "JOB_NAME"


@pytest.mark.parametrize("job,message,_phrase", eseval.UNMARKED_JOBS)
def test_an_unmarked_job_name_is_one_label_on_a_fresh_cases_first_page(job, message, _phrase):
    fx = eseval.generate()
    engine = eseval.StubEngine(fx, CFG.indices)
    bare = _session()
    assert job in bare._scrub_text(message)  # why the vocabulary exists
    s = _session()
    counts, _ = eseval.learn_vocabulary(s, engine)
    assert counts["job.name"] >= len(eseval.UNMARKED_JOBS)
    out = s._scrub_text(message)
    label = s.known[job.casefold()]
    assert out == message.replace(job, label) and job not in out
    assert s.types[label] == "JOB_NAME"


def test_the_vocabulary_request_is_fixed_and_carries_no_value():
    """One field, one request, an exists filter on that field, and nothing
    from a query or from Claude anywhere in it."""
    s = _session()
    build = elastic.VocabularyBuild(CFG, 1_787_140_800.0, 1_787_227_200.0)
    q = build.request()
    assert q["params"]["index"] == ",".join(CFG.indices) and q["params"]["ignore_unavailable"]
    body = q["params"]["body"]
    assert body["size"] == 0
    # job names first: a message naming a tenant carries the tenant fields,
    # a message naming a job usually does not
    assert build.field == "job.name"
    assert body["query"] == {"bool": {"filter": [
        {"range": {"@timestamp": {"gte": "2026-08-19T12:00:00.000Z",
                                  "lte": "2026-08-20T12:00:00.000Z"}}},
        {"exists": {"field": "job.name"}}]}}
    # the field's distinct count comes first, so a field too wide to read is
    # never paged: one aggregation, no paging, precision asked for at the cap
    assert body["aggs"] == {elastic.VOCABULARY_COUNT_AGG: {"cardinality": {
        "field": "job.name",
        "precision_threshold": min(elastic.VOCABULARY_PRECISION_CEILING, CFG.vocabulary_max)}}}
    build.feed(_count_reply(12))
    body = build.request()["params"]["body"]
    assert body["aggs"] == {f"{elastic.VOCABULARY_AGG}_0": {"composite": {
        "size": elastic.VOCABULARY_PAGE,
        "sources": [{elastic.VOCABULARY_SOURCE: {"terms": {"field": "job.name"}}}]}}}
    s.seed("Contoso Group")
    assert "Contoso" not in json.dumps(build.request())


def test_the_build_reads_one_field_at_a_time_in_pages():
    first = [f"Orchard Sweep {i:05d}" for i in range(elastic.VOCABULARY_PAGE)]
    build = elastic.VocabularyBuild(CFG, 0.0, 86400.0)
    build.request()
    build.feed(_count_reply(len(first) + 1))
    req = build.request()
    assert "after" not in req["params"]["body"]["aggs"][f"{elastic.VOCABULARY_AGG}_0"]["composite"]
    build.feed(_vocab_reply(*first, more=True))
    # the same field again, from where it stopped
    assert build.field == "job.name" and build.pending()
    comp = build.request()["params"]["body"]["aggs"][f"{elastic.VOCABULARY_AGG}_0"]["composite"]
    assert comp["after"] == {elastic.VOCABULARY_SOURCE: first[-1]}
    build.feed(_vocab_reply("Harbour Nightly"))
    # a short page ends the field and the next one begins
    assert build.field == VOCAB_ORDER[1] and build.pending()
    assert build.progress()["fields_done"] == 1
    while build.pending():
        req = build.request()
        build.feed(_count_reply(0) if _is_count(req) else _vocab_reply())
    vocab = build.result()
    assert vocab.counts["job.name"] == elastic.VOCABULARY_PAGE + 1
    # two pages for the field with values, one for each of the others, and
    # one distinct count each before them
    assert build.requests == 2 + len(VOCAB_ORDER) - 1 + len(VOCAB_ORDER)
    assert build.probes == len(VOCAB_ORDER)
    s = _session()
    s.apply_vocabulary("c", vocab)
    assert "harbour nightly" in s.known  # the last page's names are learnt too


def test_a_build_is_applied_to_a_case_without_reading_anything():
    s = _session()
    assert not s.vocabulary_applied("emea")
    build = _build(CFG, *_for("job.name", "Harbour Nightly"))
    counts = s.apply_vocabulary("emea", build.result())
    assert counts["job.name"] == 1 and s.vocabulary_applied("emea")
    assert "harbour nightly" in s.known
    # a second cluster is its own vocabulary
    assert not s.vocabulary_applied("amer")


@pytest.mark.parametrize("reply,code", [
    ({"error": {"type": "search_phase_execution_exception", "reason": "x"}, "status": 500},
     "upstream_error"),
    ({**_vocab_reply("Harbour Nightly"), "isPartial": True}, "vocabulary"),
    ({"isPartial": False, "isRunning": False,
      "rawResponse": {"timed_out": False, "hits": {"hits": []}}}, "vocabulary"),
    ("not an object", "vocabulary"),
])
def test_a_build_that_cannot_be_read_teaches_nothing(reply, code):
    s = _session()
    build = elastic.VocabularyBuild(CFG, 0.0, 86400.0)
    build.request()
    with pytest.raises(elastic.Refused) as e:
        build.feed(reply)
    assert e.value.code == code and build.failed == code
    with pytest.raises(elastic.Refused):
        build.result()                      # and nothing can be taken from it
    assert not s.vocabulary_applied("c")


def test_a_page_that_is_not_the_shape_it_was_asked_for_refuses():
    """A composite bucket key is an object with the source in it, never a
    bare string (which is what a terms aggregation returns)."""
    build = elastic.VocabularyBuild(CFG, 0.0, 86400.0)
    build.request()
    build.feed(_count_reply(1))
    build.request()
    with pytest.raises(elastic.Refused) as e:
        build.feed({"isPartial": False, "isRunning": False, "rawResponse": {
            "timed_out": False, "aggregations": {f"{elastic.VOCABULARY_AGG}_0": {
                "buckets": [{"key": "Harbour Nightly", "doc_count": 1}]}}}})
    assert e.value.code == "vocabulary" and "Harbour" not in e.value.message


def test_a_field_the_map_lists_over_its_ceiling_abandons_the_build():
    """A field the site map names in vocabulary.fields: the map asked for
    that field to be read, and reading most of it is not that. The count
    refuses it before a single page is asked for."""
    raw = json.loads(elastic.EXAMPLE.read_text())
    raw["vocabulary"]["max"] = 2
    cfg = elastic.parse(raw, source="t")
    s = elastic.EsScrubber(cfg, tier2="none")
    ok = _build(cfg, *_for("job.name", "Harbour Nightly"))
    assert s.apply_vocabulary("c", ok.result())["job.name"] == 1
    assert s.vocabulary_report()["near_cap"] == []
    build = elastic.VocabularyBuild(cfg, 0.0, 86400.0)
    build.request()
    with pytest.raises(elastic.Refused) as e:
        build.feed(_count_reply(3))
    assert e.value.code == "vocabulary"
    assert "job.name has about 3 distinct values" in e.value.message
    # and it says which way out: both of them, naming the field
    assert "vocabulary.fields" in e.value.message and "vocabulary.max" in e.value.message
    assert "oak creek holdings" not in s.known


def test_a_field_in_the_default_set_over_its_ceiling_is_left_out():
    """The same field where the map has no vocabulary section: the default
    set is everything learnable, so one id-shaped field must not take the
    build down with it. It is left out, the rest is read, and the decision
    is handed back for the caller to save."""
    raw = json.loads(elastic.EXAMPLE.read_text())
    del raw["vocabulary"]
    cfg = elastic.parse(raw, source="t")
    assert cfg.vocabulary_fields is None
    build = elastic.VocabularyBuild(dataclasses.replace(cfg, vocabulary_max=2), 0.0, 86400.0)
    build.request()
    build.feed(_count_reply(9))                 # job.name, too wide
    assert build.pending() and build.field == VOCAB_ORDER[1]
    assert build.dropped == {"job.name": 9}
    assert build.progress()["over_cap"] == {"job.name": 9}
    while build.pending():
        req = build.request()
        build.feed(_count_reply(1) if _is_count(req) else _vocab_reply("Fernhill Row"))
    vocab = build.result()
    assert "job.name" not in vocab.fields       # nothing partial was kept
    assert vocab.counts["labels.tenant_name"] == 1
    assert build.take_dropped() == {"job.name": 9}
    # a build told about it does not ask again, and does not page it
    again = elastic.VocabularyBuild(dataclasses.replace(cfg, vocabulary_max=2), 0.0, 86400.0,
                                    over_cap={"job.name": {"count": 9, "at": 0.0}})
    assert [r.pattern for r in again.rules] == VOCAB_ORDER[1:]
    assert again.field != "job.name"


def test_a_count_near_the_cap_is_read_toward_the_build_finishing():
    """The count is approximate, so the margin decides what "near the cap"
    means - and it goes whichever way keeps the build running. A default
    field just under the cap is left out (the build carries on without it);
    a listed field just under it is paged, because there "over the cap"
    means refusing the slice, and the exact page count should be what does
    that."""
    raw = json.loads(elastic.EXAMPLE.read_text())
    near = int(elastic.DEFAULT_VOCABULARY_MAX * (1 - elastic.VOCABULARY_PROBE_MARGIN / 2))
    listed = elastic.parse(raw, source="t")
    build = elastic.VocabularyBuild(listed, 0.0, 86400.0)
    build.request()
    build.feed(_count_reply(near))              # listed: read it, do not refuse
    assert build.field == "job.name" and not build.dropped
    assert not _is_count(build.request())       # the next request is a page
    del raw["vocabulary"]
    build = elastic.VocabularyBuild(elastic.parse(raw, source="t"), 0.0, 86400.0)
    build.request()
    build.feed(_count_reply(near))              # default: leave it out
    assert build.dropped == {"job.name": near} and build.field != "job.name"


def test_the_ceiling_counts_a_whole_build_not_one_page_of_it():
    """The exact page-time count is still the backstop: an approximate
    count under the cap does not license reading past it."""
    raw = json.loads(elastic.EXAMPLE.read_text())
    raw["vocabulary"]["max"] = elastic.VOCABULARY_PAGE
    cfg = elastic.parse(raw, source="t")
    full = [f"Orchard Sweep {i:05d}" for i in range(elastic.VOCABULARY_PAGE)]
    build = elastic.VocabularyBuild(cfg, 0.0, 86400.0)
    build.request()
    build.feed(_count_reply(elastic.VOCABULARY_PAGE))   # the count says it fits
    build.request()
    build.feed(_vocab_reply(*full, more=True))
    build.request()
    with pytest.raises(elastic.Refused) as e:
        build.feed(_vocab_reply("Harbour Nightly"))
    assert e.value.code == "vocabulary" and "more than" in e.value.message


def test_a_build_over_its_time_budget_is_abandoned():
    """The budget is the whole build's, measured on an injectable clock so
    the stub can charge what a real page costs."""
    raw = json.loads(elastic.EXAMPLE.read_text())
    raw["vocabulary"]["budget_s"] = 60
    cfg = elastic.parse(raw, source="t")
    ticks = iter([0.0, 1.0, 20.0, 40.0, 61.0, 61.0])
    build = elastic.VocabularyBuild(cfg, 0.0, 86400.0, clock=lambda: next(ticks))
    full = [f"Orchard Sweep {i:05d}" for i in range(elastic.VOCABULARY_PAGE)]
    build.request()
    build.feed(_count_reply(3 * elastic.VOCABULARY_PAGE))   # 1s: the count
    build.request()
    build.feed(_vocab_reply(*full, more=True))      # 20s
    build.request()
    build.feed(_vocab_reply(*full, more=True))      # 40s
    build.request()
    with pytest.raises(elastic.Refused) as e:       # 61s: over
        build.feed(_vocab_reply(*full, more=True))
    assert e.value.code == "vocabulary" and "budget_s" in e.value.message
    assert "4 requests" in e.value.message and "0 of 5 fields" in e.value.message


def test_the_index_saves_the_names_private_to_the_user_and_reloads_them(tmp_path):
    """The build is expensive and paid once per bridge, so its result is
    saved. It holds real customer names, so the directory is 0700 and the
    file 0600, and it lives under the (gitignored) sessions directory."""
    index = elastic.VocabularyIndex(tmp_path / "es")
    built = _build(CFG, *_for("job.name", "Harbour Nightly", "Quillon Ledger Export")).result()
    index.put("emea", built)
    path = tmp_path / "es" / elastic.VocabularyIndex.FILENAME
    assert path.exists()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    again = elastic.VocabularyIndex(tmp_path / "es")
    held = again.get("emea")
    assert held is not None and held.counts["job.name"] == 2
    assert held.covered_from == built.covered_from and held.covered_until == built.covered_until
    assert again.get("amer") is None
    # a second read folds in: values are not duplicated, and the cover
    # grows **for the field that was read** - the others keep their own
    # range, and the cluster's range is what every field covers
    later = elastic.ClusterVocabulary(built.covered_until, built.covered_until + 600.0,
                                      0.0, {"job.name": ["Harbour Nightly", "Kittiwake"]})
    again.put("emea", later)
    merged = again.get("emea")
    assert merged.counts["job.name"] == 3
    assert merged.cover("job.name") == (built.covered_from, later.covered_until)
    assert merged.cover("labels.tenant_name") == (built.covered_from, built.covered_until)
    assert merged.covered_from == built.covered_from
    assert merged.covered_until == built.covered_until
    # the saved file records a range per field and no range for the cluster
    saved = json.loads(path.read_text())
    assert saved["schema"] == elastic.VocabularyIndex.SCHEMA
    entry = saved["clusters"]["emea"]
    assert "covered_from" not in entry and "covered_until" not in entry
    assert entry["covers"]["job.name"] == [built.covered_from, later.covered_until]


def test_an_unreadable_or_foreign_vocabulary_file_is_ignored_not_trusted(tmp_path):
    d = tmp_path / "es"
    d.mkdir(mode=0o700)
    (d / elastic.VocabularyIndex.FILENAME).write_text("{ not json")
    assert elastic.VocabularyIndex(d).clusters == {}
    (d / elastic.VocabularyIndex.FILENAME).write_text(json.dumps(
        {"schema": "something.else", "clusters": {"emea": {"covered_from": 0,
                                                           "covered_until": 1, "fields": {}}}}))
    assert elastic.VocabularyIndex(d).clusters == {}


def test_a_site_with_no_learnable_field_is_ready_not_for_ever_building(tmp_path):
    """Nothing to read is not the same as not having read it yet: a map
    that lists no vocabulary field would otherwise refuse every case for
    ever, waiting for a build that never starts."""
    raw = json.loads(elastic.EXAMPLE.read_text())
    raw["vocabulary"] = {"fields": []}
    off = elastic.parse(raw, source="t")
    assert elastic.VocabularyIndex(tmp_path / "es").report("emea", off)["state"] == "ready"
    assert elastic.VocabularyIndex(tmp_path / "es").report("emea", CFG)["state"] == "building"


def _cover(cfg, start: float, until: float) -> elastic.ClusterVocabulary:
    """A slice that read every vocabulary field of ``cfg`` over a range and
    found nothing: it covers the range for each of them."""
    return elastic.ClusterVocabulary(start, until, 0.0,
                                     {r.pattern: [] for r in cfg.vocabulary_rules})


def test_the_index_report_is_counts_and_state_never_a_name(tmp_path):
    index = elastic.VocabularyIndex(tmp_path / "es")
    assert index.report("emea", CFG)["state"] == "building"
    built = _build(CFG, *_for("job.name", "Harbour Nightly")).result()
    index.put("emea", built)
    now = built.covered_until
    # one day of cover is not enough to answer a case: the state says so
    r = index.report("emea", CFG, now=now)
    assert r["state"] == "building" and not r["serving"] and r["fields"]["job.name"] == 1
    assert "Harbour" not in json.dumps(r)
    # two days is, and the state says the rest is still coming. A slice
    # covers the fields it read: one with no fields covers nothing
    index.put("emea", elastic.ClusterVocabulary(now - 2 * 86400.0, now - 86400.0, 0.0, {}))
    assert not index.report("emea", CFG, now=now)["serving"]
    index.put("emea", _cover(CFG, now - 2 * 86400.0, now - 86400.0))
    r = index.report("emea", CFG, now=now)
    assert r["state"] == "extending" and r["serving"] and not r["complete"]
    assert r["covered_days"] == 2.0 and r["wanted_days"] == CFG.vocabulary_days
    # the whole of vocabulary.days is "ready"
    index.put("emea", _cover(CFG, now - CFG.vocabulary_days * 86400.0, now - 2 * 86400.0))
    full = index.report("emea", CFG, now=now)
    assert full["state"] == "ready" and full["complete"]
    # past the refresh interval a top-up is due, which is not stale: the
    # first two days at sign-in take longer than the interval to read
    due = index.report("emea", CFG, now=now + elastic.VOCABULARY_REFRESH_S + 1)
    assert due["state"] == "top_up_due" and due["serving"]
    # stale is a top-up overdue by more than a slice's budget
    late = now + elastic.VOCABULARY_REFRESH_S + CFG.vocabulary_budget_s + 1
    stale = index.report("emea", CFG, now=late)
    assert stale["state"] == "stale" and stale["age_s"] > elastic.VOCABULARY_REFRESH_S


def test_the_vocab_line_says_top_up_due_and_keeps_stale_for_an_overdue_one():
    from hider import esbridge

    v = {"fields": {"job.name": 3}, "max": 50000, "covered_days": 2.0, "wanted_days": 30,
         "serving": True, "age_s": 976.9}
    due = esbridge.vocabulary_line({**v, "state": "top_up_due"})
    assert "top-up due (976.9s old)" in due and "stale" not in due
    assert "not known until the top-up finishes" in due
    running = esbridge.vocabulary_line({**v, "state": "top_up_due", "topping_up": True})
    assert "top-up running (976.9s old)" in running
    stale = esbridge.vocabulary_line({**v, "state": "stale", "refused": "upstream"})
    assert "stale" in stale and "TOP-UP OVERDUE (upstream)" in stale


def test_a_build_is_only_a_vocabulary_once_every_field_is_done():
    build = elastic.VocabularyBuild(CFG, 0.0, 86400.0)
    build.request()
    build.feed(_count_reply(1))
    build.request()
    build.feed(_vocab_reply("Harbour Nightly"))
    assert build.pending()
    with pytest.raises(elastic.Refused) as e:
        build.result()
    assert e.value.code == "vocabulary"

@pytest.mark.parametrize("key,value", [("max", 0), ("max", 300_000), ("days", 0), ("days", "30"),
                                       ("budget_s", 0), ("budget_s", 9000)])
def test_vocabulary_settings_are_bounded(key, value):
    raw = json.loads(elastic.EXAMPLE.read_text())
    raw["vocabulary"][key] = value
    with pytest.raises(elastic.ConfigError, match=f"vocabulary.{key}"):
        elastic.parse(raw, source="t")


def test_with_no_vocabulary_section_every_learnable_field_is_read():
    """The default is everything a site map would be *allowed* to list, not
    job names only: a site that never wrote the section had its tenant and
    resource names readable in message text."""
    raw = json.loads(elastic.EXAMPLE.read_text())
    listed = elastic.parse(raw, source="t")
    del raw["vocabulary"]
    cfg = elastic.parse(raw, source="t")
    read = [r.pattern for r in cfg.vocabulary_rules]
    assert read == [r.pattern for r in cfg.learnable_rules]
    assert set(read) == {"labels.tenant_name", "labels.tenant_full_name",
                         "labels.resource_name", "labels.site_name", "job.name"}
    # the default is exactly what the validator accepts, so a map listing
    # everything it may list gets the same set as one listing nothing
    assert set(read) == {r.pattern for r in listed.vocabulary_rules}
    # and nothing a vocabulary may not hold slipped in
    for r in cfg.vocabulary_rules:
        assert not r.is_glob and r.shape is None
        assert r.type not in elastic.NO_VOCABULARY_TYPES


def test_a_map_that_lists_fewer_fields_reports_the_ones_it_leaves_out():
    raw = json.loads(elastic.EXAMPLE.read_text())
    raw["vocabulary"]["fields"] = ["job.name"]
    cfg = elastic.parse(raw, source="t")
    assert cfg.vocabulary_omitted == ("labels.tenant_name", "labels.tenant_full_name",
                                      "labels.resource_name", "labels.site_name")
    s = elastic.EsScrubber(cfg, tier2="none")
    _learn(s, "c", *_for("job.name", "Harbour Nightly"), now=0.0)
    assert s.vocabulary_report()["omitted"] == list(cfg.vocabulary_omitted)
    # the default and a map that lists everything leave nothing out
    del raw["vocabulary"]
    assert elastic.parse(raw, source="t").vocabulary_omitted == ()


def test_log_words_and_stopwords_are_never_vocabulary():
    """A job called "Failed" or "default" would erase that word from every
    log level, outcome and namespace in the case."""
    s = _session()
    _learn(s, "c", *_for("job.name", "Failed", "Warning", "default", "", "Harbour Nightly"),
           now=0.0)
    assert s.vocabulary_report()["skipped"] == {"log_word": 2, "stopword": 1, "empty": 1}
    assert s._scrub_text("Failed: default namespace, Warning raised") == \
        "Failed: default namespace, Warning raised"


def test_a_vocabulary_is_per_cluster():
    s = _session()
    _learn(s, "emea", *_for("job.name", "Harbour Nightly"), now=100.0)
    assert s.vocabulary_applied("emea")
    assert not s.vocabulary_applied("amer")  # each cluster has its own names


def test_without_a_learnable_field_there_is_no_vocabulary_request():
    raw = json.loads(elastic.EXAMPLE.read_text())
    names = {"job.name", "labels.tenant_name", "labels.tenant_full_name",
             "labels.resource_name", "labels.site_name"}
    raw["fields"] = {k: v for k, v in raw["fields"].items() if k not in names}
    del raw["vocabulary"]  # the default: everything learnable, and there is none
    cfg = elastic.parse(raw, source="t")
    assert cfg.vocabulary_rules == ()
    # nothing to read, so a case needs nothing applied and is never refused
    assert elastic.EsScrubber(cfg, tier2="none").vocabulary_applied("c")
    raw["vocabulary"] = {"fields": []}  # or a site that turns it off
    off = elastic.parse(raw, source="t")
    assert off.vocabulary_rules == ()
    assert elastic.EsScrubber(off, tier2="none").vocabulary_applied("c")


def test_the_vocabulary_leaves_ordinary_messages_and_levels_readable():
    """Every clean message template, and the keep fields, come out the same
    with the fixture's vocabulary learnt as without it."""
    fx = eseval.generate()
    engine = eseval.StubEngine(fx, CFG.indices)
    with_vocab, without = _session(), _session()
    eseval.learn_vocabulary(with_vocab, engine)
    for d in fx.docs:
        if d.clean:
            m = d.source["message"]
            assert with_vocab._scrub_text(m) == without._scrub_text(m) == m
    for level in ("info", "warn", "error", "Error", "WARN", "Success", "Failed"):
        assert with_vocab._scrub_text(level) == level


# -- customer names with no marker: the vocabulary over the site's name fields --


def test_the_fixture_names_customers_on_documents_whose_fields_hold_someone_else():
    fx = eseval.generate()
    for field_path, name, message, _ in eseval.UNMARKED_NAMES:
        holders = [d for d in fx.docs if d.source.get("message") == message]
        assert len(holders) == 1
        flat = eseval.flatten(holders[0].source)
        assert name not in flat.values()  # its own fields carry another tenant, never the name
        assert any(eseval.flatten(d.source).get(field_path) == name for d in fx.docs)


@pytest.mark.parametrize("tier2", ["none", "classifier"])
@pytest.mark.parametrize("field_path,name,message,_phrase", eseval.UNMARKED_NAMES)
def test_an_unmarked_customer_name_is_one_label_the_same_as_its_field_label(
        field_path, name, message, _phrase, tier2):
    fx = eseval.generate()
    s = _session(tier2)
    eseval.learn_vocabulary(s, eseval.StubEngine(fx, CFG.indices))
    label = s.label_for(CFG.rule(field_path), name)
    assert s._scrub_text(message) == message.replace(name, label)


@pytest.mark.parametrize("field_path,code", [
    ("labels.principal_name", "UPN_EMAIL: one value per user account"),
    ("labels.tenant_id", "TENANT_ID: one value per object"),
    ("job.id", "GUID: one value per object"),
    ("host.ip", "IPV4: one value per machine"),
    ("cloud.instance.name", "INSTANCE_NAME: one value per machine"),
    ("tenant.users_in_tenant", "TENANT_SIZE: a number"),
    ("cloud.account.id", "CLOUD_ACCOUNT: a number"),
    ("agent.name", "has a shape"),
    ("log.level", "must be a listed identifier"),
    ("data_stream.*", "must be a listed identifier"),
    ("labels.nowhere", "must be a listed identifier"),
])
def test_a_vocabulary_on_a_field_with_too_many_values_is_a_startup_error(field_path, code):
    raw = json.loads(elastic.EXAMPLE.read_text())
    raw["vocabulary"]["fields"].append(field_path)
    with pytest.raises(elastic.ConfigError, match=re.escape(code)):
        elastic.parse(raw, source="t")


@pytest.mark.parametrize("value,why", [
    ("Archive", "ordinary_word"), ("Default", "stopword"), ("BACKUP", "ordinary_word"),
    ("Production", "ordinary_word"), ("Exports", "ordinary_word"),   # a structural path word
    ("HR", "short"), ("Ops", "short"), ("2026", "no_letters"), ("Error", "log_word"),
    # an HTTP method: a job called Delete would hide the verb in every message
    ("DELETE", "http_method"), ("Post", "http_method"), ("options", "http_method"),
    ("GET", "short"), ("Post Office", None), ("Postmaster", None),
    ("default", "stopword"),
    ("Brackenvault", None), ("LegalHold2031", None), ("Kittiwake", None),
    ("Legal Hold", None), ("Daily Backup", None),   # more than one word: the phrase is specific
])
def test_which_names_are_vocabulary(value, why):
    assert elastic.EsScrubber.vocabulary_skip(value) == why


def test_an_ordinary_word_name_leaves_the_word_readable_and_keeps_its_field_label():
    """Declared: a resource called "Archive" is unprotected in free text
    before a page shows it in its own field; the word stays readable."""
    s = _session()
    _learn(s, "c", *_for("labels.resource_name", "Archive", "Default", "HR", "Brackenvault"),
           now=0.0)
    assert s.vocabulary_report()["skipped"] == {"ordinary_word": 1, "stopword": 1, "short": 1}
    line = "Archive completed for the Default policy; HR export ok; Brackenvault at 91%"
    out = s._scrub_text(line)
    assert out.startswith("Archive completed for the Default policy; HR export ok; <Resource_Name-")
    assert "Brackenvault" not in out


def test_a_multi_word_name_of_ordinary_words_hides_that_phrase_and_nothing_else():
    """The cost of protecting "Legal Hold" as a resource: the phrase, in any
    case, is labelled in every message; its words alone are not."""
    s = _session()
    _learn(s, "c", *_for("labels.resource_name", "Legal Hold"), now=0.0)
    out = s._scrub_text("legal hold applied; hold released; legal review pending")
    assert out.endswith("applied; hold released; legal review pending") and out.startswith("<Resource_Name-")


def test_an_organisations_core_is_held_to_the_same_rules():
    """"Archive AG" is a tenant; its core "Archive" is an ordinary word, so
    it is not registered on its own and "archive" stays readable."""
    s = _session()
    _learn(s, "c", *_for("labels.tenant_full_name", "Archive AG", "Thornbury Estates Ltd"),
           now=0.0)
    out = s._scrub_text("Archive AG quota; archive done; Thornbury Estates synced")
    assert "Archive AG" not in out and "archive done" in out and "Thornbury" not in out


def test_one_request_carries_exactly_one_vocabulary_field():
    """The opposite of the first design: the measured cost is per
    aggregation, so a request that carried every field paid for all of them
    before it could be stopped, logged or resumed."""
    build = elastic.VocabularyBuild(CFG, 0.0, 86400.0)
    aggs = build.request()["params"]["body"]["aggs"]
    assert len(aggs) == 1
    assert len(build.rules) == 5 and build.progress()["fields_total"] == 5


# --- the realistic estate fixture -------------------------------------------
#
# Intent tests, not discovery: the estate exists to measure shapes a real
# cluster has and the tidy fixture does not, and these pin the properties
# the measurement depends on.


def test_the_estate_leaves_every_existing_document_untouched():
    """Appended after the generator's RNG stream and after the back
    catalogue, so turning it on cannot move an existing document, a planted
    value or a gate."""
    plain = eseval.generate(docs=120)
    with_estate = eseval.generate(docs=120, estate=True)
    n = len(plain.docs)
    assert [d.source for d in with_estate.docs[:n]] == [d.source for d in plain.docs]
    assert with_estate.truth == plain.truth
    assert len(with_estate.docs) > n


def test_no_estate_name_is_ground_truth():
    """Like the back catalogue: the estate adds volume and shapes, not
    planted values, so the existing leak checks see exactly what they saw."""
    fx = eseval.generate(docs=60, estate=True)
    truth = {v.lower() for v in fx.truth}
    names = {n.lower() for ns in eseval.estate_names().values() for n in ns}
    assert not (truth & names)


@pytest.mark.parametrize("shapes,total", [
    (eseval.ESTATE_TENANT_SHAPES, eseval.ESTATE_TENANTS),
    (eseval.ESTATE_JOB_SHAPES, eseval.ESTATE_JOBS),
    (eseval.ESTATE_RESOURCE_SHAPES, eseval.ESTATE_RESOURCES),
])
def test_every_shape_class_gets_its_measured_share(shapes, total):
    """The shares are the measurement; if they do not sum to a hundred and
    land where they say, the per-class report is fiction."""
    assert sum(share for _, share, _ in shapes) == 100
    names = eseval.estate_names()
    for key, share, _what in shapes:
        assert len(names[key]) == total * share // 100, key


def test_the_estate_shape_classes_are_disjoint_and_named():
    """A name belongs to one class, so "how many of this shape" is a count."""
    names = eseval.estate_names()
    seen: dict[str, str] = {}
    for key, values in names.items():
        for v in values:
            assert seen.setdefault(v, key) == key or v in eseval._EST_ORDINARY
    assert set(names) == {k for _, k in eseval.estate_classes()}


def test_only_one_word_names_are_dropped_by_the_skip_rules():
    """The declared miss is one-word names. If a multi-word shape started
    being dropped, the estate report would be hiding a real regression
    behind "declared"."""
    for key, values in eseval.estate_names().items():
        for v in values:
            if elastic.EsScrubber.vocabulary_skip(v):
                assert len(v.split()) == 1, (key, v)


def test_an_estate_mention_has_no_marker_and_its_own_field_elsewhere():
    """A mention must be unrescuable by the page itself: nothing marks the
    name, and the document carrying the name in its own field is days
    outside the window the mention page asks for."""
    mentions = eseval.estate_mentions()
    assert len(mentions) >= 100
    for key, name, message, phrase in mentions:
        assert name in message and phrase in message
        assert not re.search(rf"\b(job|tenant|site|resource)\s+{re.escape(name)}", message, re.I)
    fx = eseval.generate(docs=60, estate=True)
    window = [d for d in fx.docs if d.index == "logs-worker-*"
              and "2026-08-14" in d.source["@timestamp"]]
    assert window, "the mentions sit in their own window"
    for d in window:
        assert "job" not in d.source and "resource_name" not in d.source.get("labels", {})


def test_the_estate_keeps_the_measured_spelling_skew():
    """Seventeen level spellings with the commonest about forty to one, and
    one of each among the most recent documents so a page of hits can be
    checked as well as a bucket."""
    plan = eseval._estate_level_plan()
    assert set(plan) == set(eseval.ESTATE_LEVEL_SPELLINGS)
    assert len(eseval.ESTATE_LEVEL_SPELLINGS) == 17
    assert set(plan[:len(eseval.ESTATE_LEVEL_SPELLINGS)]) == set(eseval.ESTATE_LEVEL_SPELLINGS)
    counts = {sp: plan.count(sp) for sp in eseval.ESTATE_LEVEL_SPELLINGS}
    top = counts[eseval.ESTATE_LEVEL_SPELLINGS[0]]
    assert 30 <= top / max(c for sp, c in counts.items()
                           if sp != eseval.ESTATE_LEVEL_SPELLINGS[0]) <= 50


# --- a name that is an ordinary word -----------------------------------------
#
# The vocabulary already declares these readable (vocabulary_skip). Harvesting
# a page used to override that: one document whose job field said "Backup"
# took the word out of every message in the case, and which page came first
# decided what a later page said.


def _job_doc(job: str, message: str) -> dict:
    return {"@timestamp": "2026-08-20T10:00:00.000Z",
            "data_stream": {"dataset": "app.engine", "type": "logs", "namespace": "default"},
            "log": {"level": "info"},
            "message": message,
            "job": {"name": job, "status": "Success"}}


def test_an_ordinary_word_name_is_labelled_in_its_field_and_readable_in_text():
    s = _session()
    page = s.scrub_response(_envelope([
        _hit(_job_doc("Backup", "Backup closed its run book entry")),
        _hit(_job_doc("Harbour Ridge Nightly", "Harbour Ridge Nightly closed its run book entry"),
             _id="b"),
    ]), PLAN).output
    first, second = page["hits"]["hits"]
    # both are labelled in their own field
    assert first["_source"]["job"]["name"].startswith("<")
    assert second["_source"]["job"]["name"].startswith("<")
    # and both are hidden in the text of the document that owns them
    assert "Backup" not in first["_source"]["message"]
    assert "Harbour" not in second["_source"]["message"]
    # but only the ordinary word stays readable on another document
    later = s.scrub_response(_envelope([
        _hit({"@timestamp": "2026-08-20T11:00:00.000Z",
              "data_stream": {"dataset": "worker.items", "type": "logs", "namespace": "default"},
              "message": "Backup window opened, 14 items queued; Harbour Ridge Nightly is next"},
             index="logs-worker-2026.08.20")]), elastic.Plan("logs-worker-*")).output
    text = later["hits"]["hits"][0]["_source"]["message"]
    assert "Backup window opened" in text
    assert "Harbour Ridge Nightly" not in text


def test_a_page_reads_the_same_whatever_pages_came_before_it():
    """The property that was broken: what a page says depended on which
    pages the case had already seen."""
    message = "Backup window opened, 14 items queued behind the overnight window"
    worker = _envelope([_hit({"@timestamp": "2026-08-20T11:00:00.000Z",
                             "data_stream": {"dataset": "worker.items", "type": "logs",
                                             "namespace": "default"},
                             "message": message}, index="logs-worker-2026.08.20")])
    plan = elastic.Plan("logs-worker-*")
    alone = _session().scrub_response(copy.deepcopy(worker), plan).output
    after = _session()
    after.scrub_response(_envelope([_hit(_job_doc("Backup", "Backup closed its run book entry"))]),
                         PLAN)
    second = after.scrub_response(copy.deepcopy(worker), plan).output
    assert alone == second


def test_the_leak_check_does_not_call_a_readable_word_a_leak():
    """The leak check asks "did a value we promised to hide survive". We
    promise the opposite for these words, so they must not be in the sweep
    index that the check reads - the same index, so the two cannot drift."""
    s = _session()
    label = s.label_for(CFG.rule("job.name"), "Backup")
    assert label in s.readable_words and s.mapping[label] == "Backup"
    assert s.leak_check({"message": "Backup window opened"}) == []
    s.label_for(CFG.rule("job.name"), "Harbour Ridge Nightly")
    assert s.leak_check({"message": "Harbour Ridge Nightly finished"}) != []


def test_a_seeded_ordinary_word_is_still_hidden_everywhere():
    """A human typing --term Backup is saying "hide this word", which is a
    different statement from a job happening to be called Backup."""
    s = _session()
    s.seed("Backup")
    assert not s.readable_words
    assert "Backup" not in s._scrub_text("Backup window opened, 14 items queued")


def test_the_readable_words_survive_a_save_and_a_reload(tmp_path):
    s = _session()
    s.label_for(CFG.rule("job.name"), "Backup")
    s.save_session(tmp_path / "case")
    back = elastic.EsScrubber.load_session(tmp_path / "case", CFG, tier2="none")
    assert set(back.readable_words) == set(s.readable_words)
    assert "Backup" in back._scrub_text("Backup window opened")   # still readable
    assert back.resolve_label(next(iter(back.readable_words))) == ("Backup", "JOB_NAME")


def test_a_case_saved_before_this_rule_stops_hiding_the_word(tmp_path):
    """The declared default: an old case demotes such a word, so a restored
    case scrubs a page exactly as a fresh one does."""
    s = _session()
    s.label_for(CFG.rule("job.name"), "Backup")
    d = s.save_session(tmp_path / "old")
    raw = json.loads((d / "session.json").read_text())
    del raw["readable_words"]                       # as the file used to be
    (d / "session.json").write_text(json.dumps(raw))
    back = elastic.EsScrubber.load_session(d, CFG, tier2="none")
    assert set(back.readable_words) == set(s.readable_words)
    assert "Backup" in back._scrub_text("Backup window opened")


@pytest.mark.parametrize("value,ok", [(0, True), (150, True), (2000, True), (2001, False),
                                      (-1, False), (True, False), ("150", False)])
def test_phrase_budget_is_a_bounded_site_map_setting(value, ok):
    raw = json.loads(elastic.EXAMPLE.read_text())
    raw["phrase_budget"] = value
    if ok:
        assert elastic.parse(raw, source="t").phrase_budget == value
    else:
        with pytest.raises(elastic.ConfigError):
            elastic.parse(raw, source="t")
    assert elastic.load(elastic.EXAMPLE).phrase_budget == elastic.DEFAULT_PHRASE_BUDGET


def test_a_restarted_bridge_is_not_charged_for_the_time_it_was_down():
    """Within the gap bound: the cover is forty minutes old when the bridge
    comes back; the top-up is due, then running, and overdue only once it
    has had a budget's worth of this bridge's time - or failed. Past the
    bound (a day) the state is catching_up and nothing is served."""
    index = elastic.VocabularyIndex(None)
    now = eseval.NOW.timestamp()
    ends = now - 2400.0
    index.put("emea", _cover(CFG, ends - CFG.vocabulary_days * 86400.0, ends))
    # no bridge start known (a bare index): age alone decides, as before
    assert index.report("emea", CFG, now=now)["state"] == "stale"
    index.started_at = now - 60.0          # the bridge came up a minute ago
    r = index.report("emea", CFG, now=now)
    assert r["state"] == "top_up_due" and r["serving"] and not r["topping_up"]
    assert r["age_s"] == 2400.0            # the age stays honest
    index.in_progress.add("emea")
    r = index.report("emea", CFG, now=now + 300)
    assert r["state"] == "top_up_due" and r["topping_up"]
    index.in_progress.discard("emea")
    # running all along and still no top-up: overdue, still serving
    index.started_at = ends
    r = index.report("emea", CFG, now=now)
    assert r["state"] == "stale" and r["serving"]
    # a failed top-up is stale at once, with the reason, and serves
    index.started_at = now - 60.0
    index.failed["emea"] = "upstream"
    r = index.report("emea", CFG, now=now)
    assert r["state"] == "stale" and r["refused"] == "upstream" and r["serving"]
    # a day behind: past the bound, catching up, not serving, the gap named
    r = index.report("emea", CFG, now=now + 86400.0)
    assert r["state"] == "catching_up" and not r["serving"] and r["gap"]


def _one_field() -> elastic.ElasticConfig:
    raw = json.loads(elastic.EXAMPLE.read_text())
    raw["vocabulary"] = {"fields": ["job.name"]}
    return elastic.parse(raw, source="t")


def test_a_saved_cover_never_claims_a_range_with_a_hole():
    cfg = _one_field()
    index = elastic.VocabularyIndex(None)
    now = eseval.NOW.timestamp()
    d = 86400.0
    assert index.put("c", elastic.ClusterVocabulary(now - 10 * d, now - 7 * d, 0.0,
                                                    {"job.name": ["a"]})) == "new"
    # the next slice forward from the cover's end: one day, contiguous
    assert elastic.next_vocabulary_slice(cfg, index.get("c"), now) == (now - 7 * d, now - 6 * d)
    assert index.put("c", elastic.ClusterVocabulary(now - 7 * d, now - 6 * d, 0.0,
                                                    {"job.name": ["b"]})) == "merged"
    assert (index.get("c").covered_from, index.get("c").covered_until) == (now - 10 * d, now - 6 * d)
    # a slice that does not touch the cover replaces it rather than bridging
    assert index.put("c", elastic.ClusterVocabulary(now - d, now, 0.0,
                                                    {"job.name": ["c"]})) == "replaced"
    assert index.get("c").covered_from == now - d and index.get("c").fields == {"job.name": ["c"]}
    # a ten-minute top-up is one short slice, as before
    assert elastic.next_vocabulary_slice(cfg, index.get("c"), now + 900) == (now, now + 900)
    # the rule is per field: a slice for another field that does not touch
    # its own cover replaces that field only
    assert index.put("c", elastic.ClusterVocabulary(now - 3 * d, now - 2 * d, 0.0,
                                                    {"labels.tenant_name": ["t"]})) == "merged"
    assert index.put("c", elastic.ClusterVocabulary(now - d, now, 0.0,
                                                    {"labels.tenant_name": ["u"]})) == "replaced"
    held = index.get("c")
    assert held.cover("job.name") == (now - d, now) and held.fields["job.name"] == ["c"]
    assert held.cover("labels.tenant_name") == (now - d, now) and held.fields["labels.tenant_name"] == ["u"]


def test_an_expired_cover_is_dropped_and_the_build_starts_fresh():
    CFG = _one_field()          # one field, so its cover is the cluster's
    index = elastic.VocabularyIndex(None)
    now = eseval.NOW.timestamp()
    d = 86400.0
    old = elastic.ClusterVocabulary(now - 40 * d, now - 35 * d, 0.0, {"job.name": ["x"]})
    index.put("c", old)
    # before the broker drops it: refused as behind, and told what comes next
    cu = index.catch_up("c", CFG, now)
    assert cu["expired"] and cu["slices_left"] == elastic.VOCABULARY_SERVE_DAYS
    assert elastic.next_vocabulary_slice(CFG, old, now) == (now - d, now)
    assert index.drop_expired("c", CFG, now) == {"job.name": 1} and index.get("c") is None
    assert index.drop_expired("c", CFG, now) is None
    # a cover that only partly fell out of the window is kept and read forward
    part = elastic.ClusterVocabulary(now - 40 * d, now - 5 * d, 0.0, {"job.name": ["y"]})
    index.put("c", part)
    assert index.drop_expired("c", CFG, now) is None
    assert elastic.next_vocabulary_slice(CFG, part, now) == (now - 5 * d, now - 4 * d)
    cu = index.catch_up("c", CFG, now)
    assert not cu["expired"] and cu["slices_left"] == 5 and cu["slices_total"] == 5
    index.catch_up_from["c"] = now - 7 * d
    assert index.catch_up("c", CFG, now)["slices_total"] == 7
    assert "y" not in json.dumps(index.catch_up("c", CFG, now))


# -- covers are kept per field --------------------------------------------------

def test_a_field_that_leaves_the_set_keeps_its_names_frozen_and_is_reported(tmp_path):
    """Removed from vocabulary.fields (or over the cap after being read):
    the names already read stay known - hiding more is the safe direction -
    the cover stops growing, nothing waits for the field, and every surface
    says so with the field's own range. It expires with its cover like any
    other field."""
    now = eseval.NOW.timestamp()
    d = 86400.0
    both = elastic.parse({**json.loads(elastic.EXAMPLE.read_text()),
                          "vocabulary": {"fields": ["job.name", "labels.tenant_name"]}}, source="t")
    only = _one_field()
    index = elastic.VocabularyIndex(tmp_path / "es")
    index.started_at = now - 60.0
    index.put("emea", elastic.ClusterVocabulary(
        now - 30 * d, now, 0.0, {"job.name": ["Harbour Nightly"],
                                 "labels.tenant_name": ["Thornbury Estates"]}))
    # the site takes the tenant field out: nothing to read for it, and
    # nothing waited for
    assert index.read_set("emea", only, now) == ("job.name",)
    assert index.next_slice("emea", only, now) is None
    r = index.report("emea", only, now=now)
    assert r["state"] == "ready" and r["serving"]
    assert list(r["fields"]) == ["job.name"]
    assert r["frozen"] == {"labels.tenant_name": [elastic._iso(now - 30 * d), elastic._iso(now)]}
    assert "labels.tenant_name" in r["omitted"]
    from hider import esbridge
    line = esbridge.vocabulary_line(r)
    assert "NOT READ NOW (names read before still hidden): labels.tenant_name" in line
    assert "Thornbury" not in line and "Thornbury" not in json.dumps(r)
    # the names are still applied under the field's own rule
    s = elastic.EsScrubber(only, tier2="none")
    s.apply_vocabulary("emea", index.get("emea"))
    assert "thornbury estates" in s.known and "labels.tenant_name" in s.vocabulary_report()["frozen"]
    assert "labels.tenant_name" not in s.vocabulary_report()["fields"]
    # a week on, with job.name topped up, the frozen field is a week
    # behind the bound: still not waited for
    index.put("emea", elastic.ClusterVocabulary(now, now + 7 * d, 0.0, {"job.name": []}))
    assert index.report("emea", only, now=now + 7 * d + 1)["state"] == "ready"
    # listed again: its cover is a week behind, so it is caught up forward
    # before any case runs, like a cluster that was down a week
    assert index.next_slice("emea", both, now + 7 * d + 1).fields == ("labels.tenant_name",)
    assert index.report("emea", both, now=now + 7 * d + 1)["state"] == "catching_up"
    # past vocabulary.days, the frozen field expires like any other
    assert index.drop_expired("emea", only, now + 31 * d) == {"labels.tenant_name": 1}
    assert index.get("emea").fields == {"job.name": ["Harbour Nightly"]}


def test_a_default_set_field_over_the_cap_after_being_read_is_frozen_not_claimed(tmp_path):
    """The second route: a default-set field read for a day, then counted
    over the cap. It leaves the read set with the day it has; cases are
    served on the other fields; and when the decision expires it is read
    forward from its own cover, never claimed for the days in between."""
    now = eseval.NOW.timestamp()
    d = 86400.0
    raw = json.loads(elastic.EXAMPLE.read_text())
    del raw["vocabulary"]
    cfg = elastic.parse(raw, source="t")
    index = elastic.VocabularyIndex(tmp_path / "es")
    index.started_at = now - 60.0
    index.put("emea", _cover(cfg, now - 30 * d, now))
    index.note_over_cap("emea", "labels.site_name", 70_000, now)
    assert "labels.site_name" not in index.read_set("emea", cfg, now)
    r = index.report("emea", cfg, now=now)
    assert r["serving"] and r["over_cap"] == {"labels.site_name": 70_000}
    assert "labels.site_name" in r["frozen"] and "labels.site_name" not in r["fields"]
    # a day later the decision has expired and the field is read again,
    # forward from where its own cover ends - but on a slice of its own:
    # it is returning, and a returning field never rides in the top-up of
    # the fields cases wait for (its failure would fail theirs)
    later = now + elastic.VOCABULARY_OVER_CAP_S + 1
    assert "labels.site_name" in index.read_set("emea", cfg, later)
    assert index.returning("emea", cfg, later) == ("labels.site_name",)
    plan = index.next_slice("emea", cfg, later)
    assert plan.kind == "forward" and "labels.site_name" not in plan.fields
    assert plan.start == now and plan.until == now + d
    index.put("emea", elastic.ClusterVocabulary(now, now + d, 0.0, {f: [] for f in plan.fields}))
    plan = index.next_slice("emea", cfg, later)
    assert plan.fields == ("labels.site_name",) and plan.kind == "forward"
    assert plan.start == now and plan.until == now + d
    index.put("emea", elastic.ClusterVocabulary(now, now + d, 0.0, {f: [] for f in plan.fields}))
    assert len({c[1] for c in index.get("emea").covers.values()}) == 1
    assert index.report("emea", cfg, now=later)["covers_days"]["labels.site_name"] == 31.0


def test_a_vocabulary_file_with_one_range_is_not_trusted(tmp_path):
    """Saved before covers were kept per field: one range, no way to tell
    which field was read for all of it. Dropped, with field names and
    counts left for the broker's log; a first build follows."""
    d = tmp_path / "es"
    d.mkdir(mode=0o700)
    (d / elastic.VocabularyIndex.FILENAME).write_text(json.dumps({
        "schema": elastic.VocabularyIndex.SCHEMA_V1,
        "clusters": {"emea": {"covered_from": 0.0, "covered_until": 30 * 86400.0,
                              "fields": {"job.name": ["Harbour Nightly"],
                                         "labels.tenant_name": ["Thornbury Estates", "Quillon AG"]}}},
        "over_cap": {"emea": {"labels.site_name": {"count": 70_000, "at": 1.0}}}}))
    index = elastic.VocabularyIndex(d)
    assert index.clusters == {}
    assert index.untrusted["emea"] == {"schema": elastic.VocabularyIndex.SCHEMA_V1,
                                       "fields": {"job.name": 1, "labels.tenant_name": 2},
                                       "covered_days": 30.0}
    assert "Thornbury" not in json.dumps(index.untrusted)
    assert index.over_cap["emea"]["labels.site_name"]["count"] == 70_000   # dated, kept
    assert index.report("emea", CFG, now=1.0)["state"] == "building"
    assert elastic.next_vocabulary_slice(CFG, None, 1.0) is not None       # a first build
    # the next save rewrites the file in the new schema
    index.save()
    assert json.loads((d / elastic.VocabularyIndex.FILENAME).read_text())["schema"] \
        == elastic.VocabularyIndex.SCHEMA


# -- an over-cap decision that lapses --------------------------------------------

def _lapse_setup():
    """A default-set map with one id-like field always over the cap, a
    30-day cover of the other two, and the over-cap decision about to lapse."""
    cfg = eseval.over_cap_map(listed=False)
    now = eseval.NOW.timestamp()
    d = 86400.0
    index = elastic.VocabularyIndex(None)
    index.started_at = now - 60.0
    index.put("stub", elastic.ClusterVocabulary(
        now - 30 * d, now, 0.0, {"job.name": ["Harbour Nightly"], "labels.tenant_name": ["Wrenfield"]}))
    index.note_over_cap("stub", eseval.OVER_CAP_FIELD, eseval.OVER_CAP_REFS, now - 120.0)
    lapsed = now - 120.0 + elastic.VOCABULARY_OVER_CAP_S + 1.0
    # the other fields stay fresh across the lapse: only the decision moves
    index.put("stub", elastic.ClusterVocabulary(now, lapsed, 0.0,
                                                {"job.name": [], "labels.tenant_name": []}))
    return cfg, index, now, lapsed


def test_a_lapsed_over_cap_decision_does_not_stop_cases():
    cfg, index, now, lapsed = _lapse_setup()
    assert index.report("stub", cfg, now=now)["serving"]          # while it stands
    assert index.serves("stub", cfg, lapsed)                      # after it lapses
    assert index.report("stub", cfg, now=lapsed)["serving"]


def test_a_never_read_field_back_under_the_cap_is_read_without_stopping_cases():
    """The recount says it fits: it is read newest day first, cases keep
    running while it is short (its values were readable while over the cap
    and stay so, no worse), and once it serves on its own it is waited for."""
    cfg, index, now, t = _lapse_setup()
    f = eseval.OVER_CAP_FIELD
    d = 86400.0
    assert index.returning("stub", cfg, t) == (f,)
    plan = index.next_slice("stub", cfg, t)
    assert plan.fields == (f,) and plan.kind == "first"
    r = index.report("stub", cfg, now=t)
    assert r["serving"] and r["returning"] == [f] and r["backfill"][f]["waited"] is False
    from hider import esbridge
    line = esbridge.vocabulary_line(r)
    assert f"BACKFILLING {f}" in line and "back from over the cap, cases do not wait" in line
    index.put("stub", elastic.ClusterVocabulary(t - d, t, 0.0, {f: ["ref-1"]}))
    assert index.serves("stub", cfg, t) and index.returning("stub", cfg, t) == (f,)
    index.put("stub", elastic.ClusterVocabulary(t - 2 * d, t - d, 0.0, {f: ["ref-2"]}))
    assert index.settle_over_cap("stub", cfg, t) == [f]
    assert f in index.wait_set("stub", cfg, t) and index.returning("stub", cfg, t) == ()
    assert "ref-1" not in line


def test_a_field_flipping_over_and_under_the_cap_never_stops_cases():
    """Over: left out, its cover frozen. Lapsed: counted, back under, read.
    Over again mid-backfill: left out again. At no point does a case wait."""
    cfg, index, now, t = _lapse_setup()
    f = eseval.OVER_CAP_FIELD
    d = 86400.0
    for day in range(4):
        at = t + day * d
        others = {"job.name": [], "labels.tenant_name": []}
        index.put("stub", elastic.ClusterVocabulary(at - d, at, 0.0, others))
        assert index.serves("stub", cfg, at), day          # lapsed, returning
        if day % 2 == 0:                                    # under: one day read
            index.put("stub", elastic.ClusterVocabulary(at - d, at, 0.0, {**others, f: []}))
            assert index.serves("stub", cfg, at), day
        index.note_over_cap("stub", f, 5_100, at)           # over again
        assert index.serves("stub", cfg, at), day
        assert f in index.report("stub", cfg, now=at)["frozen"] or day % 2 == 1


def test_a_frozen_field_returning_next_to_a_field_never_read():
    """Two fields back from the cap at once: one with a week-old frozen
    cover (read forward from it), one never read (newest day first). Both
    are read, neither is waited for, cases run, and the plan reads the
    never-read one first because its slice ends latest. The frozen one is
    not 'catching up' for the cluster: cases are not refused for its gap."""
    cfg = eseval.over_cap_map(listed=False)
    now = eseval.NOW.timestamp()
    d = 86400.0
    index = elastic.VocabularyIndex(None)
    index.started_at = now - 60.0
    index.put("stub", elastic.ClusterVocabulary(now - 37 * d, now - 7 * d, 0.0,
                                                {"labels.tenant_name": ["Wrenfield"]}))
    index.put("stub", elastic.ClusterVocabulary(now - 30 * d, now, 0.0, {"job.name": []}))
    f = eseval.OVER_CAP_FIELD
    index.note_over_cap("stub", "labels.tenant_name", 5_200, now - 2 * d)
    index.note_over_cap("stub", f, 5_500, now - 2 * d)
    assert set(index.returning("stub", cfg, now)) == {"labels.tenant_name", f}
    r = index.report("stub", cfg, now=now)
    assert r["serving"] and r["state"] != "catching_up" and r["catch_up"] is None
    assert {k: b["waited"] for k, b in r["backfill"].items()} == {"labels.tenant_name": False, f: False}
    first = index.next_slice("stub", cfg, now)
    assert first.fields == (f,) and first.kind == "first"
    index.put("stub", elastic.ClusterVocabulary(first.start, first.until, 0.0, {f: []}))
    nxt = index.next_slice("stub", cfg, now)
    # the frozen field, forward from where it froze, alone (job.name is fresh)
    assert nxt.fields in {("labels.tenant_name",), (f,)}
    if nxt.fields == ("labels.tenant_name",):
        assert nxt.kind == "forward" and nxt.start == now - 7 * d
    assert "Wrenfield" not in json.dumps(r)


def test_a_returning_field_ranks_after_the_top_ups_cases_wait_for():
    cfg, index, now, t = _lapse_setup()
    later = t + elastic.VOCABULARY_REFRESH_S + 1
    plan = index.next_slice("stub", cfg, later)
    assert plan.kind == "forward" and "job.name" in plan.fields


def test_a_dashless_id_beside_an_underscore_in_a_file_name_is_labelled_in_text():
    """Each id is on one document only, so the page sweep cannot stand in for
    the shape: a word boundary did not see an id next to an underscore."""
    ids = ["5feceb66ffc86f38d952786c6d696c79", "6b86b273ff34fce19d6b804eff5a3f57",
           "d4735e3a265e16eee03f59718b9b5d03"]
    lines = [f"rolled /var/log/backup/engine_{ids[0]}.log",
             f"rolled /var/log/backup/{ids[1]}_0001.log",
             f"rolled /var/log/backup/job_{ids[2]}_0001.log",
             # a commit hash is 40 hex digits and stays what it was
             "deployed rev_9fceb02d0ae598e95dc970b74767f19372d61af8_x"]
    page = _session().scrub_response(_envelope([
        _hit(_job_doc("Harbour Ridge Nightly", line), _id=f"h{i}")
        for i, line in enumerate(lines)]), PLAN).output
    text = [h["_source"]["message"] for h in page["hits"]["hits"]]
    for i, value in enumerate(ids):
        assert value not in text[i] and "<Guid-" in text[i]
    assert "9fceb02d0ae598e95dc970b74767f19372d61af8" in text[3]


# -- vocabulary.readable: the site's own system words ----------------------

def _readable_cfg(*words):
    raw = json.loads(elastic.EXAMPLE.read_text())
    raw["vocabulary"]["readable"] = list(words)
    return elastic.parse(raw, source="t")


def test_a_name_the_site_map_lists_as_readable_keeps_its_field_label_and_stays_a_word():
    """A job named after a dataset hid the dataset word in every message and
    stood readable inside every longer keep value. Listed, it is labelled
    in its own field only; a longer name that holds it is still hidden."""
    s = elastic.EsScrubber(_readable_cfg("Harborsync", "tide  gauge"), tier2="none")
    _learn(s, "c", *_for("job.name", "Harborsync", "Harborsync Nightly", "Tide Gauge",
                         "Brackenvault"), now=0.0)
    assert s.vocabulary_report()["skipped"] == {"site_word": 2}
    assert s.vocabulary_site_words == {"job.name": 2}
    out = s._scrub_text("harborsync wrote 4 rows; Tide Gauge idle; Harborsync Nightly and "
                        "Brackenvault failed")
    assert out.startswith("harborsync wrote 4 rows; Tide Gauge idle; <Job_Name-")
    assert "Harborsync Nightly" not in out and "Brackenvault" not in out
    # in its own field the name is a label, as an ordinary word's is
    scrubbed = s.scrub_response(_envelope([_hit({"job": {"name": "Harborsync"},
                                                 "message": "started"})]),
                                elastic.Plan("logs-app-*", size=1))
    assert scrubbed.output["hits"]["hits"][0]["_source"]["job"]["name"].startswith("<Job_Name-")
    # without the list nothing changed: the word is vocabulary
    plain = _session()
    _learn(plain, "c", *_for("job.name", "Harborsync"), now=0.0)
    assert "harborsync" not in plain._scrub_text("harborsync wrote 4 rows")


def test_a_seeded_name_is_hidden_whatever_the_readable_list_says():
    s = elastic.EsScrubber(_readable_cfg("Harborsync"), tier2="none")
    _learn(s, "c", *_for("job.name", "Harborsync"), now=0.0)
    assert "Harborsync" in s._scrub_text("Harborsync wrote 4 rows")
    s.seed("Harborsync")
    assert "Harborsync" not in s._scrub_text("Harborsync wrote 4 rows")
    fresh = elastic.EsScrubber(_readable_cfg("Harborsync"), tier2="none", terms=["Harborsync"])
    _learn(fresh, "c", *_for("job.name", "Harborsync"), now=0.0)
    assert "Harborsync" not in fresh._scrub_text("Harborsync wrote 4 rows")


def test_a_word_taken_off_the_readable_list_is_hidden_again_in_a_saved_case(tmp_path):
    listed = _readable_cfg("Harborsync")
    s = elastic.EsScrubber(listed, tier2="none")
    _learn(s, "c", *_for("job.name", "Harborsync"), now=0.0)
    s.scrub_response(_envelope([_hit({"job": {"name": "Harborsync"}, "message": "started"})]),
                     elastic.Plan("logs-app-*", size=1))
    assert "Harborsync" in s._scrub_text("Harborsync wrote 4 rows")
    s.save_session(tmp_path)
    same = elastic.EsScrubber.load_session(tmp_path, listed, tier2="none")
    assert "Harborsync" in same._scrub_text("Harborsync wrote 4 rows")
    off = elastic.EsScrubber.load_session(tmp_path, CFG, tier2="none")
    assert "Harborsync" not in off._scrub_text("Harborsync wrote 4 rows")


@pytest.mark.parametrize("words", [
    "Harborsync", [7], ["2026"], ["<Job-01>"], ["Harbor*"], ["x" * 81],
    ["Harborsync", " harborsync "], [f"Word{i}x" for i in range(201)],
])
def test_a_malformed_readable_list_is_a_startup_error_that_quotes_no_word(words):
    raw = json.loads(elastic.EXAMPLE.read_text())
    raw["vocabulary"]["readable"] = words
    with pytest.raises(elastic.ConfigError, match="vocabulary.readable") as e:
        elastic.parse(raw, source="t")
    assert "Harbor" not in str(e.value) and "Word1" not in str(e.value)

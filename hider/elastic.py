"""Live Elasticsearch research, offline core: the field map and the response scrubber.

The design is ``docs/es-bridge-design.md``. This module is the half that
decides what Claude may *see*: a Kibana async-search response comes in, and
either a scrubbed copy goes out or a :class:`Refused` is raised. Nothing
here opens a connection; the query side is ``esquery.py``, the eval and the
stub Kibana are ``eseval.py``, and the live bridge does not exist yet.

The site configuration
----------------------

Index names, field names and naming conventions describe the estate, so they
live in ``hider.local.json`` under ``"elastic"`` (an object, or a path to a
separate JSON file), never in the repo. ``templates/elastic.example.json``
shows the shape with invented names. Every field is one of three kinds, and a
field that is not listed is a fourth:

``keep``
    declared non-sensitive. Filter, range, sort and aggregate freely. Still
    not trusted blindly: every string value gets tier 1 and the known-value
    sweep (never tier 2), in hits and in bucket keys, because a real level
    field held a personal-site URL among its spellings. An ordinary value
    comes back exactly as written.
``identifier``
    the value is replaced by a stable, typed label from the session vault.
    Queries may filter it by *label* only, exact match, never by literal or
    pattern. An optional ``shape`` regex with named groups and a ``label``
    format keep the parts of the value that are not the customer (a server's
    region, say): ``ctr-amer-042`` becomes ``ctr-amer-s01``.
``text``
    free text. Run through tier 1 and tier 2, then swept for every value the
    session already knows. Queries may ``match_phrase`` it.
unlisted
    dropped server side via ``_source.includes`` and dropped again here if
    it arrives anyway. Refused in a query.

A malformed configuration is a startup error, never a silent skip, the same
rule as ``localcfg`` and ``profiles``.

What the scrubber promises
--------------------------

* A degraded tier anywhere in the response refuses the whole response.
* The leak check (every mapped value, any length, at word boundaries) runs
  over the output, and a hit refuses the whole response. Never a partial page.
* An Elasticsearch or Kibana error becomes a fixed error class. The body is
  never forwarded: ES errors echo the query and sometimes the document.
* Aggregation bucket keys on identifier fields are labelled; a key on a
  field the plan did not declare, or an aggregation the plan did not
  declare, is a refusal.
* The mapping (label -> value) stays in this process and in the session
  files under ``out/``; the scrubbed output carries labels only.
"""

from __future__ import annotations

import contextlib
import fnmatch
import json
import math
import os
import re
import time
import dataclasses
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from . import entities, jsonscrub, localcfg, paths, pipeline, pseudonym

ENV = "HIDER_ELASTIC"
EXAMPLE = Path(__file__).resolve().parent.parent / "templates" / "elastic.example.json"
SESSIONS = Path(__file__).resolve().parent.parent / "out" / "es"
SESSION_SCHEMA = "hider.es-session.v1"

KINDS = ("keep", "identifier", "text")
#: Fields Elasticsearch adds to every hit, with the kind they get when the
#: site map does not say otherwise. ``_id`` can encode a tenant or a routing
#: key, so it is an identifier; ``_index`` is checked against the allowlist.
META_RULES = {
    "_id": {"kind": "identifier", "type": "DOC_ID"},
    "_score": "keep",
}
_TYPE_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_FIELD_RE = re.compile(r"^[@A-Za-z_][\w.@*-]{0,127}$")
_FORMAT_FIELD = re.compile(r"\{(\w+)")

DEFAULT_MAX_HITS = 100
DEFAULT_MAX_BUCKETS = 50
DEFAULT_MAX_TEXT_CHARS = 20_000
#: How long one async search may run before it is withheld as incomplete.
#: The ceiling is there because the bridge is serialised: a search that is
#: still polling blocks every other call, so ten minutes is the most one
#: query may hold it. A wider window or a filter is the answer past that.
#: Distinct phrases one query may carry, in its filters and in every
#: aggregation at any depth. A ``filters`` aggregation returns a separate
#: hit count per bucket, so without a cap one query confirms a whole list of
#: guessed words. The ceiling keeps a site from configuring that back in.
DEFAULT_MAX_PHRASES = 8
MAX_PHRASES_CEILING = 16
#: Distinct plain-word phrases one **case** may use on text fields, over all
#: its queries (``max_phrases`` is per query). 0 turns the budget off.
DEFAULT_PHRASE_BUDGET = 150
PHRASE_BUDGET_CEILING = 2000
DEFAULT_POLL_TIMEOUT_S = 120
MAX_POLL_TIMEOUT_S = 600
#: The name vocabulary (:class:`VocabularyBuild`, :class:`VocabularyIndex`).
#: It is built **once per cluster, when the bridge signs in**, over the last
#: ``days``, and topped up every ``VOCABULARY_REFRESH_S`` with only the time
#: since the last read. ``max`` is the hard ceiling per field, above which
#: the build fails rather than leaving a partial list; ``budget_s`` is how
#: long a whole build may take.
#:
#: It used to be read inside each case, for the case's own window. Measured
#: against a real cluster that cannot work: one composite page of 1,000
#: values for one field takes 8 to 35 seconds, every name field holds far
#: more than 1,000 values in an hour, and a one-hour case read 49 hours once
#: the margin was added. No per-case budget a human would wait for covers
#: that, so every case was refused. Once per cluster, with a long budget and
#: a saved result, is the only shape that fits the measured cost.
DEFAULT_VOCABULARY_DAYS = 30
MAX_VOCABULARY_DAYS = 400
DEFAULT_VOCABULARY_MAX = 50_000
MAX_VOCABULARY_MAX = 200_000
#: Values one composite page asks for. Fixed: it is a transport detail, not a
#: safety boundary (the ceiling and the budget are), and a site that could
#: tune it could only make the read slower or heavier.
VOCABULARY_PAGE = 1_000
#: Wall clock **one slice** of a build may take before that slice is
#: abandoned (see :data:`VOCABULARY_SLICE_S`). It used to be the budget for
#: a whole build, which could not work: a build over the whole retention
#: period is hours on a real estate, so one number either refused every
#: build or meant nothing. Per slice, a slow slice fails alone and the next
#: tick retries it, and what is already saved stays saved.
DEFAULT_VOCABULARY_BUDGET_S = 1200.0
MAX_VOCABULARY_BUDGET_S = 7200.0
#: ``vocabulary.readable``: names the site declares words of its own system
#: (a dataset, a component, a product). At most this many, so the list
#: stays something a person reads.
MAX_VOCABULARY_READABLE = 200
VOCABULARY_REFRESH_S = 600.0
#: How far the end of the cover may fall behind now before a case is
#: refused: past it, a name first logged in the gap has never been read and
#: would be plain text on a page. An hour, or one refresh plus one slice
#: budget if a site's budget makes that longer - so a top-up that is merely
#: slow, or one failure inside it, still serves (as stale).
VOCABULARY_MAX_GAP_S = 3600.0


def vocabulary_max_gap(config: "ElasticConfig") -> float:
    return max(VOCABULARY_MAX_GAP_S, VOCABULARY_REFRESH_S + config.vocabulary_budget_s)
#: How much of the time range one slice of a build covers. One day, newest
#: first, for two measured reasons. **Cost**: a composite page over a
#: 30-day range was measured at 31 to 297 seconds against 8 to 35 for the
#: same page over a day or an hour, so narrowing the range is what makes a
#: page affordable at all. **Usefulness**: the recent slices are the ones a
#: case needs, they are saved as soon as they are read, and the build keeps
#: extending backwards without holding anything up.
VOCABULARY_SLICE_S = 86400.0
#: How far back the vocabulary must reach before cases are served from it.
#: Until then a case is refused with ``vocabulary_building``; after it,
#: cases run while the older slices are still being read. Two days, so a
#: case about yesterday is covered.
VOCABULARY_SERVE_DAYS = 2
#: How long a failed slice waits before the serve loop tries it again.
VOCABULARY_RETRY_S = 60.0
VOCABULARY_AGG = "hider_vocabulary"
#: The one composite source name in a vocabulary aggregation.
VOCABULARY_SOURCE = "v"
#: The distinct-count probe each field gets before it is paged: one
#: ``cardinality`` aggregation, one request, no paging and no sort.
VOCABULARY_COUNT_AGG = "hider_vocabulary_n"
#: Elasticsearch's ceiling on ``precision_threshold``. Below it a
#: cardinality count is near enough exact; above it the error is a fraction
#: of a percent. Asked for at the cap, so the answer is at its most accurate
#: exactly where the decision is made.
VOCABULARY_PRECISION_CEILING = 40_000
#: How far a cardinality count is assumed to be out, as a share of itself.
#: Elasticsearch's cardinality is approximate (HyperLogLog++); measured
#: error is under 2% at the default precision and a fraction of a percent
#: near the threshold, so 5% is a margin, not an estimate. It is applied in
#: whichever direction **keeps the build running**: a field within the
#: margin of the cap is treated as over it when the field set is the default
#: (left out, the build carries on) and as under it when the site map lists
#: the field itself (paged, with the exact page-time count deciding, because
#: there the answer to "over the cap" is to refuse the slice).
VOCABULARY_PROBE_MARGIN = 0.05
#: How long an "over the cap" decision stands before the field is probed
#: again. A day: long enough that one cover's thirty slices and any restart
#: within the day ask once, short enough that raising the cap or fixing the
#: field takes effect the next day without clearing anything by hand.
VOCABULARY_OVER_CAP_S = 86400.0
#: A returning field (back from over the cap, read but not waited for)
#: whose own slice fails waits before it is tried again: the retry delay
#: doubles from VOCABULARY_RETRY_S up to this ceiling, so a field that
#: fails for ever costs at most one attempt an hour - one request for a
#: failing recount, two (the count and the first page) for a failing page.
VOCABULARY_RETURNING_RETRY_MAX_S = 3600.0
#: How long a returning field may keep failing before it is reported as
#: STUCK. Cases are still served: its values were readable in text while
#: it was over the cap and stay so; this only makes it loud.
VOCABULARY_RETURNING_STUCK_S = 3600.0
#: The narrowest **extension** slice: a slice reaching further back for
#: fields that already serve cases. On a cluster whose older days sit on
#: slower storage a one-day slice of an old day can cost more than
#: ``vocabulary.budget_s`` (measured on one cluster: about 42s for a recent
#: day, 600-730s for a day 10 to 20 days old, one at 1,028s of a 1,200s
#: budget, two failed). A failed extension slice is retried at half its
#: width, down to this floor; at the floor the retry delay doubles from
#: VOCABULARY_RETRY_S to VOCABULARY_EXTEND_RETRY_MAX_S instead, and the
#: VOCAB line says the cover stops there and why.
VOCABULARY_EXTEND_MIN_S = 3600.0
#: A **catch-up** slice (forward from a cover that is behind the gap bound)
#: that has spent more than this share of ``vocabulary.budget_s`` with more
#: than VOCABULARY_SERVE_DAYS one-day slices still to read before cases can
#: run is abandoned (nothing it read is kept), and the fields it was for are
#: read again newest day first, as a first build is, with their old cover
#: set aside and still applied (VocabularyIndex.hold_over). A failed
#: catch-up slice does the same. A quarter: well above a fast cluster's
#: catch-up slice (75s worst on the es-eval fixture, about four minutes on
#: a large fast estate), well below one slow old day (600-730s measured).
VOCABULARY_CATCH_UP_SLOW_SHARE = 0.25
#: The longest wait between two attempts at an extension slice at its floor.
VOCABULARY_EXTEND_RETRY_MAX_S = 3600.0
#: A field at or above this share of its cap is reported as near it.
VOCABULARY_NEAR_CAP = 0.8
#: Identifier types a site may not read as a vocabulary, and why: one value
#: per person, mailbox, object or machine (tens of thousands, and a terms
#: aggregation over them is the expensive kind), numbers (a vocabulary of
#: numbers would erase counts and sizes from every message), and types tier 1
#: already finds by shape in any text.
NO_VOCABULARY_TYPES: dict[str, str] = {
    **dict.fromkeys(("UPN_EMAIL", "EMAIL", "PERSON_NAME", "USER_NAME", "ACCOUNT_NAME"),
                    "one value per user account"),
    **dict.fromkeys(("GUID", "TENANT_ID", "SESSION_GUID", "OBJECT_GUID", "DOC_ID", "ITEM_ID"),
                    "one value per object; tier 1 finds ids by shape"),
    **dict.fromkeys(("IPV4", "IPV6", "MAC_ADDRESS", "HOSTNAME_FQDN", "SERVER_NAME",
                     "INSTANCE_NAME"), "one value per machine; shaped, found by tier 1 or a site shape"),
    **dict.fromkeys(("TENANT_SIZE", "CLOUD_ACCOUNT"), "a number: it would erase counts from text"),
}
#: One-word names that are ordinary words in log text. The list lives in
#: ``jsonscrub`` because both scrubbers read it - the Elasticsearch one
#: here (``vocabulary_skip``, ``readable_in_text``) and the JSON-export
#: one (``jsonscrub._ordinary_name``) - and the import direction only
#: allows elastic -> jsonscrub. One list, not two copies: a word added
#: for one surface must mean the same on the other. This name stays as
#: the documented spelling; the contents are unchanged.
ORDINARY_NAME_WORDS: frozenset[str] = jsonscrub.ORDINARY_NAME_WORDS
#: A one-word name that is an HTTP method is not made vocabulary: a job
#: called ``Delete`` would hide the method in every request line and the
#: verb in every message ("failed to delete item"). The standard methods,
#: a fixed list; a name kept out this way keeps its label in its own field.
HTTP_METHOD_WORDS: frozenset[str] = frozenset(
    ("GET", "HEAD", "POST", "PUT", "DELETE", "CONNECT", "OPTIONS", "TRACE", "PATCH"))
#: Elasticsearch names a data stream's backing indices
#: ``.ds-<stream>-<yyyy.MM.dd>-<generation>``, and a hit names the backing
#: index, never the stream the query targeted. The suffix is fixed, so the
#: stream name is recovered exactly; the greedy group is safe because the
#: anchor is the end of the name.
def _count(n: Any) -> str:
    """A count for a refusal message: the number, or ``?`` for anything
    that is not one, so a reply's own text never reaches the message."""
    return str(n) if type(n) is int else "?"


#: Appended to every ``incomplete`` refusal: the search was too wide to finish
#: whole, and these are the levers the grammar has.
INCOMPLETE_HINT = ("narrow the query: a shorter time window, a more specific phrase or an "
                   "exact filter, or one index pattern instead of a wide one")
_BACKING_INDEX = re.compile(r"^\.ds-(?P<stream>.+)-\d{4}\.\d{2}\.\d{2}-\d{6,}$")

#: strips a ``partial-`` or ``restored-`` management prefix so the backing
#: index behind it is checked by its stream, exactly as it would be alone.
_UNWRAP_INDEX_PREFIX = re.compile(r"^(?:partial|restored)-(?=\.ds-)")

#: A keep value made only of digits and time punctuation (timestamps,
#: durations, versions, counts rendered as strings). T and Z are the only
#: letters an ISO timestamp carries, and no identifier fits this alphabet -
#: a GUID needs hex letters, a name needs letters - so these skip the keep
#: pass entirely. Anything else goes through tier 1.
_TIME_SHAPED = re.compile(r"[0-9 .:,+\-TZ/]{0,64}")


class ConfigError(RuntimeError):
    """The elastic configuration could not be loaded. Never a warning."""


class Refused(Exception):
    """The bridge will not show this to Claude, or will not send this query.

    ``code`` is one of a small fixed vocabulary so a decision log can count
    refusals by kind without ever carrying a value. ``message`` is safe to
    show to the model: it names the rule, not the data.
    """

    def __init__(self, code: str, message: str, *, label: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        #: the label a refusal was about, for the decision log. A label is
        #: not a value - it is what Claude typed - so logging it is safe,
        #: and it is the only way to see a case guessing at labels.
        self.label = label
        #: decisions about a refusal, for the human surfaces (the decision
        #: log, es-smoke, es-review). Never a value: shapes and counts
        #: only. Nothing that reads this feeds a model.
        self.detail: dict | None = None


#: Elasticsearch's own index-name prefixes and stream markers that stay as
#: written in a refused index name's shape. Everything else: each run of
#: letters becomes L, each run of digits becomes 9, other characters stay.
_INDEX_SHAPE_PREFIXES = ("partial-", "restored-", "shrink-", "downsample-")
_INDEX_SHAPE_MARKERS = (".ds-", ".fs-")


def index_shape(name: str) -> str:
    """The shape of an index name, for a person reading a ``bad_index``
    refusal: which of Elasticsearch's own prefixes and stream markers it
    carried, with every other run of letters as ``L`` and of digits as
    ``9``. No letter of the name, no first letter and no length survive -
    in any script: a name written outside ASCII is hidden the same way,
    and whatever is then neither a letter, a digit nor ASCII punctuation
    (a combining mark, a symbol, a space) becomes ``?``."""
    rest = name
    head = ""
    for prefix in _INDEX_SHAPE_PREFIXES:
        if rest.startswith(prefix):
            head = prefix
            rest = rest[len(prefix):]
            break
    for marker in _INDEX_SHAPE_MARKERS:
        if rest.startswith(marker):
            head += marker
            rest = rest[len(marker):]
            break
    body = re.sub(r"[^\W\d_]+", "L", rest)
    body = re.sub(r"\d+", "9", body)
    body = re.sub(r"[^L9!-/:-@\[-`{-~]+", "?", body)
    return head + body


#: how many nodes of a refused reply are walked for index names: far more
#: than a page of hits or a group read's ranges hold, and a bound all the same
_INDEX_SHAPE_WALK_MAX = 100_000


def _index_shape_counts(raw: Any, allowed: Callable[[str], bool]) -> list[dict]:
    """Shapes of the *refused* ``_index`` names in a reply, with the number
    of hits carrying each, most frequent first, at most five shapes and one
    count of the rest. A name ``allowed`` admits is not counted: an allowed
    and a refused name can share a shape, and the line must say what was
    refused. Hits are read wherever the reply carries them - the page's own
    and those under an aggregation (a ``top_hits``, a group read's ranges) -
    and a document's own content (``_source``, ``fields``) is never read.
    The decision log's record of a ``bad_index`` refusal."""
    counts: dict[str, int] = {}
    stack: list[Any] = [raw.get("rawResponse", raw)] if isinstance(raw, dict) else []
    walked = 0
    while stack and walked < _INDEX_SHAPE_WALK_MAX:
        node = stack.pop()
        walked += 1
        if isinstance(node, dict):
            idx = node.get("_index")
            if isinstance(idx, str) and not allowed(idx):
                shape = index_shape(idx)
                counts[shape] = counts.get(shape, 0) + 1
            stack.extend(v for k, v in node.items()
                         if k not in ("_source", "fields") and isinstance(v, (dict, list)))
        elif isinstance(node, list):
            stack.extend(v for v in node if isinstance(v, (dict, list)))
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    out = [{"index_shape": shape, "hits": n} for shape, n in ordered[:5]]
    rest = sum(n for _, n in ordered[5:])
    if rest:
        out.append({"index_shape": "<other>", "hits": rest})
    return out


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldRule:
    pattern: str
    kind: str
    type: str = ""
    shape: re.Pattern | None = dataclasses.field(default=None, compare=False)
    label: str = ""

    @property
    def is_glob(self) -> bool:
        return "*" in self.pattern

    def matches(self, path: str) -> bool:
        if self.is_glob:
            return fnmatch.fnmatchcase(path, self.pattern)
        return path == self.pattern

    @property
    def specificity(self) -> tuple[int, int]:
        return (0 if self.is_glob else 1, len(self.pattern))


@dataclass(frozen=True)
class Cluster:
    """One Kibana the bridge may talk to. The name is what Claude sees."""

    name: str
    kibana: str  # origin, e.g. https://kibana-emea.example.net, no path

    @property
    def host(self) -> str:
        return self.kibana.split("//", 1)[1].split("/", 1)[0].lower()


#: An alias is what Claude sees and types in place of a real name.
_ALIAS_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")

#: What a name Claude typed becomes when it is neither an alias nor a name
#: shown as written: a name nothing in a site map may carry, so the grammar
#: refuses it exactly as it refuses an invented one.
ALIAS_UNKNOWN = "zz_not_in_the_site_map"


@dataclass(frozen=True)
class Aliases:
    """``aliases`` in the site map: the names Claude sees in place of the
    real cluster keys, index patterns and field paths.

    Each is a tuple of ``(real, alias)`` pairs covering **every** name of
    its kind; ``alias`` is ``None`` for a name the site chose to show as
    written (``true`` in the file). Nothing is aliased by default and
    nothing is shown by omission: a name missing from the section is a load
    error (:func:`_parse_aliases`)."""

    clusters: tuple[tuple[str, str | None], ...] = ()
    indices: tuple[tuple[str, str | None], ...] = ()
    fields: tuple[tuple[str, str | None], ...] = ()


@dataclass(frozen=True)
class ElasticConfig:
    indices: tuple[str, ...]
    fields: tuple[FieldRule, ...]
    time_field: str = "@timestamp"
    max_hits: int = DEFAULT_MAX_HITS
    max_buckets: int = DEFAULT_MAX_BUCKETS
    max_text_chars: int = DEFAULT_MAX_TEXT_CHARS
    source: str = ""
    #: the live side (``esbridge``): clusters by name, and the dedicated
    #: browser profile. Both optional for the offline core.
    clusters: tuple[Cluster, ...] = ()
    profile_dir: str = ""
    poll_timeout_s: float = DEFAULT_POLL_TIMEOUT_S
    max_phrases: int = DEFAULT_MAX_PHRASES
    phrase_budget: int = DEFAULT_PHRASE_BUDGET
    #: identifier fields read as a vocabulary; None: the site map did not
    #: say, so every field that *could* be read (:attr:`learnable_rules`)
    vocabulary_fields: tuple[str, ...] | None = None
    vocabulary_days: int = DEFAULT_VOCABULARY_DAYS
    vocabulary_max: int = DEFAULT_VOCABULARY_MAX
    vocabulary_budget_s: float = DEFAULT_VOCABULARY_BUDGET_S
    #: names the site map lists as words of its own system, normalised
    #: (:func:`jsonscrub._norm`): a learnt name that is one of them whole
    #: keeps its label in its own field and stays readable everywhere else
    vocabulary_readable: frozenset = frozenset()
    #: ``aliases``: the names Claude sees instead of the real ones, or None
    #: (every name as written, the behaviour before aliases existed)
    aliases: "Aliases | None" = None

    @property
    def learnable_rules(self) -> tuple["FieldRule", ...]:
        """Every identifier field a vocabulary may hold: non-glob, unshaped,
        and of a type outside :data:`NO_VOCABULARY_TYPES`.

        Exactly the set ``_parse_vocabulary`` accepts, so the default can
        never be something a site map would be refused for listing, and a
        map that lists every field it is allowed to list gets the default.
        """
        return tuple(r for r in self.fields
                     if r.kind == "identifier" and not r.is_glob and r.shape is None
                     and r.type not in NO_VOCABULARY_TYPES)

    @property
    def vocabulary_rules(self) -> tuple["FieldRule", ...]:
        if self.vocabulary_fields is None:
            # No vocabulary section: read every field that can be read. The
            # earlier default was JOB_NAME only, which left tenant, full
            # tenant and resource names readable in message text at any
            # site that had not written the section - the common case, and
            # the fields most likely to carry the customer's name.
            return self.learnable_rules
        by = {r.pattern: r for r in self.fields}
        return tuple(by[f] for f in self.vocabulary_fields)

    @property
    def vocabulary_omitted(self) -> tuple[str, ...]:
        """Field names a vocabulary could hold but this map does not read.

        Empty unless the map lists ``vocabulary.fields``, since the default
        is everything. Reported by ``es-smoke`` so a site can see what its
        own list leaves readable in message text; names only, never values.
        """
        read = {r.pattern for r in self.vocabulary_rules}
        return tuple(r.pattern for r in self.learnable_rules if r.pattern not in read)

    def cluster(self, name: str) -> Cluster | None:
        for c in self.clusters:
            if c.name == name:
                return c
        return None

    def rule(self, path: str) -> FieldRule | None:
        """The most specific rule for a dotted field path, or None (unlisted)."""
        best = None
        for r in self.fields:
            if r.matches(path) and (best is None or r.specificity > best.specificity):
                best = r
        return best

    def closest_field(self, name: str) -> str | None:
        """The site-map field most like ``name``, for a refusal hint. Field
        names are what ``summary`` already tells Claude, so naming one here
        discloses nothing new."""
        import difflib
        hit = difflib.get_close_matches(name, [r.pattern for r in self.fields], n=1, cutoff=0.6)
        return hit[0] if hit else None

    def source_includes(self) -> list[str]:
        return [r.pattern for r in self.fields]

    @property
    def shaped_rules(self) -> tuple[FieldRule, ...]:
        return tuple(r for r in self.fields if r.shape is not None)

    def index_allowed(self, name: str) -> bool:
        """An index name a hit came from must match one allowlisted pattern.

        A data stream's backing index is admitted when its *stream* matches:
        ``.ds-logs-app-default-2026.08.20-000001`` under ``logs-app-*``. That
        admits nothing the pattern did not already reach (querying the
        pattern is what returned the backing index), and nothing else that
        starts with ``.ds-``: the name must have the backing-index suffix and
        the stream in front of it must match. A failure-store index
        (``.fs-``) or a downsampled one is not the stream and stays refused.
        A ``partial-`` or ``restored-`` prefix in front of a backing index
        name is stripped first, so the name behind it is checked by the
        same stream.
        """
        if any(fnmatch.fnmatchcase(name, pat) for pat in self.indices):
            return True
        name = _UNWRAP_INDEX_PREFIX.sub("", name)
        m = _BACKING_INDEX.match(name)
        return m is not None and any(fnmatch.fnmatchcase(m.group("stream"), pat)
                                     for pat in self.indices)

    def summary(self) -> dict:
        """What Claude may be told: names and kinds, nothing else."""
        return {
            "indices": list(self.indices),
            "time_field": self.time_field,
            "fields": {r.pattern: r.kind for r in sorted(self.fields, key=lambda r: r.pattern)},
            "max_hits": self.max_hits,
            "max_buckets": self.max_buckets,
            "max_phrases": self.max_phrases,
            "phrase_budget": self.phrase_budget,
            "clusters": [c.name for c in self.clusters],
        }


def _parse_rule(path: str, raw: Any, source: str) -> FieldRule:
    where = f"{source}: field {path!r}"
    if not _FIELD_RE.match(path):
        raise ConfigError(f"{where}: not a usable field name")
    if isinstance(raw, str):
        raw = {"kind": raw}
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: must be a kind string or an object")
    unknown = set(raw) - {"kind", "type", "shape", "label"}
    if unknown:
        raise ConfigError(f"{where}: unknown keys {sorted(unknown)}")
    kind = raw.get("kind")
    if kind not in KINDS:
        raise ConfigError(f"{where}: kind must be one of {list(KINDS)}, got {kind!r}")
    etype = raw.get("type", "")
    shape_src = raw.get("shape")
    label = raw.get("label", "")
    if kind != "identifier":
        if etype or shape_src or label:
            raise ConfigError(f"{where}: type/shape/label only apply to identifier fields")
        return FieldRule(path, kind)
    if not isinstance(etype, str) or not _TYPE_RE.match(etype):
        raise ConfigError(f"{where}: identifier needs a type like TENANT_ID or SERVER_NAME")
    canonical = pseudonym._canonical_type(etype)
    if canonical in entities.SECRET_TYPES:
        raise ConfigError(f"{where}: {etype} is a secret type; a secret is destroyed by the "
                          "text tiers, it cannot be an identifier field")
    if (shape_src is None) != (not label):
        raise ConfigError(f"{where}: shape and label go together")
    if shape_src is None:
        return FieldRule(path, kind, etype)
    try:
        shape = re.compile(shape_src)
    except re.error as e:
        raise ConfigError(f"{where}: shape does not compile: {e}") from e
    if "n" in shape.groupindex:
        raise ConfigError(f"{where}: the group name 'n' is reserved for the ordinal")
    used = set(_FORMAT_FIELD.findall(label))
    if "n" not in used:
        raise ConfigError(f"{where}: label must include the ordinal {{n}}")
    missing = used - set(shape.groupindex) - {"n"}
    if missing:
        raise ConfigError(f"{where}: label refers to groups {sorted(missing)} the shape "
                          "does not define")
    # A label must never be a value the shape itself matches, or a pseudonym
    # could collide with a real server. Render one with the group text left
    # in and the ordinal set, and demand the shape rejects it.
    probe = {g: "a" for g in shape.groupindex}
    try:
        rendered = label.format(n=1, **probe)
    except (KeyError, ValueError, IndexError) as e:
        raise ConfigError(f"{where}: label format is invalid: {e}") from e
    if shape.fullmatch(rendered) or shape.fullmatch(label.format(n=1, **{g: "1" for g in probe})):
        raise ConfigError(f"{where}: label {label!r} can itself match shape {shape_src!r}; "
                          "a pseudonym must not look like a real value")
    return FieldRule(path, kind, etype, shape, label)


_CLUSTER_NAME = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_ORIGIN = re.compile(r"^https?://[A-Za-z0-9.-]+(?::\d{1,5})?$")


def _parse_clusters(raw: Any, source: str) -> tuple[Cluster, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, dict) or not raw:
        raise ConfigError(f"{source}: clusters is an object of name -> {{kibana: origin}}")
    out = []
    for name, spec in raw.items():
        if not isinstance(name, str) or not _CLUSTER_NAME.match(name):
            raise ConfigError(f"{source}: cluster names are short lowercase words, got {name!r}")
        if isinstance(spec, str):
            spec = {"kibana": spec}
        if not isinstance(spec, dict) or set(spec) - {"kibana"} or "kibana" not in spec:
            raise ConfigError(f"{source}: cluster {name!r} takes exactly {{kibana: origin}}")
        origin = spec["kibana"]
        if not isinstance(origin, str) or not _ORIGIN.match(origin.rstrip("/")):
            raise ConfigError(f"{source}: cluster {name!r}: kibana must be an origin like "
                              "https://host[:port], no path")
        origin = origin.rstrip("/")
        host = origin.split("//", 1)[1].split(":")[0].lower()
        if origin.startswith("http://") and host not in {"127.0.0.1", "localhost", "::1"}:
            raise ConfigError(f"{source}: cluster {name!r}: plain http is only allowed on loopback")
        out.append(Cluster(name, origin))
    return tuple(out)


def _parse_vocabulary(raw: Any, rules: tuple[FieldRule, ...], source: str) -> dict:
    """``{"fields": [...], "days": 30, "max": 50000, "budget_s": 1200,
    "readable": [...]}``, all optional.

    Each field must be a listed, non-glob identifier without a shape, of a
    type a vocabulary may hold (:data:`NO_VOCABULARY_TYPES` says which may
    not, and why). Absent: every field that could be listed."""
    if raw is None:
        return {}
    known = {"fields", "days", "max", "budget_s", "readable", "_comment"}
    if not isinstance(raw, dict) or set(raw) - known:
        raise ConfigError(f"{source}: vocabulary must be an object with "
                          f"{', '.join(sorted(known - {'_comment'}))}")
    out: dict[str, Any] = {}
    for key, default, ceiling in (("days", DEFAULT_VOCABULARY_DAYS, MAX_VOCABULARY_DAYS),
                                  ("max", DEFAULT_VOCABULARY_MAX, MAX_VOCABULARY_MAX)):
        v = raw.get(key, default)
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= ceiling:
            raise ConfigError(f"{source}: vocabulary.{key} must be an integer, 1..{ceiling}")
        out[f"vocabulary_{key}"] = v
    budget = raw.get("budget_s", DEFAULT_VOCABULARY_BUDGET_S)
    if isinstance(budget, bool) or not isinstance(budget, (int, float)) \
            or not 1 <= budget <= MAX_VOCABULARY_BUDGET_S:
        raise ConfigError(f"{source}: vocabulary.budget_s must be a number, "
                          f"1..{MAX_VOCABULARY_BUDGET_S:g}")
    out["vocabulary_budget_s"] = float(budget)
    if "readable" in raw:
        # The words are the site's own text, so no message quotes one: a
        # refusal names the position.
        words = raw["readable"]
        if not isinstance(words, list) or len(words) > MAX_VOCABULARY_READABLE:
            raise ConfigError(f"{source}: vocabulary.readable must be a list of at most "
                              f"{MAX_VOCABULARY_READABLE} names")
        normed = []
        for i, w in enumerate(words):
            if not isinstance(w, str) or not any(c.isalpha() for c in w) \
                    or len(w) > 80 or "<" in w or ">" in w or "*" in w:
                raise ConfigError(f"{source}: vocabulary.readable entry {i + 1} must be a "
                                  "name with a letter, at most 80 characters, no label and "
                                  "no wildcard")
            normed.append(jsonscrub._norm(w))
        if len(set(normed)) != len(normed):
            raise ConfigError(f"{source}: vocabulary.readable lists a name twice")
        out["vocabulary_readable"] = frozenset(normed)
    if "fields" in raw:
        fields = raw["fields"]
        if not isinstance(fields, list) or not all(isinstance(f, str) for f in fields) \
                or len(set(fields)) != len(fields):
            raise ConfigError(f"{source}: vocabulary.fields must list distinct field names")
        by = {r.pattern: r for r in rules}
        for f in fields:
            r = by.get(f)
            if r is None or r.kind != "identifier" or r.is_glob:
                raise ConfigError(f"{source}: vocabulary field {f} must be a listed identifier "
                                  "field, not a glob")
            if r.shape is not None:
                raise ConfigError(f"{source}: vocabulary field {f} has a shape; the shape "
                                  "already finds its values in text")
            why = NO_VOCABULARY_TYPES.get(r.type)
            if why:
                raise ConfigError(f"{source}: vocabulary field {f} is {r.type}: {why}")
        out["vocabulary_fields"] = tuple(fields)
    return out


def parse(raw: Any, *, source: str = "elastic") -> ElasticConfig:
    if not isinstance(raw, dict):
        raise ConfigError(f"{source}: top level must be an object")
    allowed = {"_comment", "indices", "fields", "time_field", "max_hits", "max_buckets",
               "max_text_chars", "clusters", "profile_dir", "poll_timeout_s",
               "max_phrases", "phrase_budget", "vocabulary", "aliases"}
    unknown = set(raw) - allowed
    if unknown:
        raise ConfigError(f"{source}: unknown keys {sorted(unknown)}")
    indices = raw.get("indices")
    if not isinstance(indices, list) or not indices or not all(
            isinstance(i, str) and _FIELD_RE.match(i) for i in indices):
        raise ConfigError(f"{source}: indices must be a non-empty list of index patterns")
    fields_raw = raw.get("fields")
    if not isinstance(fields_raw, dict) or not fields_raw:
        raise ConfigError(f"{source}: fields must be a non-empty object")
    rules = tuple(_parse_rule(k, v, source) for k, v in fields_raw.items())
    time_field = raw.get("time_field", "@timestamp")
    if not isinstance(time_field, str) or not _FIELD_RE.match(time_field):
        raise ConfigError(f"{source}: time_field must be a field name")
    caps = {}
    for key, default in (("max_hits", DEFAULT_MAX_HITS), ("max_buckets", DEFAULT_MAX_BUCKETS),
                         ("max_text_chars", DEFAULT_MAX_TEXT_CHARS)):
        v = raw.get(key, default)
        if isinstance(v, bool) or not isinstance(v, int) or v < 1:
            raise ConfigError(f"{source}: {key} must be a positive integer")
        caps[key] = v
    clusters = _parse_clusters(raw.get("clusters"), source)
    profile_dir = raw.get("profile_dir", "")
    if not isinstance(profile_dir, str):
        raise ConfigError(f"{source}: profile_dir must be a path string")
    poll = raw.get("poll_timeout_s", DEFAULT_POLL_TIMEOUT_S)
    if isinstance(poll, bool) or not isinstance(poll, (int, float)) \
            or not 1 <= poll <= MAX_POLL_TIMEOUT_S:
        raise ConfigError(f"{source}: poll_timeout_s must be a number of seconds, "
                          f"1..{MAX_POLL_TIMEOUT_S}")
    phrases = raw.get("max_phrases", DEFAULT_MAX_PHRASES)
    if isinstance(phrases, bool) or not isinstance(phrases, int) \
            or not 0 <= phrases <= MAX_PHRASES_CEILING:
        raise ConfigError(f"{source}: max_phrases must be an integer, 0..{MAX_PHRASES_CEILING} "
                          "(0 turns text queries off)")
    budget = raw.get("phrase_budget", DEFAULT_PHRASE_BUDGET)
    if isinstance(budget, bool) or not isinstance(budget, int) \
            or not 0 <= budget <= PHRASE_BUDGET_CEILING:
        raise ConfigError(f"{source}: phrase_budget must be an integer, 0..{PHRASE_BUDGET_CEILING} "
                          "(0 turns the per-case budget off)")
    cfg = ElasticConfig(tuple(indices), rules, time_field, source=source, clusters=clusters,
                        profile_dir=profile_dir, poll_timeout_s=float(poll),
                        max_phrases=phrases, phrase_budget=budget, **caps)
    tf = cfg.rule(time_field)
    if tf is None or tf.kind != "keep":
        raise ConfigError(f"{source}: time_field {time_field!r} must be listed as keep")
    # Custom identifier types mint labels <Type_Name-NN>; two types that
    # render the same prefix would mint colliding labels for different
    # values, and the built-in prefixes are taken.
    prefixes: dict[str, str] = {s.label_prefix: s.name for s in entities.SPECS}
    for r in rules:
        if r.kind != "identifier" or r.shape is not None or r.type in entities.BY_NAME:
            continue
        canonical = pseudonym._canonical_type(r.type)
        if canonical in entities.BY_NAME:
            continue
        prefix = r.type.title()
        owner = prefixes.setdefault(prefix, r.type)
        if owner != r.type:
            raise ConfigError(f"{source}: identifier type {r.type!r} would label as "
                              f"<{prefix}-NN>, which {owner!r} already uses")
    # last: the fields it names are checked against everything above
    cfg = dataclasses.replace(cfg, **_parse_vocabulary(raw.get("vocabulary"), rules, source))
    return dataclasses.replace(cfg, aliases=_parse_aliases(raw.get("aliases"), cfg, source))


def _parse_aliases(raw: Any, cfg: ElasticConfig, source: str) -> Aliases | None:
    """``{"clusters": {...}, "indices": {...}, "fields": {...}}``: per real
    name an alias, or ``true`` to show that name as written.

    Default-deny: with the section present every cluster key, index pattern
    and field rule must be listed, so a field added to the map later cannot
    reach Claude under its real name by being forgotten here. A glob field
    rule has no single name to replace and can only be ``true``; the
    concrete paths under it are then shown as written."""
    if raw is None:
        return None
    where = f"{source}: aliases"
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} must be an object")
    unknown = set(raw) - {"clusters", "indices", "fields", "_comment"}
    if unknown:
        raise ConfigError(f"{where}: unknown keys {sorted(unknown)}")
    out: dict[str, tuple[tuple[str, str | None], ...]] = {}
    for kind, names in (("clusters", [c.name for c in cfg.clusters]),
                        ("indices", list(cfg.indices)),
                        ("fields", [r.pattern for r in cfg.fields])):
        section = raw.get(kind, {})
        if not isinstance(section, dict):
            raise ConfigError(f"{where}.{kind} must be an object of name -> alias or true")
        extra = sorted(set(section) - set(names))
        if extra:
            raise ConfigError(f"{where}.{kind} lists {len(extra)} name(s) the site map does "
                              f"not have, the first: {extra[0]!r}")
        missing = [n for n in names if n not in section]
        if missing:
            raise ConfigError(f"{where}.{kind} must list every name: {len(missing)} missing, "
                              f"the first: {missing[0]!r} (an alias, or true to show it as "
                              "written)")
        pairs, seen = [], set()
        for name in names:
            alias = section[name]
            if alias is True:
                pairs.append((name, None))
                continue
            if not isinstance(alias, str) or not _ALIAS_RE.match(alias):
                raise ConfigError(f"{where}.{kind}[{name!r}] must be true or an alias of "
                                  "lowercase letters, digits and _ (at most 32, a letter first)")
            if kind == "fields" and "*" in name:
                raise ConfigError(f"{where}.fields[{name!r}]: a glob rule has no one name to "
                                  "replace; set it to true or list its fields one by one")
            if alias in seen:
                raise ConfigError(f"{where}.{kind}: the alias {alias!r} is used twice")
            if alias in names or alias == ALIAS_UNKNOWN:
                raise ConfigError(f"{where}.{kind}: the alias {alias!r} is a real name of "
                                  "this site map")
            if kind == "fields" and cfg.rule(alias) is not None:
                raise ConfigError(f"{where}.fields: the alias {alias!r} matches a field rule")
            seen.add(alias)
            pairs.append((name, alias))
        out[kind] = tuple(pairs)
    if cfg.rule(ALIAS_UNKNOWN) is not None or ALIAS_UNKNOWN in cfg.indices:
        raise ConfigError(f"{where}: a rule of this site map matches the reserved name "
                          f"{ALIAS_UNKNOWN!r}")
    return Aliases(**out)


def load(path: str | Path) -> ElasticConfig:
    p = Path(path).expanduser()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise ConfigError(f"{p}: not found") from e
    except json.JSONDecodeError as e:
        raise ConfigError(f"{p}: not valid JSON: {e}") from e
    return parse(raw, source=str(p))


def active() -> ElasticConfig | None:
    """The site's elastic configuration, or None when the machine has none.

    ``HIDER_ELASTIC`` names a file; otherwise ``hider.local.json`` may carry
    ``"elastic"`` as an object or as a path string. Nothing is read from the
    repository's example.
    """
    import os

    env = os.environ.get(ENV)
    if env:
        return load(env)
    raw = localcfg.settings().get("elastic")
    if raw is None:
        return None
    if isinstance(raw, str):
        return load(raw)
    return parse(raw, source="hider.local.json#elastic")


# ---------------------------------------------------------------------------
# The query plan the scrubber needs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AggPlan:
    """What ``esquery`` compiled, in the terms the response scrubber needs."""

    type: str
    field: str = ""
    rule: FieldRule | None = None
    subs: dict[str, "AggPlan"] = dataclasses.field(default_factory=dict)
    #: for ``filters``: the bucket names the caller chose (validated words)
    names: tuple[str, ...] = ()


#: How many documents a ``text_groups`` read scrubs and groups per request.
#: Not a parameter, so a query cannot widen it. A read is a stratified
#: sample: the scope's time span is cut into at most TEXT_GROUP_STRATA equal
#: slices (fewer when the site's ``max_buckets`` is lower) and the newest
#: ``TEXT_GROUP_SAMPLE // strata`` documents of each are read in one request,
#: so a noisy last minute weighs what its slice weighs, not the whole
#: sample. Exact when every slice fits; when the scope fits the sample but
#: one slice does not, a second request reads the whole scope.
TEXT_GROUP_SAMPLE = 1000
TEXT_GROUP_STRATA = 50
#: documents read from one slice never exceed Elasticsearch's default
#: ``index.max_inner_result_window``, which is what bounds a top_hits size
TEXT_GROUP_MAX_PER_STRATUM = 100
#: What the sampling pass costs per million documents in scope, in simulated
#: seconds, on the small fixtures. Sized from one measurement (52 s for one
#: day of about 3 million documents), and **wall time on a real cluster does
#: not follow the document count** - the same cluster did three days, 9.7
#: million documents, in 47 s, and a week never finished - so this rate is
#: only what keeps the fixtures' sampling passes from looking free; the
#: measured cluster's shape is the eval's own assumption
#: (``eseval.measured_cluster_scan_wall``). Nothing predicts a pass's cost
#: from a count: the rule is a deadline (``slow_read``, below), not a
#: prediction.
TEXT_GROUP_SCAN_S_PER_MDOC = 52.0 / 3.0
#: The cap on the read's first request, a count: it only has to answer "does
#: the scope fit one page", so Elasticsearch stops counting just past the
#: sample and the request is cheap on any scope.
TEXT_GROUP_COUNT_CAP = TEXT_GROUP_SAMPLE + 1
#: A second sampling pass (the re-spread, see esquery.read_text_groups) runs
#: only when it would read at least a quarter more documents than the first
#: pass landed; below that the margins already carry the misallocation. The
#: declared cost: up to a fifth of the sample can stay unused rather than
#: paying another full pass over the scope for marginal counts.
TEXT_GROUP_RESPREAD_MIN = 1.25
#: How many sampling passes one group question may make in all - the
#: window pieces (a pass that hits the search limit splits its window in
#: half and the halves are read newest first), their re-spreads, and the
#: timed-out attempts themselves. Past it the read stops and the reply says
#: exactly which newest part of the window its groups describe
#: (``covered``). Each pass reads at most one sample, which is the cap the
#: safety argument rests on; the pieces are the narrower questions a case
#: could already ask one at a time.
TEXT_GROUP_MAX_PASSES = 12
#: How many sampling passes may hit their deadline before the read stops
#: probing. A timed-out width is remembered (per index, for a while) by the
#: bridge, so later questions split past it without paying again.
TEXT_GROUP_MAX_TIMEOUTS = 3
#: A pass over a width the read knows nothing about is waited on for a
#: **probe deadline**, not the site's whole search limit:
#: ``max(60 s, limit / 5)`` (never more than the limit). Learning that a
#: week is slow then costs about two minutes, not two spent limits; the
#: declared cost is that a pass that would have finished between the probe
#: deadline and the limit is split instead - more requests, same answer,
#: less waiting, which is the chosen trade. The full limit is spent only on
#: a pass whose width already finished once in this read, or on the last
#: allowed attempt before the read gives up, so a cluster that is slow at
#: every width still gets one full-length try.
TEXT_GROUP_PROBE_FLOOR_S = 60.0
#: A read stops starting new sampling passes once it has waited this many
#: site search limits in all; what is covered by then is returned with
#: ``covered`` saying so. With one pass possibly in flight at the limit,
#: the longest one group question can wait is (this + 1) limits - 1,200 s
#: at a 300 s site, 480 s at the default 120 s - against about an hour
#: (12 passes x the limit) with no budget.
TEXT_GROUP_READ_BUDGET_LIMITS = 3
#: aggregation names in the strata request (the bridge's own, never Claude's)
STRATA_AGG = "strata"
STRATA_HITS_AGG = "sample"
#: the margin's confidence: 1.96 standard errors, about 95%
_GROUP_Z = 1.96

#: What a group puts where a hidden value or a masked number was: one
#: placeholder for all of them, never a type. A label's type depends on how
#: the value was first labelled (its own field's rule, tier 1 or tier 2 in
#: text), so two different ids in one slot can be <Guid-01> and <Session-02>
#: and a type in the key would split their messages into two groups.
GROUP_PLACEHOLDER = "<*>"
#: every substitute the scrubber writes that is not caught by the digit
#: rule below: labels and destroyed secrets (every pseudonym shape carries a
#: digit, so the digit rule catches those)
_GROUP_HIDDEN = re.compile(r"<[A-Za-z_]+-\d+>|<REDACTED:[A-Z_0-9]+>")
#: Codes that stay readable: a short value right after a code word (HTTP,
#: status, code, error, exit, ...), or a failure HRESULT/NTSTATUS anywhere.
_CODE_WORD = (r"(?:http(?:/\d(?:\.\d)?)?|status(?:[ _]?code)?|(?:error[ _]?)?code|error|err|"
              r"errno|exit(?:[ _]?code)?|hresult|sqlstate|ntstatus|rc)")
_CODE_VALUE = r"(?:-?\d{1,5}|0x[0-9A-Fa-f]{1,8}|[A-Z][A-Z_]{1,15}\d{2,6})"
_GROUP_TOKENS = re.compile(
    r"(?P<code>(?i:\b" + _CODE_WORD + r"\b)\s*[:=]?\s*" + _CODE_VALUE + r"(?![\w]|\.\d))"
    r"|(?P<hex>(?<![\w])0x[89ABCabc][0-9A-Fa-f]{7}(?![\w]))"
    # any other token with a digit in it: numbers, ids, versions, and every
    # pseudonym shape; trailing punctuation is kept
    r"|(?P<num>[^\s<>]*\d[^\s<>]*?(?=[,;:.)\]]*(?:\s|$)))")


def text_group_key(text: str) -> str:
    """A redacted text as its group.

    Every label and destroyed secret becomes :data:`GROUP_PLACEHOLDER`, and
    so does every token carrying a digit - except a **code**: a value of up
    to five digits, a ``0x`` hex value or an upper-case code
    (``AADSTS50076``) right after a code word (``HTTP 429``,
    ``status=503``, ``error code: 0x80070005``), or a failure HRESULT or
    NTSTATUS (``0x8`` / ``0xC`` and seven hex digits) anywhere. Hidden
    values are masked first, so no code is ever a hidden value. Two
    messages that differ only by hidden values, or by numbers that are not
    codes, have one key; messages that differ by a code do not. Applied to
    text that has already been scrubbed; it only ever removes what a page
    shows."""
    t = _GROUP_HIDDEN.sub(GROUP_PLACEHOLDER, text)
    t = _GROUP_TOKENS.sub(lambda m: m.group(0) if m.lastgroup in ("code", "hex")
                          else GROUP_PLACEHOLDER, t)
    return " ".join(t.split())


def text_group_codes(text: str) -> tuple[str, ...]:
    """The codes :func:`text_group_key` keeps readable in ``text``, in order."""
    t = _GROUP_HIDDEN.sub(GROUP_PLACEHOLDER, text)
    return tuple(m.group(0) for m in _GROUP_TOKENS.finditer(t) if m.lastgroup in ("code", "hex"))


def _field_text(hit: Any, field: str) -> str | None:
    """A hit's text in ``field``, or None when it has none."""
    node: Any = hit.get("_source") if isinstance(hit, dict) else None
    for k in field.split("."):
        node = node.get(k) if isinstance(node, dict) else None
    return str(node) if isinstance(node, str) and node.strip() else None


def _stratum_hits(bucket: Any) -> list:
    """The documents a strata bucket carries (its top_hits), or none."""
    inner = bucket.get(STRATA_HITS_AGG) if isinstance(bucket, dict) else None
    hits = inner.get("hits") if isinstance(inner, dict) else None
    rows = hits.get("hits") if isinstance(hits, dict) else None
    return rows if isinstance(rows, list) else []


def group_estimate(strata: list[tuple[int, list[str | None]]], size: int,
                   total: int | None) -> dict:
    """Groups and their counts from a stratified sample.

    ``strata`` is one ``(documents in the slice, texts read from it)`` pair
    per time slice; a text is None for a document that lacks the field.
    A group's count is the sum over slices of its sampled count scaled by
    ``documents / read``, so a slice read whole contributes its true count
    and a slice read in part its share. ``exact`` when every slice was read
    whole. When it is not, every group carries ``margin``: about 95%, the
    **larger of two terms** - a Jeffreys-adjusted binomial with the
    finite-population correction per slice (the noise if what was read in a
    slice stood for the slice; a group seen in every or in no sampled
    document still has one), and a **between-slice scatter term** over the
    partially read slices (successive differences of the group's scaled
    per-slice counts), because the read within a slice is newest-first,
    not random: a group concentrated in a few partially read slices could
    owe most of its estimate to that time structure, and its margin says
    so by being about the size of the swing. A group read only in whole
    slices, or spread evenly, keeps the tight binomial margin. One
    partially read slice alone has no between-slice signal, so its
    newest-first bias stays the declared uncovered miss. ``order_settled``
    says how many leading groups the margins keep apart from the next.
    Counts only, no text but the keys, which are redacted text already.
    """
    per_key: dict[str, list[int]] = {}
    for i, (_n_docs, texts) in enumerate(strata):
        for t in texts:
            if t is None:
                continue
            key = text_group_key(t)
            per_key.setdefault(key, [0] * len(strata))[i] += 1
    sampled = sum(len(texts) for _n, texts in strata)
    with_field_read = sum(1 for _n, texts in strata for t in texts if t is not None)
    exact = all(len(texts) >= n_docs for n_docs, texts in strata)
    #: the partially read slices, in time order: where the newest-first
    #: bias can live, and what the scatter term reads
    partial = [i for i, (n_docs, texts) in enumerate(strata) if texts and len(texts) < n_docs]
    est: dict[str, float] = {}
    var: dict[str, float] = {}
    for key, counts in per_key.items():
        e = v = 0.0
        for (n_docs, texts), c in zip(strata, counts):
            n = len(texts)
            if n == 0:
                continue
            e += c * n_docs / n
            if n < n_docs:
                p = (c + 0.5) / (n + 1)
                v += n_docs * n_docs * (1 - n / n_docs) * p * (1 - p) / n
        if len(partial) >= 2:
            # successive-difference scatter of the group's scaled counts
            # over the partially read slices
            e_part = [counts[i] * strata[i][0] / len(strata[i][1]) for i in partial]
            k = len(e_part)
            v_scatter = k / (2.0 * (k - 1)) * sum((a - b) ** 2
                                                  for a, b in zip(e_part[1:], e_part))
            v = max(v, v_scatter)
        est[key], var[key] = e, v
    ordered = sorted(est, key=lambda k: (-est[k], k))
    shown = ordered[:size]
    margin = {k: math.ceil(_GROUP_Z * math.sqrt(var[k])) for k in ordered}

    def count(k: str) -> int:
        return int(round(est[k]))

    buckets = []
    for k in shown:
        b: dict[str, Any] = {"key": k, "doc_count": count(k), "sampled_count": sum(per_key[k])}
        if not exact:
            b["margin"] = margin[k]
        buckets.append(b)
    # the leading groups whose order the margins support: each kept apart
    # from the group after it (the first unshown one counts as "after"; the
    # last group of all has nothing after it)
    settled = 0
    for a, b_ in zip(ordered, ordered[1:]):
        if est[a] - margin[a] > est[b_] + margin[b_]:
            settled += 1
        else:
            break
    else:
        settled = len(ordered)
    settled = min(settled, len(shown))
    with_field = 0.0
    for n_docs, texts in strata:
        if texts:
            with_field += sum(1 for t in texts if t is not None) * n_docs / len(texts)
    bucketed = sum(n_docs for n_docs, _t in strata)
    agg: dict[str, Any] = {
        "buckets": buckets,
        "sum_other_doc_count": int(round(sum(est[k] for k in ordered[size:]))),
        "sampled": sampled, "with_field": int(round(with_field)),
        "groups": len(ordered), "exact": exact,
        "total": total,
        "coverage": (round(sampled / total, 4) if isinstance(total, int) and total > 0
                     else (1.0 if exact else None)),
        "strata": len(strata),
        "strata_read_whole": sum(1 for n_docs, texts in strata if len(texts) >= n_docs),
        "order_settled": settled,
    }
    if isinstance(total, int) and total > bucketed:
        # documents without the time field fall in no slice and are never read
        agg["unbucketed"] = total - bucketed
    return agg


@dataclass(frozen=True)
class GroupPlan:
    """A ``text_groups`` aggregation: its name, the text field, how many
    groups to return, and which request of the read this plan reads -
    ``strata`` (the sample spread over time slices, under ``STRATA_AGG``),
    ``respread`` (the sample re-spread over where the first pass counted
    the documents, one sibling ``filter`` range per sub-slice) or ``exact``
    (the whole scope as one page of hits)."""

    name: str
    field: str
    size: int
    phase: str = "exact"
    #: strata phase: how many slices were asked for and how many documents
    #: from each; what the reply may carry at most
    strata: int = 0
    per_stratum: int = 0
    #: respread phase: (aggregation name, documents asked) per time range,
    #: in time order; what the reply may carry at most, per range and in all
    ranges: tuple = ()


@dataclass(frozen=True)
class Plan:
    index: str
    aggs: dict[str, AggPlan] = dataclasses.field(default_factory=dict)
    size: int = 0
    groups: GroupPlan | None = None


# ---------------------------------------------------------------------------
# Errors from upstream: a class, never the body
# ---------------------------------------------------------------------------

_STATUS_CLASS = {
    400: "bad_request", 401: "unauthenticated", 403: "forbidden", 404: "not_found",
    408: "timeout", 429: "throttled", 500: "upstream_error", 502: "upstream_unavailable",
    503: "upstream_unavailable", 504: "upstream_unavailable",
}
_KNOWN_ES_TYPES = {
    "parsing_exception", "index_not_found_exception", "search_phase_execution_exception",
    "too_many_buckets_exception", "circuit_breaking_exception", "security_exception",
    "illegal_argument_exception", "query_shard_exception", "resource_not_found_exception",
}


def error_class(raw: dict) -> str | None:
    """A fixed string for an error body, or None when ``raw`` is not an error.

    Kibana's shape is ``{"statusCode", "error", "message"}``; Elasticsearch's
    is ``{"error": {"type", "reason", ...}, "status"}``. Only the status and
    a known exception type survive; the message never does.
    """
    status = raw.get("statusCode", raw.get("status"))
    err = raw.get("error")
    if status is None and err is None:
        return None
    if isinstance(status, int) and 200 <= status < 300 and err is None:
        return None
    klass = _STATUS_CLASS.get(status, "upstream_error") if isinstance(status, int) else "upstream_error"
    es_type = None
    if isinstance(err, dict):
        es_type = err.get("type")
    elif isinstance(raw.get("message"), str):
        m = re.match(r"\[(\w+)\]", raw["message"])
        es_type = m.group(1) if m else None
    if es_type in _KNOWN_ES_TYPES:
        return f"{klass}:{es_type}"
    return klass


# ---------------------------------------------------------------------------
# The session scrubber
# ---------------------------------------------------------------------------


@dataclass
class Scrubbed:
    output: dict
    stats: dict


_SHAPE_BOUND_L = r"(?<![A-Za-z0-9_-])"
_SHAPE_BOUND_R = r"(?![A-Za-z0-9_-])"

#: A job named in free text: the word "job", then a title-case run. This is
#: how status messages reference a job whose name sits in no field of the
#: page ("Job Teams Nightly (<id>) scheduled on ..."), which was the one
#: value the harvest-then-sweep order could never see on a fresh case's
#: first page: harvesting reads fields, and the referenced job's field is on
#: some other document. The run ends at the first word that does not start
#: with a capital or a short number, so "for tenant", "(", "scheduled" and
#: sentence punctuation all end it. A run that is nothing but log vocabulary
#: ("Job Failed") is not a name and is left alone; everything else
#: capitalised after "job" is labelled, which is the readability cost the
#: rule accepts and the README declares.
_JOB_REF = re.compile(
    r"(?<![A-Za-z0-9_-])[Jj]ob[ ]+"
    r"((?:[A-Z][\w'’&-]*)(?:[ ](?:[A-Z][\w'’&-]*|\d{1,4}(?![\w-])))*)"
)

#: One capitalised word after "job" that is the name of a property, not of
#: a job: "Job Name: ...", "Job Type: Full". A short fixed list, like the
#: other readability lists; the structural test beside it (a single word
#: followed by ``:`` or ``=``) catches the keys this list does not name.
_JOB_KEY_WORDS = frozenset({
    "name", "type", "id", "status", "state", "result", "session", "kind", "mode", "level",
    "count", "details", "info", "summary", "progress", "statistics", "settings", "options",
    "schedule", "history", "log", "report", "duration", "priority",
})
_KEY_FOLLOWS = re.compile(r"[ ]{0,2}[:=]")

#: The call of a stack-frame line, from ``at`` to the bracket that closes
#: its parameter list: .NET (generics, nested types, compiler-made names)
#: and Java alike.
_STACK_FRAME_CALL = re.compile(r"^\s*at\s+[A-Za-z_<][\w.`<>\[\],+$|-]*\(.*\)")


class EsScrubber(jsonscrub.JsonScrubber):
    """A case-scoped scrubber for Kibana async-search responses.

    One instance per case. Labels are stable across every response it
    scrubs, so ``<Org-01>`` on the first page is ``<Org-01>`` on the
    fiftieth, and the mapping it accumulates is what ``esquery`` resolves
    labels against on the way out.
    """

    def __init__(self, config: ElasticConfig, *, tier2: str = "classifier",
                 vault: pseudonym.EntityVault | None = None,
                 terms: list[str] | None = None) -> None:
        super().__init__(tier2=tier2, terms=terms)
        if vault is not None:
            self.vault = vault
            self.pipe.vault = vault
        self.config = config
        #: label -> entity type, so a label can be checked against the field
        #: it is used to filter
        self.types: dict[str, str] = {}
        #: Labels this case has actually been **shown**: seeded by the
        #: human, or carried in a page, an aggregation or a tool reply that
        #: went back to Claude. Only these may be used in a query.
        #:
        #: The mapping is not that set and cannot be used as it: applying a
        #: cluster vocabulary mints a label for every name on the estate,
        #: so every low ``<Org-NN>`` exists before a case asks anything. A
        #: guessed label would then resolve to some other customer's name
        #: and the query would run - nobody is unmasked, but the case can
        #: reach and count every customer on the cluster, which it could
        #: not do before the vocabulary existed.
        self.shown: set[str] = set()
        #: Labels the human seeded. The only known values that replace a
        #: *part* of a keep value; see :meth:`_keep_value`.
        self.seeded_labels: set[str] = set()
        #: Keep values this case has been **shown** (normalised: case and
        #: spacing folded), recorded at the same point as :attr:`shown`. A
        #: keep literal containing a learnt name is accepted in a query only
        #: for one of these; see :meth:`keep_literal_shown`.
        self.shown_keep: set[str] = set()
        #: (field, phrase key) of every plain-word phrase this case has
        #: spent, for the per-case ``phrase_budget``. Spent when a query is
        #: about to be sent (:meth:`spend_phrases`), never refunded.
        self.phrases_spent: set[tuple[str, str]] = set()
        #: Measurement switch for es-eval's "before" figure: every known
        #: value matches anywhere in a keep value, as before the keep rule.
        #: Set by nothing in the live path.
        self.keep_parts_swept = False
        # ``readable_words`` and the ``ordinary_words_case_wide`` measurement
        # switch are inherited from JsonScrubber: one shared rule, two ways
        # of deciding which values it covers (the site map here, key
        # classification in an export). See :meth:`readable_in_text`.
        #: label -> the site-map field the readable word came from. The
        #: field is a decision, not data, so it can be reported where the
        #: word itself cannot: it is what tells an operator *which* name
        #: to go and look at before seeding it.
        self.readable_fields: dict[str, str] = {}
        self._learnable_patterns = {r.pattern for r in config.learnable_rules}
        self._learnable_types = {r.type for r in config.learnable_rules}
        self.dropped: dict[str, int] = {}
        self.responses = 0
        self.refusals: dict[str, int] = {}
        self._shape_rx = [
            (r, re.compile(_SHAPE_BOUND_L + r"(?:" + r.shape.pattern + r")" + _SHAPE_BOUND_R))
            for r in config.shaped_rules
        ]
        #: the job-reference rule fires only at a site whose map declares job
        #: names identifiers; without that declaration a job name is not
        #: sensitive and the word "job" in text means nothing special
        self._job_rule = next((r for r in config.fields
                               if r.kind == "identifier" and r.type == "JOB_NAME"), None)
        #: the fields read as a vocabulary, when each cluster's was last
        #: read, and the last read's counts (values per field, skipped by
        #: reason): counts only, for the log and the site's view of its caps
        self._vocab_rules = list(config.vocabulary_rules)
        #: cluster -> (when applied, the per-field covers applied)
        self._vocabulary_at: dict[str, tuple] = {}
        self.vocabulary_counts: dict[str, int] = {}
        self.vocabulary_covers: dict[str, tuple[float, float]] = {}
        self.vocabulary_skipped: dict[str, int] = {}
        #: field -> how many of its names the site map lists as readable
        #: (``vocabulary.readable``): counts, for the report a person reads
        self.vocabulary_site_words: dict[str, int] = {}
        #: fields the build counted and did not read, field -> distinct
        #: count. Their values stay readable in message text.
        self.vocabulary_over_cap: dict[str, int] = {}
        self._meta = {k: _parse_rule(k, v, "meta") for k, v in META_RULES.items()}
        for t in self.terms:
            if not (t.endswith("*") and len(t) > 2):
                self.seed(t, "ORG_NAME")

    # -- labels ------------------------------------------------------------

    def readable_in_text(self, rule: FieldRule, value: str) -> bool:
        """Whether this value keeps its label in its own field but stays an
        ordinary word everywhere else.

        The vocabulary already declares these words readable: a one-word
        name on :data:`ORDINARY_NAME_WORDS`, a log word, a stopword, a
        value with no letters (:meth:`vocabulary_skip`). Harvesting a page
        used to override that declaration by the back door - a job called
        ``Backup`` seen in its own field was indexed for the case-wide
        sweep, and from then on *every* message in the case lost the word
        ("Backup window opened" -> "<Job-12> window opened"). About 7 in
        100 common job names are ordinary words, so it happened on the
        first pages, and which pages came first decided what a later page
        said.

        Only for a field the vocabulary could learn: a value seeded by the
        human ("the case is about Backup") is a deliberate instruction to
        hide the word, and its rule is not one of these.
        """
        return (rule.pattern in self._learnable_patterns
                and not self.ordinary_words_case_wide
                and bool(self.skip_reason(value)))

    def label_for(self, rule: FieldRule, value: str, *, parts: bool = True) -> str:
        """The stable label for a value seen under an identifier rule."""
        n = jsonscrub._norm(value)
        if n in self.known:
            return self.known[n]
        if rule.shape is None and self.readable_in_text(rule, value):
            # Labelled in its own field, and findable by that label, but
            # never indexed for the case-wide sweep. The document that owns
            # it still hides it in its own text (_local_sweep).
            label = self._label(rule.type, value, index=False)
            self.types.setdefault(label, pseudonym._canonical_type(rule.type, value))
            self.readable_words[label] = value
            self.readable_fields.setdefault(label, rule.pattern)
            return label
        if rule.shape is not None:
            m = rule.shape.fullmatch(value.strip())
            if m is not None:
                while True:
                    ordinal = self.vault.ordinal_for(f"_SHAPE:{rule.type}", n)
                    label = rule.label.format(n=ordinal, **m.groupdict())
                    if label not in self.mapping:
                        break
                    # an ordinal already used by a restored session: bump
                    self.vault._next_ordinal(f"_SHAPE:{rule.type}")
                    self.vault.entries.pop(pseudonym._digest(self.vault.key, f"_SHAPE:{rule.type}", n))
                self._remember(value, label, rule.type)
                self.types[label] = rule.type
                return label
        label = self._label(rule.type, value)
        self.types.setdefault(label, pseudonym._canonical_type(rule.type, value))
        if parts:
            self._register_parts(pseudonym._canonical_type(rule.type, value), value, label)
        return label

    def seed(self, value: str, etype: str = "ORG_NAME") -> str:
        """Register a value the human typed locally ("the case is about X").

        Returns its label. This is how a case starts: the real name never
        goes to Claude, the label does.
        """
        rule = FieldRule("<seed>", "identifier", etype)
        for r in self.config.fields:
            if r.kind == "identifier" and r.type == etype and r.shape is not None:
                rule = r
                break
        label = self.label_for(rule, value)
        # a seeded value matches anywhere in a keep value; a learnt one only
        # as the whole value (see _keep_value)
        self.seeded_labels.add(label)
        # the human is given this label to hand to Claude, so it counts as
        # shown: it is the one label a case starts with
        self.shown.add(label)
        return label

    def _remember(self, value: str, label: str, etype: str, *, index: bool = True,
                  force: bool = False) -> None:
        super()._remember(value, label, etype, index=index, force=force)
        self.types.setdefault(label, etype)

    def resolve_label(self, label: str) -> tuple[str, str] | None:
        """(value, type) for a label this session minted, else None.

        Unmasking an answer for the human. **A query must not use this**:
        see :meth:`shown_label`.
        """
        if label in self.mapping:
            return self.mapping[label], self.types.get(label, "")
        return None

    def shown_label(self, label: str) -> tuple[str, str] | None:
        """(value, type) for a label this case was **shown**, else None.

        What a query may resolve. A label that exists but has not been
        shown is indistinguishable here from one that was never issued -
        both are None, so both refuse the same way and a refusal never
        tells a live guess from a dead one.
        """
        return self.resolve_label(label) if label in self.shown else None

    #: A label embedded in text, for the ``<Type-NN>`` spelling and for a
    #: site map's shaped one (``ctr-amer-s01``, hyphens and all). A whole
    #: string that is a label is matched directly, so this only has to
    #: find the ones inside a message.
    _LABEL_SHAPES = re.compile(r"<[^<>\s\"]{1,80}>|(?<![\w.-])[A-Za-z0-9][\w.-]*-s\d+")

    def spend_phrases(self, phrases: Any) -> None:
        """Charge a compiled query's new phrases to the case. Called once
        the query has passed every check and is about to be sent; not
        refunded if the request then fails or the page is withheld, since
        whether a page is withheld can depend on what the phrase matched."""
        self.phrases_spent.update(phrases)

    def phrase_report(self) -> dict:
        """Counts only, never a phrase: for the decision log, es-smoke and
        es_schema."""
        budget = self.config.phrase_budget
        used = len(self.phrases_spent)
        return {"phrases_used": used, "phrase_budget": budget or None,
                "phrases_left": max(0, budget - used) if budget else None}

    def keep_literal_shown(self, text: str) -> bool:
        """Whether a keep literal that contains a known value may still be
        used: this case was shown exactly that keep value (case and outer
        spaces ignored), the value is not itself a known value, and nothing
        in it is seeded. The caller refuses otherwise, with the same words
        as for a value never shown."""
        n = jsonscrub._norm(text)
        if n not in self.shown_keep or n in self.known:
            return False
        return all(self.known[v] not in self.seeded_labels for _, _, v in self._find_known(text))

    def mark_shown(self, output: Any) -> None:
        """Mark every label - and every keep value - carried by something
        Claude is about to see.

        One pass over the finished output rather than a hook in each
        rewrite path, so a label cannot reach Claude by a route that
        forgot to mark it: whatever is in the output is shown. Bucket keys
        and identifier leaves are whole strings; a message carries labels
        inside it. Runs on the still-marked output, so a keep value
        (:class:`_KeepStr`: a keep leaf, a keep bucket key, ``_index``) is
        recorded as one this case may now use as a literal.
        """
        def walk(node: Any) -> None:
            if isinstance(node, str):
                if isinstance(node, _KeepStr):
                    self.shown_keep.add(jsonscrub._norm(node))
                if not self.mapping:
                    return
                if node in self.mapping:
                    self.shown.add(node)
                    return
                for cand in self._LABEL_SHAPES.findall(node):
                    if cand in self.mapping:
                        self.shown.add(cand)
            elif isinstance(node, dict):
                for k, v in node.items():
                    walk(k)
                    walk(v)
            elif isinstance(node, (list, tuple)):
                for v in node:
                    walk(v)

        walk(output)

    # -- text -------------------------------------------------------------

    def _scrub_text(self, text: str, *, shaped_only: bool = False) -> str:
        # Site shapes first, so a server name inside a message gets the same
        # region-keeping label it gets as a field value.
        for rule, rx in self._shape_rx:
            for m in rx.finditer(text):
                self.label_for(rule, m.group(0))
        if self._job_rule is not None:
            for m in _JOB_REF.finditer(text):
                words = m.group(1).split()
                if all(pipeline.is_log_word(w) for w in words):
                    continue  # "job Failed", "Job Running": an outcome, not a name
                if len(words) == 1 and (
                        words[0].casefold() in _JOB_KEY_WORDS
                        or _KEY_FOLLOWS.match(text, m.end())
                        or self.vocabulary_skip(words[0]) is not None):
                    # "Job Name: ...", "Job Type=Full", "Job Id 12": the word
                    # is a key or an ordinary word. Labelled, it became a
                    # known value and the case hid "name" and "type" in
                    # every message that followed. A job with a one-word
                    # name is hidden by the vocabulary, which reads the
                    # job field itself.
                    continue
                self.label_for(self._job_rule, m.group(1))
        return super()._scrub_text(text, shaped_only=shaped_only)

    def _detect(self, line: str, shaped_only: bool) -> tuple[list, bool]:
        """Tier 2 claims nothing inside the call of a stack-frame line.

        ``at Ns.Class.Method(Type name, Type name)`` is code: a namespace,
        a class, a method, and a parameter list of types and parameter
        names. The classifier took ``CancellationToken`` there for an
        organisation, and the case then hid the word in every frame of
        every later message. Tier 1 is not touched (a site profile still
        hides a vendor namespace), and neither is what follows the call
        (``in <path>:line N``)."""
        found, degraded = super()._detect(line, shaped_only)
        m = _STACK_FRAME_CALL.match(line)
        if m is not None:
            end = m.end()
            found = [s for s in found if not (s.tier == "tier2" and s.end <= end)]
        return found, degraded

    def _text_name_stays_local(self, etype: str, value: str) -> bool:
        """A name a text tier found (a profile entry, the classifier) that
        the vocabulary's own readability rules would not learn - a short
        word, a stopword, an ordinary word, a log word - is masked where it
        was found and never becomes a known value. One "IS" inside a
        display name must not hide the word "is" in every later message."""
        return etype in {"ORG_NAME", "PERSON_NAME"} and self.vocabulary_skip(value) is not None

    # -- the name vocabulary ------------------------------------------------
    #
    # A customer name in free text with nothing that marks it as one ("Tenant
    # Thornbury Estates exceeded its quota", "Harbour Nightly finished") has
    # no shape a rule could read. For a tenant that would not matter much -
    # a message that names a tenant almost always carries the tenant fields
    # on the same document, so harvesting the page covers it - but about
    # three in four messages that name a *job* carry no job field at all.
    # Job names are what the vocabulary is really for.
    #
    # The names come from the cluster, read once per cluster when the bridge
    # signs in (VocabularyBuild), saved (VocabularyIndex) and topped up every
    # VOCABULARY_REFRESH_S. A case does not read anything: it applies what
    # the index already holds, which is local and costs no request. Every
    # value becomes a known value under its field's own rule, so it gets the
    # label it gets as a field value, and the sweep then labels the whole
    # name wherever it appears. The names never reach Claude, and the log
    # holds counts only.

    def apply_vocabulary(self, cluster: str, vocab: "ClusterVocabulary",
                         now: float | None = None,
                         over_cap: dict[str, int] | None = None) -> dict[str, int]:
        """Make every name the index holds for ``cluster`` a known value.

        Local work only: the read happened once, for the whole bridge. The
        skip rules below decide what is safe to register.

        ``over_cap`` names the fields the build counted and did not read,
        with their counts, so this case's own report can say which fields
        stay readable in message text and why.
        """
        self.vocabulary_over_cap = dict(over_cap or {})
        return self._learn_vocabulary(cluster, vocab.fields, now=now, covers=vocab.covers)

    def vocabulary_applied(self, cluster: str) -> bool:
        return not self._vocab_rules or cluster in self._vocabulary_at

    @staticmethod
    def vocabulary_skip(value: str) -> str | None:
        """Why a value is not made vocabulary, or None. The reasons are the
        readability rules: a value matched as a word in every message must
        not be one that ordinary text, a log level or an outcome uses."""
        v = value.strip()
        if not v:
            return "empty"
        words = v.split()
        if all(pipeline.is_log_word(w) for w in words):
            return "log_word"
        if jsonscrub._norm(v) in jsonscrub._STOPWORDS:
            return "stopword"
        if not any(c.isalpha() for c in v):
            return "no_letters"
        if len(words) == 1:
            if len(v) < 4:
                return "short"
            if v.upper() in HTTP_METHOD_WORDS:
                return "http_method"
            if v.casefold().strip(".,;:()") in ORDINARY_NAME_WORDS:
                return "ordinary_word"
        return None

    def skip_reason(self, value: str) -> str | None:
        """:meth:`vocabulary_skip`, then the site's own list: a name that is
        whole one of ``vocabulary.readable`` is ``site_word``. The fixed
        rules answer first, so their counts do not move when a site lists a
        word they already cover. Whole value only, never a part of one, and
        only for a name learnt or harvested: a value the human seeds is
        hidden whatever the list says (:meth:`readable_in_text`)."""
        why = self.vocabulary_skip(value)
        if why is None and jsonscrub._norm(value) in self.config.vocabulary_readable:
            return "site_word"
        return why

    def _learn_vocabulary(self, cluster: str, values: dict[str, list[str]],
                          now: float | None = None,
                          covers: dict[str, tuple[float, float]] | None = None
                          ) -> dict[str, int]:
        """Make every name a build returned a known value. Called by
        :meth:`apply_vocabulary`, never from a transport.

        A field the index holds that the map no longer reads (taken out of
        ``vocabulary.fields``, or counted over the cap) is applied too, under
        its own identifier rule, as long as the map still has one: hiding a
        name already read is the safe direction, and the report says the
        field is ``frozen`` so nobody takes it for protection that grows.
        A field with no identifier rule left in the map is skipped."""
        counts: dict[str, int] = {}
        skipped: dict[str, int] = {}
        site_words: dict[str, int] = {}
        learnt: list[tuple[FieldRule, str]] = []
        rules = list(self._vocab_rules)
        reading = {r.pattern for r in rules}
        for f in values:
            r = self.config.rule(f) if f not in reading else None
            if r is not None and r.kind == "identifier" and not r.is_glob \
                    and r.shape is None and r.type not in NO_VOCABULARY_TYPES:
                rules.append(r)
        for rule in rules:
            got = values.get(rule.pattern, [])
            counts[rule.pattern] = len(got)
            for key in got:
                why = self.skip_reason(key) if isinstance(key, str) else "empty"
                if why:
                    skipped[why] = skipped.get(why, 0) + 1
                    if why == "site_word":
                        site_words[rule.pattern] = site_words.get(rule.pattern, 0) + 1
                else:
                    learnt.append((rule, key))
        for rule, key in learnt:
            # "Archive AG" is vocabulary, but its core "Archive" would be
            # registered on its own and hide the word everywhere: the core is
            # held to the same readability rules as a name
            core = jsonscrub._LEGAL_SUFFIX.sub("", key.strip())
            self.label_for(rule, key, parts=core == key.strip() or not self.skip_reason(core))
        at = time.monotonic() if now is None else now
        self.vocabulary_covers = dict(covers or {})
        self._vocabulary_at[cluster] = (at, dict(self.vocabulary_covers))
        self.vocabulary_counts, self.vocabulary_skipped = counts, skipped
        self.vocabulary_site_words = site_words
        return counts

    def vocabulary_report(self) -> dict:
        """Counts only: per field, values returned against the cap, plus the
        field names a vocabulary could hold that this case does not know -
        left out by the map (``omitted``) or too wide to read
        (``over_cap``, with the count that decided it)."""
        cap = self.config.vocabulary_max
        over_cap = dict(self.vocabulary_over_cap)
        reading = {r.pattern for r in self._vocab_rules} - set(over_cap)
        covers = dict(self.vocabulary_covers)
        return {"fields": {f: n for f, n in self.vocabulary_counts.items() if f in reading},
                "max": cap,
                "near_cap": sorted(f for f, n in self.vocabulary_counts.items()
                                   if n >= VOCABULARY_NEAR_CAP * cap and f in reading),
                "skipped": dict(self.vocabulary_skipped),
                "over_cap": over_cap,
                # each field's own range, and the fields applied from a
                # cover that no longer grows (left out of the map's list or
                # over the cap after being read): names kept, protection
                # reaching only as far as the range says
                "covers": {f: [_iso(a), _iso(b)] for f, (a, b) in covers.items()},
                "frozen": {f: [_iso(a), _iso(b)] for f, (a, b) in covers.items()
                           if f not in reading},
                "omitted": list(self.config.vocabulary_omitted)}

    # -- the response ------------------------------------------------------

    def scrub_response(self, raw: Any, plan: Plan, *, mark: bool = True) -> Scrubbed:
        """Scrub one Kibana async-search (or raw Elasticsearch) response.

        Raises :class:`Refused` rather than returning anything partial.

        ``mark=False`` scrubs and leak-checks exactly as always but does not
        mark what the output carries as shown, and leaves keep values marked
        for a later :meth:`finish`: a piece of a time-pieced read whose keys
        are merged before anything reaches Claude, so a key that does not
        make the merged answer is never made usable.
        """
        t0 = time.time()
        self.responses += 1
        try:
            return self._scrub_response(raw, plan, t0, mark=mark)
        except Refused as e:
            self.refusals[e.code] = self.refusals.get(e.code, 0) + 1
            if e.code == "bad_index":
                # which index names were refused, as shapes with hit counts,
                # for the decision log and the human surfaces only - never
                # for anything a model receives
                e.detail = {"index_shapes": _index_shape_counts(raw, self.config.index_allowed)}
            raise

    def _refuse(self, code: str, message: str) -> Refused:
        return Refused(code, message)

    def finish(self, out: Any) -> Any:
        """The last step of :meth:`scrub_response` for an output built from
        pieces scrubbed with ``mark=False``: leak-checked again as a whole,
        then every label and keep value it carries marked shown, and the
        keep marks removed. Refuses ``leak`` as a page would."""
        if self.leak_check(out):
            raise self._refuse("leak", "response withheld: a known value survived redaction")
        self.mark_shown(out)
        return self._unmark(out)

    def _scrub_response(self, raw: Any, plan: Plan, t0: float, *,
                        mark: bool = True) -> Scrubbed:
        if not isinstance(raw, dict):
            raise self._refuse("malformed", "response withheld: not a JSON object")
        klass = error_class(raw)
        if klass is not None:
            raise self._refuse("upstream_error", f"upstream error: {klass}")
        if raw.get("isRunning") is True:
            raise self._refuse("incomplete", f"response withheld: search still running; {INCOMPLETE_HINT}")
        if raw.get("isPartial") is True:
            raise self._refuse("incomplete", "response withheld: partial results (shards failed or "
                                             f"timed out); {INCOMPLETE_HINT}")
        body = raw.get("rawResponse", raw)
        if not isinstance(body, dict) or "hits" not in body:
            raise self._refuse("malformed", "response withheld: no hits section")
        if body.get("timed_out") is True:
            raise self._refuse("incomplete", f"response withheld: search timed out; {INCOMPLETE_HINT}")
        degraded_before = self.degraded
        dropped_before = sum(self.dropped.values())

        # Pass 1: harvest every identifier value in the page, so a tenant
        # named in hit 40 is labelled when it shows up in hit 3's message.
        hits = body["hits"]
        rows = hits.get("hits") if isinstance(hits, dict) else None
        if not isinstance(rows, list):
            raise self._refuse("malformed", "response withheld: hits.hits is not a list")
        # a text_groups read scrubs its whole sample as one page; only the
        # groups leave (see _text_groups)
        cap = TEXT_GROUP_SAMPLE if plan.groups is not None else self.config.max_hits
        if len(rows) > cap:
            raise self._refuse("size_cap", "response withheld: more hits than the cap allows")
        aggs = body.get("aggregations", {})
        if plan.groups is not None and plan.groups.phase == "strata":
            # before anything is harvested: the slices and the documents in
            # them are capped as a page is, per slice and in all
            self._check_strata(aggs, plan.groups, len(rows))
        elif plan.groups is not None and plan.groups.phase == "respread":
            self._check_respread(aggs, plan.groups, len(rows))
        for h in rows:
            self._harvest_hit(h)
        if aggs:
            if not isinstance(aggs, dict):
                raise self._refuse("malformed", "response withheld: aggregations is not an object")
            self._harvest_aggs(aggs, plan.aggs)
        elif plan.aggs and not self._no_index_reply(body, rows, plan):
            # counts only, so a person can tell which reply this was
            shards = body.get("_shards")
            n = shards.get("total") if isinstance(shards, dict) else None
            total = self._total(hits.get("total")) or {}
            raise self._refuse("malformed", "response withheld: planned aggregations missing "
                                            f"(shards {_count(n)}, hits {_count(total.get('value'))})")

        # Pass 2: rewrite.
        out: dict[str, Any] = {}
        out["hits"] = {
            "total": self._total(hits.get("total")),
            "hits": [self._rewrite_hit(h) for h in rows],
        }
        if aggs:
            out["aggregations"] = self._rewrite_aggs(aggs, plan.aggs)

        # Pass 3: sweep with everything learnt during pass 2, then the leak
        # check, the same order as the file scrubber.
        out = self._sweep(out)
        if self.degraded > degraded_before:
            raise self._refuse("degraded", "response withheld: redaction degraded")
        leaks = self.leak_check(out)
        if leaks:
            raise self._refuse("leak", "response withheld: a known value survived redaction")
        if plan.groups is not None:
            # every sampled hit went through the three passes and the leak
            # check above, exactly as a page does; what leaves is only the
            # groups, built from that redacted text, checked again
            out = self._text_groups(out, plan.groups)
            if self.leak_check(out):
                raise self._refuse("leak", "response withheld: a known value survived redaction")
        # This page is about to go to Claude, so every label in it - and
        # every keep value - is one the case may use from now on. After the
        # leak check: a page that is refused was never shown and teaches no
        # label. Before _unmark, which is what tells a keep value apart.
        if mark:
            self.mark_shown(out)
            out = self._unmark(out)
        stats = {
            "hits": len(rows),
            "mapped_values": len(self.mapping),
            "dropped_fields": sum(self.dropped.values()) - dropped_before,
            "secrets_destroyed": self.secrets_destroyed,
            "seconds": round(time.time() - t0, 3),
        }
        return Scrubbed(out, stats)

    def _check_strata(self, aggs: Any, g: GroupPlan, top_rows: int) -> None:
        """A strata reply carries at most the slices asked for, at most
        ``per_stratum`` documents in each and at most the sample in all;
        anything wider is withheld before a document of it is read."""
        node = aggs.get(STRATA_AGG) if isinstance(aggs, dict) else None
        buckets = node.get("buckets") if isinstance(node, dict) else None
        if not isinstance(buckets, list):
            raise self._refuse("malformed", "response withheld: the strata are missing")
        if len(buckets) > g.strata:
            raise self._refuse("size_cap", "response withheld: more time slices than asked for")
        read = top_rows
        for b in buckets:
            hits = _stratum_hits(b)
            if len(hits) > g.per_stratum:
                raise self._refuse("size_cap", "response withheld: more hits in a time slice "
                                               "than asked for")
            read += len(hits)
        if read > TEXT_GROUP_SAMPLE:
            raise self._refuse("size_cap", "response withheld: more hits than the cap allows")

    def _check_respread(self, aggs: Any, g: GroupPlan, top_rows: int) -> None:
        """A respread reply carries every range it was asked for, at most
        the documents each was asked for and at most the sample in all,
        like a strata reply; anything wider is withheld before a document
        of it is read."""
        if not isinstance(aggs, dict):
            raise self._refuse("malformed", "response withheld: the sample's ranges are missing")
        read = top_rows
        for name, size in g.ranges:
            b = aggs.get(name)
            if not isinstance(b, dict):
                raise self._refuse("malformed", "response withheld: a range of the sample "
                                                "is missing")
            hits = _stratum_hits(b)
            if len(hits) > size:
                raise self._refuse("size_cap", "response withheld: more hits in a time range "
                                               "than asked for")
            read += len(hits)
        if read > TEXT_GROUP_SAMPLE:
            raise self._refuse("size_cap", "response withheld: more hits than the cap allows")

    def _text_groups(self, out: dict, g: GroupPlan) -> dict:
        """The scrubbed sample, as groups of its redacted text.

        Keyed by :func:`text_group_key`, so no group text carries a label
        and none is split by a hidden value; ordered by count, then by the
        key. The hits themselves are dropped: Claude sees the groups, the
        scope's total and the sample size, and no label from the sample is
        marked shown, because none of them leaves.

        Counts are **estimated from the sample per time slice**: a group's
        count in a slice is scaled by that slice's documents over its
        documents read (:func:`group_estimate`). A slice read whole
        contributes exactly; a read in which every slice was read whole is
        ``exact``. The exact phase is one slice, the whole scope.
        """
        total = out["hits"]["total"]
        total_n = total.get("value") if isinstance(total, dict) else None
        strata: list[tuple[int, list[str | None]]] = []
        slices: list[tuple[Any, int]] = []
        if g.phase == "strata":
            for b in out["aggregations"][STRATA_AGG]["buckets"]:
                hits = _stratum_hits(b)
                n = b.get("doc_count")
                n = n if isinstance(n, int) else len(hits)
                strata.append((n, [_field_text(h, g.field) for h in hits]))
                slices.append((b.get("key"), n))
        elif g.phase == "respread":
            for name, _size in g.ranges:
                b = out["aggregations"][name]
                hits = _stratum_hits(b)
                n = b.get("doc_count")
                strata.append((n if isinstance(n, int) else len(hits),
                               [_field_text(h, g.field) for h in hits]))
        else:
            rows = out["hits"]["hits"]
            n = total_n if isinstance(total_n, int) and total_n >= len(rows) else len(rows)
            strata.append((n, [_field_text(h, g.field) for h in rows]))
        agg = group_estimate(strata, g.size, total_n)
        agg["sample_cap"] = TEXT_GROUP_SAMPLE
        if g.phase == "strata":
            # the slices' starts and document counts, for the read's own
            # re-spread decision only: esquery.read_text_groups pops it
            # before anything leaves the bridge
            agg["_slices"] = slices
        # the pass's strata with each text already reduced to its group key
        # (idempotent, so no label or number survives into it): what lets
        # read_text_groups combine several window pieces into one estimate.
        # Popped there before anything leaves the bridge; being keyed is
        # what keeps mark_shown and the leak check seeing only group text.
        agg["_strata"] = [(n_docs, [None if t is None else text_group_key(t) for t in texts])
                          for n_docs, texts in strata]
        return {"hits": {"total": total, "hits": []}, "aggregations": {g.name: agg}}

    def _no_index_reply(self, body: dict, rows: list, plan: Any) -> bool:
        """Whether a reply without its aggregations is Elasticsearch's answer
        for a pattern that matched no index: zero shards, zero hits, no
        rows, and then no ``aggregations`` block at all. That is an empty
        result, not a broken one, and it is answered as a zero. Anything
        else without the planned aggregations stays ``malformed``; so does
        a group read, whose reply is built from its aggregations."""
        if plan.groups is not None or rows:
            return False
        shards = body.get("_shards")
        if not isinstance(shards, dict):
            return False
        if any(type(shards.get(k)) is not int or shards.get(k) != 0
               for k in ("total", "successful", "failed")):
            return False
        total = self._total(body["hits"].get("total"))
        return isinstance(total, dict) and type(total.get("value")) is int \
            and total["value"] == 0 and total.get("relation") == "eq"

    @staticmethod
    def _total(total: Any) -> Any:
        if isinstance(total, dict):
            return {"value": total.get("value"), "relation": total.get("relation", "eq")}
        if isinstance(total, int):
            return {"value": total, "relation": "eq"}
        return None

    # -- hits --------------------------------------------------------------

    def _leaves(self, node: Any, prefix: str = ""):
        """(dotted path, scalar-or-list) pairs; lists of scalars stay whole."""
        if isinstance(node, dict):
            for k, v in node.items():
                path = f"{prefix}.{k}" if prefix else str(k)
                if isinstance(v, dict):
                    yield from self._leaves(v, path)
                elif isinstance(v, list) and any(isinstance(x, dict) for x in v):
                    for i, x in enumerate(v):
                        yield from self._leaves(x, path) if isinstance(x, dict) else ((path, x),)
                else:
                    yield path, v

    def _rule_for(self, path: str) -> FieldRule | None:
        if path in self._meta:
            return self._meta[path]
        return self.config.rule(path)

    def _harvest_hit(self, hit: Any) -> None:
        if not isinstance(hit, dict):
            raise self._refuse("malformed", "response withheld: a hit is not an object")
        idx = hit.get("_index")
        if not isinstance(idx, str) or not self.config.index_allowed(idx):
            raise self._refuse("bad_index", "response withheld: a hit came from an index "
                                            "outside the allowlist")
        if "_id" in hit and hit["_id"] is not None:
            self.label_for(self._meta["_id"], str(hit["_id"]))
        for section in ("_source", "fields"):
            src = hit.get(section)
            if src is None:
                continue
            if not isinstance(src, dict):
                raise self._refuse("malformed", f"response withheld: {section} is not an object")
            for path, value in self._leaves(src):
                rule = self._rule_for(path)
                if rule is None or rule.kind != "identifier":
                    continue
                for v in (value if isinstance(value, list) else [value]):
                    if self._mappable(v):
                        self.label_for(rule, str(v))

    @contextlib.contextmanager
    def _local_sweep(self, hit: Any):
        """Hide this document's own ordinary-word names in *this* document's
        text, and nowhere else.

        A document whose job field says ``Backup`` and whose message says
        "Backup finished" is naming the job twice; hiding one and not the
        other would be pointless. On any other document the same word is
        ordinary English and stays. The index entry lives for the length
        of one hit, which is what makes a page scrub the same whatever
        pages came before it.
        """
        local: list[str] = []
        if self.readable_words and isinstance(hit, dict):
            for section in ("_source", "fields"):
                if not isinstance(hit.get(section), dict):
                    continue
                for path, value in self._leaves(hit[section]):
                    rule = self._rule_for(path)
                    if rule is None or rule.kind != "identifier" or not isinstance(value, str):
                        continue
                    n = jsonscrub._norm(value)
                    if self.known.get(n) in self.readable_words and n not in local:
                        local.append(n)
        for n in local:
            self._index_value(n)
        try:
            yield
        finally:
            for n in local:
                self._unindex_value(n)

    def _rewrite_hit(self, hit: dict) -> dict:
        with self._local_sweep(hit):
            return self._rewrite_hit_inner(hit)

    def _rewrite_hit_inner(self, hit: dict) -> dict:
        out: dict[str, Any] = {"_index": _keep_mark(hit["_index"])}
        if "_id" in hit and hit["_id"] is not None:
            out["_id"] = self.label_for(self._meta["_id"], str(hit["_id"]))
        if "_score" in hit:
            out["_score"] = hit["_score"]
        for section in ("_source", "fields"):
            if isinstance(hit.get(section), dict):
                out[section] = self._rewrite_doc(hit[section], "")
        for k in hit:
            if k not in {"_index", "_id", "_score", "_source", "fields", "sort", "_type",
                         "_ignored", "_version", "_seq_no", "_primary_term"}:
                # highlight, inner_hits, matched_queries, anything new: not
                # planned, not shown
                self._drop(f"<hit>.{k}")
        return out

    def _drop(self, path: str) -> None:
        self.dropped[path] = self.dropped.get(path, 0) + 1

    def _rewrite_doc(self, node: dict, prefix: str) -> dict:
        out: dict[str, Any] = {}
        for k, v in node.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, dict):
                sub = self._rewrite_doc(v, path)
                if sub:
                    out[k] = sub
                continue
            if isinstance(v, list) and any(isinstance(x, dict) for x in v):
                subs = [self._rewrite_doc(x, path) if isinstance(x, dict)
                        else self._rewrite_leaf(path, x) for x in v]
                subs = [s for s in subs if s is not _DROP]
                if subs:
                    out[k] = subs
                continue
            leaf = self._rewrite_leaf(path, v)
            if leaf is not _DROP:
                out[k] = leaf
        return out

    def _rewrite_leaf(self, path: str, value: Any) -> Any:
        rule = self._rule_for(path)
        if rule is None:
            self._drop(path)
            return _DROP
        if isinstance(value, list):
            items = [self._rewrite_leaf(path, x) for x in value]
            return [x for x in items if x is not _DROP]
        if value is None or isinstance(value, bool):
            return value
        if rule.kind == "identifier":
            if not self._mappable(value):
                return value
            return self.label_for(rule, str(value))
        if rule.kind == "text":
            if not isinstance(value, str):
                return value
            if len(value) > self.config.max_text_chars:
                value = value[: self.config.max_text_chars] + " [truncated]"
            return self._scrub_text(value)
        return self._keep_value(value)

    def _keep_value(self, value: Any) -> Any:
        """A keep-field value, with tier 1 run over it.

        "Keep" means the site declared the field non-sensitive, but a real
        level field held a SharePoint personal-site URL among its info/warn
        spellings, and a keep value reaches Claude both in hits and as a
        bucket key. So every string keep value gets tier 1 (never tier 2),
        and a match is replaced the way it would be in a message. Numbers,
        booleans and time-shaped strings are returned untouched (nothing
        sensitive fits in ``_TIME_SHAPED``, and every hit carries a
        timestamp, so skipping them is most of the cost).

        **Known values are matched narrowly here.** A name learnt from the
        vocabulary or harvested off a page replaces a keep value only when
        it *is* the value (ignoring case and outer spaces), never a part of
        a longer one: with ~10k vocabulary names in the sweep, a job called
        Harborsync turned ``logs-agent.harborsync_events-prod`` into
        ``logs-agent.<Job-03>_events-prod`` in the index, dataset and
        namespace, and Claude could no longer filter by the dataset. A
        value the human **seeded** still matches anywhere, as does anything
        tier 1 recognises by shape. Declared cost: a customer name inside a
        longer keep value (an index named after a customer) is readable.

        The result is marked (:class:`_KeepStr`) so the pass-3 sweep and
        the leak check apply the same rule; :meth:`_unmark` drops the mark.
        """
        if not isinstance(value, str) or _TIME_SHAPED.fullmatch(value):
            return value
        if len(value) > self.config.max_text_chars:
            value = value[: self.config.max_text_chars] + " [truncated]"
        whole = self._keep_whole(value)
        if whole is not None:
            return whole
        self._known_only = self._keep_only()
        try:
            out = self._scrub_text(value, shaped_only=True)
        finally:
            self._known_only = None
        return out if out in self.mapping else _keep_mark(out)

    def _keep_only(self) -> set[str] | None:
        """The labels allowed to match inside a keep value: the seeded ones."""
        return None if self.keep_parts_swept else self.seeded_labels

    def _keep_whole(self, value: str) -> str | None:
        """The label for a keep value that is wholly a known value, else None."""
        n = jsonscrub._norm(value)
        if n in self.known and n not in jsonscrub._STOPWORDS \
                and self.known[n] not in self.readable_words:
            return self.known[n]
        return None

    @classmethod
    def _unmark(cls, node: Any) -> Any:
        if isinstance(node, _KeepStr):
            return str.__str__(node)
        if isinstance(node, dict):
            return {k: cls._unmark(v) for k, v in node.items()}
        if isinstance(node, list):
            return [cls._unmark(v) for v in node]
        return node

    def leak_check(self, out: Any) -> list[str]:
        """As the file scrubber's, with a keep value checked by the keep
        rule: a learnt value inside a longer keep value is readable by
        declaration, not a leak; a seeded one is."""
        leaked: set[str] = set()

        def walk(node: Any) -> None:
            if isinstance(node, dict):
                for k, v in node.items():
                    if not jsonscrub._PLAIN_KEY.match(str(k)):
                        walk(k)
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)
            elif isinstance(node, _KeepStr):
                if self._keep_whole(node) is not None:
                    leaked.add(self._keep_whole(node))
                self._known_only = self._keep_only()
                try:
                    hits = self._find_known(str.__str__(node))
                finally:
                    self._known_only = None
                for _, _, v in hits:
                    leaked.add(self.known[v])
            elif isinstance(node, (str, int, float)) and not isinstance(node, bool):
                for _, _, v in self._find_known(str(node)):
                    leaked.add(self.known[v])

        walk(out)
        return sorted(leaked)

    # -- aggregations ------------------------------------------------------

    def _harvest_aggs(self, aggs: dict, plans: dict[str, AggPlan]) -> None:
        for name, node in aggs.items():
            plan = plans.get(name)
            if plan is None:
                raise self._refuse("unplanned_agg", "response withheld: an aggregation the "
                                                    "query did not declare came back")
            if not isinstance(node, dict):
                raise self._refuse("malformed", "response withheld: aggregation is not an object")
            buckets = node.get("buckets")
            if isinstance(buckets, list):
                for b in buckets:
                    if not isinstance(b, dict):
                        continue
                    if plan.rule is not None and plan.rule.kind == "identifier" and "key" in b:
                        self.label_for(plan.rule, str(b["key"]))
                    self._harvest_aggs(_sub_aggs(b), plan.subs)
            elif isinstance(buckets, dict):
                for b in buckets.values():
                    if isinstance(b, dict):
                        self._harvest_aggs(_sub_aggs(b), plan.subs)
            if plan.type == "filter":
                # a single-filter aggregation is bucket-shaped itself: its
                # doc_count and sub-aggregations sit at the node's level
                self._harvest_aggs(_sub_aggs(node), plan.subs)
            if plan.type == "top_hits":
                inner = node.get("hits", {}).get("hits", [])
                for h in inner if isinstance(inner, list) else []:
                    self._harvest_hit(h)

    def _rewrite_aggs(self, aggs: dict, plans: dict[str, AggPlan]) -> dict:
        out: dict[str, Any] = {}
        for name, node in aggs.items():
            plan = plans[name]
            out[name] = self._rewrite_agg(node, plan)
        return out

    def _rewrite_agg(self, node: dict, plan: AggPlan) -> dict:
        out: dict[str, Any] = {}
        if plan.type in {"terms", "date_histogram", "histogram"}:
            buckets = node.get("buckets")
            if not isinstance(buckets, list):
                raise self._refuse("malformed", "response withheld: bucket list missing")
            if len(buckets) > self.config.max_buckets:
                raise self._refuse("size_cap", "response withheld: more buckets than the cap")
            rows = []
            for b in buckets:
                row: dict[str, Any] = {}
                if plan.rule is not None and plan.rule.kind == "identifier":
                    row["key"] = self.label_for(plan.rule, str(b.get("key")))
                else:
                    # a keep-field key passes through _keep_value like a hit's
                    # leaf: an aggregation over the field is the other way a
                    # stray sensitive value in a keep field reaches Claude.
                    # Still one bucket, its key rewritten, its count kept.
                    row["key"] = self._keep_value(b.get("key"))
                    if "key_as_string" in b:
                        row["key_as_string"] = self._keep_value(b["key_as_string"])
                row["doc_count"] = b.get("doc_count")
                row.update(self._rewrite_aggs(_sub_aggs(b), plan.subs))
                rows.append(row)
            out["buckets"] = rows
            for k in ("doc_count_error_upper_bound", "sum_other_doc_count"):
                if k in node:
                    out[k] = node[k]
            return out
        if plan.type == "filters":
            buckets = node.get("buckets")
            if not isinstance(buckets, dict):
                raise self._refuse("malformed", "response withheld: filters buckets missing")
            out["buckets"] = {}
            for name in plan.names:
                b = buckets.get(name)
                if not isinstance(b, dict):
                    continue
                row = {"doc_count": b.get("doc_count")}
                row.update(self._rewrite_aggs(_sub_aggs(b), plan.subs))
                out["buckets"][name] = row
            return out
        if plan.type == "filter":
            row: dict[str, Any] = {"doc_count": node.get("doc_count")}
            row.update(self._rewrite_aggs(_sub_aggs(node), plan.subs))
            return row
        if plan.type == "top_hits":
            inner = node.get("hits", {})
            rows = inner.get("hits", []) if isinstance(inner, dict) else []
            if len(rows) > self.config.max_hits:
                raise self._refuse("size_cap", "response withheld: more hits than the cap allows")
            return {"hits": {"total": self._total(inner.get("total") if isinstance(inner, dict) else None),
                             "hits": [self._rewrite_hit(h) for h in rows]}}
        if plan.type == "percentiles":
            vals = node.get("values")
            return {"values": vals if isinstance(vals, dict) else {}}
        # single-value metrics: min, max, avg, sum, value_count, cardinality
        out["value"] = node.get("value")
        if "value_as_string" in node:
            out["value_as_string"] = node["value_as_string"]
        return out

    # -- sweep -------------------------------------------------------------

    def _sweep(self, node: Any) -> Any:
        if isinstance(node, dict):
            return {k: self._sweep(v) for k, v in node.items()}
        if isinstance(node, list):
            return [self._sweep(v) for v in node]
        if isinstance(node, _KeepStr):
            # a keep value: the whole-value rule of _keep_value, again with
            # whatever pass 2 learnt
            whole = self._keep_whole(node)
            if whole is not None:
                return whole
            self._known_only = self._keep_only()
            try:
                return _keep_mark(self._substitute(str.__str__(node)))
            finally:
                self._known_only = None
        if isinstance(node, str):
            if node in self.mapping:
                return node
            n = jsonscrub._norm(node)
            # The whole-string branch has to honour the readable-word rule
            # too, or a message that is just "Backup" would lose the word
            # case-wide by this route while the sweep index does not.
            if n in self.known and n not in jsonscrub._STOPWORDS \
                    and self.known[n] not in self.readable_words:
                return self.known[n]
            return self._substitute(node)
        if isinstance(node, (int, float)) and not isinstance(node, bool):
            n = jsonscrub._norm(str(node))
            if n in self.known and self.known[n] not in self.readable_words:
                return self.known[n]
        return node

    # -- persistence -------------------------------------------------------

    def save_session(self, directory: str | Path) -> Path:
        """Write the sensitive half of a case next to its vault. Gitignored.

        Decisions elsewhere, data here: this is the one file that holds the
        real values, and it stays under ``out/``.
        """
        d = Path(directory)
        d.mkdir(parents=True, exist_ok=True)
        self.vault.save(d / "vault.json")
        (d / "session.json").write_text(json.dumps({
            "schema": SESSION_SCHEMA,
            "mapping": self.mapping,
            "types": self.types,
            # labels only, no values: which of them the case has been shown
            "shown": sorted(self.shown),
            # labels only: which values the human seeded (they match inside
            # a keep value; learnt ones only as the whole value)
            "seeded": sorted(self.seeded_labels),
            # keep values this case was shown (they are values, which is
            # why they are in this file and nowhere else)
            "shown_keep": sorted(self.shown_keep),
            # phrases this case spent against phrase_budget, as typed
            # (normalised) - what Claude wrote, kept with the case's values
            "phrases_spent": sorted([f, k] for f, k in self.phrases_spent),
            # labels only: which of them are ordinary words, labelled in
            # their own field and readable in text everywhere else
            "readable_words": sorted(self.readable_words),
        }, indent=1), encoding="utf-8")
        return d

    @classmethod
    def load_session(cls, directory: str | Path, config: ElasticConfig, *,
                     tier2: str = "classifier") -> "EsScrubber":
        d = Path(directory)
        vault = pseudonym.EntityVault.load(d / "vault.json")
        raw = json.loads((d / "session.json").read_text(encoding="utf-8"))
        if raw.get("schema") != SESSION_SCHEMA:
            raise ConfigError(f"{d}: not a session directory")
        s = cls(config, tier2=tier2, vault=vault)
        for label, value in raw["mapping"].items():
            etype = raw["types"].get(label, "UNKNOWN")
            if log_vocabulary_only(value):
                # Saved before tier 2 stopped reading log words as names. Not
                # a known value any more, or the sweep would label log.level
                # again; still in the mapping, so answers already written
                # with its label unmask and a re-save keeps it.
                s.mapping.setdefault(label, value)
                s.types.setdefault(label, etype)
                continue
            s._remember(value, label, etype)
        # Which labels this case had been shown. A case saved **before**
        # that was recorded gets none: the mapping cannot stand in for it,
        # because a case saved after a cluster vocabulary was applied holds
        # a label for every name on the estate, and trusting those would
        # restore exactly the guessing channel this closes. The cost is
        # that a restored old case must see a label on a page again (one
        # query) or have its term re-seeded before using it.
        s.shown = {lab for lab in raw.get("shown") or () if lab in s.mapping}
        # A case saved before seeds were recorded has none: its seeded
        # values then match a keep value only whole, like a learnt one.
        s.seeded_labels = {lab for lab in raw.get("seeded") or () if lab in s.mapping}
        # A case saved before keep values were recorded starts with none: a
        # keep literal it could use must come back on a page again.
        s.shown_keep = {str(v) for v in raw.get("shown_keep") or ()}
        # A case saved before the phrase budget starts at zero spent: what
        # it used was never recorded, and guessing a count would be worse.
        s.phrases_spent = {(str(p[0]), str(p[1])) for p in raw.get("phrases_spent") or ()
                           if isinstance(p, (list, tuple)) and len(p) == 2}
        # Which labels are ordinary words, labelled in their own field and
        # readable in text everywhere else. A case saved **before** this was
        # recorded has them indexed for the case-wide sweep, as it was saved;
        # the declared default is to **demote them**, by the same test a
        # fresh case applies, so a restored case scrubs a page exactly as a
        # fresh one does - determinism is the property the rule exists for,
        # and a case that changed its mind about a word on restart would
        # have none of it. The cost: a word that was being hidden case-wide
        # becomes readable outside its own document, and an ordinary word
        # the human *seeded* on purpose is demoted with the rest (it cannot
        # be told from a harvested one with only the type to go on) - seed
        # it again to get it back.
        saved = raw.get("readable_words")
        labels = list(saved) if saved is not None else [
            lab for lab, value in s.mapping.items()
            if s.types.get(lab) in s._learnable_types and s.skip_reason(value)]
        for lab in labels:
            value = s.mapping.get(lab)
            if value is None:
                continue
            if s.skip_reason(value) is None:
                # Saved readable, and no rule says so any more: a word taken
                # off ``vocabulary.readable`` since. It stays indexed, so the
                # case hides it again - the safe direction. The other way
                # round (a word listed after the case first saw the name)
                # changes nothing in an open case; a new case applies it.
                continue
            s.readable_words[lab] = value
            s._unindex_value(jsonscrub._norm(value))
        return s


@dataclass(frozen=True)
class VocabularySlice:
    """What the build reads next: one range, and the fields read over it.

    ``kind`` says why: ``first`` (a field with no cover at all, read newest
    day first as a first build is), ``forward`` (a top-up or catch-up from
    the end of a cover) or ``back`` (one more day behind a cover). Fields
    whose covers are identical always share a slice, which is what keeps
    an unchanged field set on exactly the slices and request counts it had
    before covers were kept per field.
    """

    start: float
    until: float
    fields: tuple[str, ...]
    kind: str

    @property
    def range(self) -> tuple[float, float]:
        return (self.start, self.until)


@dataclass
class ClusterVocabulary:
    """What one cluster's name vocabulary holds, and what it covers.

    ``fields`` maps a field pattern to the distinct values read for it.
    These are **real customer names**, so this object is only ever written
    to the vocabulary file (0600 under the sessions directory, gitignored)
    and never to a log, a report or anything Claude sees.

    **The cover is kept per field** (``covers``: field -> one range, no
    hole). It used to be one range for the cluster, and merging took the
    widest: a field that started being read after a cover existed - a
    field the site added to ``vocabulary.fields``, or a default-set field
    counted over the cap one day and under it the next - was read for the
    ten-minute top-up and then reported covered for thirty days, so a name
    in that field from last week was plain text in message text under a
    ``ready`` status. Now nothing claims a field covered for a day it was
    not read: not this object, not the saved file, not a report.
    ``covered_from`` / ``covered_until`` on a slice result are the range
    the slice read; on a held (merged) vocabulary they are the range
    **every** held field covers, derived from ``covers``, and the per-field
    record is what the planner, the gates and the reports read.
    """

    covered_from: float
    covered_until: float
    built_at: float = 0.0
    fields: dict[str, list[str]] = dataclasses.field(default_factory=dict)
    covers: dict[str, tuple[float, float]] = dataclasses.field(default_factory=dict)
    #: field -> the range of a cover set aside by a catch-up jump (see
    #: :meth:`VocabularyIndex.hold_over`): its names are kept in ``fields``
    #: and still applied, but the range is **not** cover - nothing serves,
    #: counts days or plans a top-up from it. The field's new cover starts
    #: at the newest day and is extended back until it touches this range,
    #: when :meth:`merge` joins the two into one range with no hole.
    held_over: dict[str, tuple[float, float]] = dataclasses.field(default_factory=dict)

    def __post_init__(self) -> None:
        self.held_over = {f: (float(a), float(b)) for f, (a, b) in (self.held_over or {}).items()}
        if not self.covers and not self.held_over:
            # a slice result: every field it read was read over its range
            self.covers = {f: (self.covered_from, self.covered_until) for f in self.fields}
            return
        self.covers = {f: (float(a), float(b)) for f, (a, b) in self.covers.items()}
        for f in self.fields:
            if f not in self.held_over:
                self.covers.setdefault(f, (self.covered_from, self.covered_until))
        # the range every held field covers; the record is ``covers``
        if self.covers:
            self.covered_from = max(a for a, _ in self.covers.values())
            self.covered_until = min(b for _, b in self.covers.values())

    @property
    def counts(self) -> dict[str, int]:
        return {f: len(v) for f, v in self.fields.items()}

    def total(self) -> int:
        return sum(len(v) for v in self.fields.values())

    def cover(self, field: str) -> tuple[float, float] | None:
        """The one range this field was read over, or None."""
        return self.covers.get(field)

    def until_over(self, read: Iterable[str]) -> float | None:
        """Where the cover ends for the fields in ``read`` that have one:
        the earliest end, which is where a top-up or catch-up starts."""
        ends = [self.covers[f][1] for f in read if f in self.covers]
        return min(ends) if ends else None

    def merge(self, other: "ClusterVocabulary", *, one_range: bool = False) -> "ClusterVocabulary":
        """Fold a slice into what is already known, **per field**: a slice
        that touches a field's cover extends it (values added once, order
        kept); one that does not **replaces** that field's values and
        cover, because a field's saved cover never claims a range with a
        hole in it. A field only one side holds is carried.

        ``one_range`` is a measurement switch, set by nothing in the live
        path: every field's cover becomes the widest range either side
        held, which is what the one-range merge did. ``es-eval`` uses it
        for the "before" half of the added-field figure.
        """
        fields = {f: list(v) for f, v in self.fields.items()}
        covers = dict(self.covers)
        for f, values in other.fields.items():
            oc = other.covers.get(f, (other.covered_from, other.covered_until))
            hc = covers.get(f)
            if (hc is not None and oc[0] <= hc[1] + 1.0 and oc[1] >= hc[0] - 1.0) \
                    or (hc is None and f in self.held_over):
                # extends the cover - or is a set-aside field's first new
                # slice, whose names add to the ones kept, never replace them
                have = set(fields.setdefault(f, []))
                fields[f] += [v for v in values if v not in have and not have.add(v)]
                covers[f] = oc if hc is None else (min(hc[0], oc[0]), max(hc[1], oc[1]))
            else:
                fields[f] = list(values)
                covers[f] = oc
        lo = min(self.covered_from, other.covered_from)
        hi = max(self.covered_until, other.covered_until)
        if one_range:
            covers = {f: (lo, hi) for f in covers}
        # a set-aside cover joins the field's cover once the two touch: one
        # range, no hole, and the names were never dropped
        held = dict(self.held_over)
        for f, h in list(held.items()):
            c = covers.get(f)
            if c is not None and c[0] <= h[1] + 1.0 and c[1] >= h[0] - 1.0:
                covers[f] = (min(c[0], h[0]), max(c[1], h[1]))
                del held[f]
        return ClusterVocabulary(lo, hi, other.built_at or self.built_at, fields, covers, held)

    def replaces(self, other: "ClusterVocabulary") -> bool:
        """Whether folding ``other`` in would replace any field's cover
        rather than extend it (see :meth:`merge`)."""
        for f in other.fields:
            hc, oc = self.covers.get(f), other.covers.get(f, (other.covered_from, other.covered_until))
            if hc is not None and not (oc[0] <= hc[1] + 1.0 and oc[1] >= hc[0] - 1.0):
                return True
        return False

    def _read(self, config: "ElasticConfig", read: Iterable[str] | None) -> tuple[str, ...]:
        return tuple(read) if read is not None else tuple(r.pattern for r in config.vocabulary_rules)

    def covered_days(self, now: float, read: Iterable[str] | None = None) -> float:
        """How many days **every** field in ``read`` (default: every field
        held) is covered for: the least of the per-field covers, and zero
        if one of them has no cover at all. What the VOCAB line shows as
        the cluster's figure; the per-field figures sit beside it."""
        fields = tuple(read) if read is not None else tuple(self.covers)
        if not fields:
            return max(0.0, (self.covered_until - self.covered_from) / 86400.0)
        days = []
        for f in fields:
            c = self.covers.get(f)
            if c is None:
                return 0.0
            days.append(max(0.0, (c[1] - c[0]) / 86400.0))
        return min(days)

    def field_serves(self, field: str, config: "ElasticConfig", now: float) -> bool:
        """The first-build rule, for one field: its cover reaches back
        :data:`VOCABULARY_SERVE_DAYS` and its end is inside the gap bound."""
        c = self.covers.get(field)
        if c is None:
            return False
        want = min(VOCABULARY_SERVE_DAYS * 86400.0, config.vocabulary_days * 86400.0)
        return c[1] - c[0] >= want - 1.0 and now - c[1] <= vocabulary_max_gap(config)

    def serves(self, config: "ElasticConfig", now: float,
               read: Iterable[str] | None = None) -> bool:
        """Whether a case may be served from this cover.

        **Every field in ``read``** (default: every vocabulary field of the
        map; the index passes the read set, which leaves out fields over
        the cap) must meet the rule a first build meets: the recent
        :data:`VOCABULARY_SERVE_DAYS` covered, and the end inside
        :func:`vocabulary_max_gap`. The recent slices are enough: they are
        what a case asks about, and waiting for the whole retention period
        means waiting hours. A name logged only in a day not yet covered
        for its field is **not known** until the build reaches it - stated
        in docs/es/vocabulary.md and visible on the VOCAB line as each field's range.
        """
        return all(self.field_serves(f, config, now) for f in self._read(config, read))

    def behind(self, config: "ElasticConfig", now: float,
               read: Iterable[str] | None = None) -> bool:
        """Some field in ``read`` has a cover that ends further back than
        :func:`vocabulary_max_gap`. A field with no cover is not behind, it
        is backfilled (see :func:`plan_vocabulary_slice`)."""
        bound = vocabulary_max_gap(config)
        return any(f in self.covers and now - self.covers[f][1] > bound
                   for f in self._read(config, read))

    def complete(self, config: "ElasticConfig", now: float,
                 read: Iterable[str] | None = None) -> bool:
        """Whether every field in ``read`` reaches the whole of
        ``vocabulary.days``."""
        oldest = now - config.vocabulary_days * 86400.0 + 1.0
        return all(f in self.covers and self.covers[f][0] <= oldest
                   for f in self._read(config, read))

    def to_json(self) -> dict:
        # per-field covers only: a cluster-level range would be a claim
        # about fields it was not read for
        return {"built_at": self.built_at, "fields": self.fields,
                "covers": {f: [a, b] for f, (a, b) in self.covers.items()},
                **({"held_over": {f: [a, b] for f, (a, b) in self.held_over.items()}}
                   if self.held_over else {})}

    @classmethod
    def from_json(cls, raw: Any) -> "ClusterVocabulary | None":
        if not isinstance(raw, dict):
            return None
        try:
            covers = {str(f): (float(c[0]), float(c[1]))
                      for f, c in (raw.get("covers") or {}).items()
                      if isinstance(c, (list, tuple)) and len(c) == 2}
            held = {str(f): (float(c[0]), float(c[1]))
                    for f, c in (raw.get("held_over") or {}).items()
                    if isinstance(c, (list, tuple)) and len(c) == 2}
            # a field with values but no cover (or set-aside cover) is a
            # claim with nothing behind it: dropped rather than guessed
            fields = {str(f): [v for v in vs if isinstance(v, str)]
                      for f, vs in (raw.get("fields") or {}).items()
                      if isinstance(vs, list) and (str(f) in covers or str(f) in held)}
            if not covers and not held:
                return None
            spans = list(covers.values()) or list(held.values())
            lo = min(a for a, _ in spans)
            hi = max(b for _, b in spans)
            return cls(lo, hi, float(raw.get("built_at") or 0.0), fields, covers, held)
        except (KeyError, TypeError, ValueError):
            return None


class VocabularyIndex:
    """The built vocabularies, by cluster, saved beside the case state.

    Saved because the build is expensive and paid once per bridge: without
    a file, every ``es-login`` would pay it again. The file holds real
    names, so it lives under the sessions directory (gitignored), its
    directory is 0700 and the file is 0600, and nothing else in the system
    reads it - a log line, a report or a reply to Claude carries counts.

    **A file written before covers were kept per field (schema v1) is not
    trusted.** It holds one range for the cluster and cannot say which
    field was read for all of it and which for a few hours; trusting the
    range for every field is exactly the claim that left a name readable
    under ``ready``, and no part of it can be told safe from the file
    alone. It is dropped on load (``untrusted`` carries field names and
    counts for the broker's log) and the next sign-in pays a first build:
    two slices before the first case, the rest behind it - the cost a
    first bridge paid.
    """

    FILENAME = "vocabulary.json"
    SCHEMA = "hider.es-vocabulary.v2"
    #: one range per cluster, no per-field record: never loaded
    SCHEMA_V1 = "hider.es-vocabulary.v1"

    def __init__(self, directory: str | Path | None) -> None:
        self.directory = Path(directory) if directory is not None else None
        self.clusters: dict[str, ClusterVocabulary] = {}
        #: cluster -> field -> ``{"count": n, "at": t}``: the fields a build
        #: found over ``vocabulary.max`` and therefore did not read. Saved
        #: beside the names and **not** inside a :class:`ClusterVocabulary`,
        #: because the decision has to outlive a slice that fails after it:
        #: that is what stops the next slice spending the same fifty
        #: requests. Counts and field names, never a value.
        self.over_cap: dict[str, dict[str, dict]] = {}
        #: Runtime only, set by the broker, never saved: when this bridge
        #: started, which clusters have a top-up or slice in flight (and
        #: which fields that slice reads), and which cluster's last slice
        #: failed and why. The state line reads them so a bridge is not
        #: charged for the time it was not running (see :meth:`report`).
        self.started_at: float | None = None
        self.in_progress: set[str] = set()
        self.building: dict[str, tuple[str, ...]] = {}
        self.failed: dict[str, str] = {}
        #: cluster -> where the cover ended when this bridge found it behind
        #: the bound: what "slices total" on the progress line counts from
        self.catch_up_from: dict[str, float] = {}
        #: cluster -> ``{"fields": {field: count}, "schema": ...}`` for a
        #: saved file this index refused to trust (see the class docstring);
        #: the broker logs and clears it. Counts and names of fields only.
        self.untrusted: dict[str, dict] = {}
        #: measurement switch, set by nothing in the live path: a field
        #: back from over the cap is waited for at once, as it was before
        #: :meth:`returning` existed. ``es-eval`` uses it for the "before"
        #: half of the lapsed-decision figure.
        self.lapsed_waited = False
        #: cluster -> the extension's state (see :meth:`note_extend_failure`):
        #: ``width`` of the next extension slice, and while it is failing
        #: ``attempts``, ``code``, ``since``, ``retry_at`` and the cover start
        #: it failed at (``edge``). Saved, so a restart does not pay the
        #: halvings again. Widths, counts, codes and times; never a value.
        self.extend: dict[str, dict] = {}
        self.load()

    @property
    def path(self) -> Path | None:
        return None if self.directory is None else self.directory / self.FILENAME

    def get(self, cluster: str) -> ClusterVocabulary | None:
        return self.clusters.get(cluster)

    def read_set(self, cluster: str, config: ElasticConfig, now: float) -> tuple[str, ...]:
        """The fields the build reads for a cluster right now: the map's
        vocabulary fields minus the ones counted over the cap. A field that
        leaves this set keeps the names it was read for (see
        :meth:`report`, ``frozen``) and is neither read nor waited for."""
        over = self.over_cap_fields(cluster, now)
        return tuple(r.pattern for r in config.vocabulary_rules if r.pattern not in over)

    def returning(self, cluster: str, config: ElasticConfig, now: float) -> tuple[str, ...]:
        """Fields of the read set coming back from over the cap: their
        decision has lapsed (so the build counts them again, and reads them
        if they now fit), but they have not yet served on their own cover.
        They are read and **not waited for**. A field the build never read
        while over the cap, and one whose earlier cover froze, are both
        here: their values were readable in text while over the cap, and
        stay so - no worse - until the field serves, when
        :meth:`settle_over_cap` clears the record and the field is waited
        for like any other. This is what stops a lapsing decision, or a
        field that flips over and under the cap, refusing every case."""
        if self.lapsed_waited:
            return ()
        records = self.over_cap.get(cluster) or {}
        held = self.clusters.get(cluster)
        return tuple(f for f in self.read_set(cluster, config, now)
                     if f in records and not (held is not None
                                              and held.field_serves(f, config, now)))

    def wait_set(self, cluster: str, config: ElasticConfig, now: float) -> tuple[str, ...]:
        """The fields a case waits for: the read set minus the returning
        fields (see :meth:`returning`)."""
        back = set(self.returning(cluster, config, now))
        return tuple(f for f in self.read_set(cluster, config, now) if f not in back)

    def settle_over_cap(self, cluster: str, config: ElasticConfig, now: float) -> list[str]:
        """Clear the record of every field that came back from the cap and
        now serves on its own cover: from here it is waited for. A standing
        decision is never cleared here. Returns the field names cleared."""
        records = self.over_cap.get(cluster) or {}
        held = self.clusters.get(cluster)
        standing = self.over_cap_fields(cluster, now)
        done = [f for f in list(records) if f not in standing and held is not None
                and f in {r.pattern for r in config.vocabulary_rules}
                and held.field_serves(f, config, now)]
        for f in done:
            del records[f]
        if done:
            self.save()
        return done

    def serves(self, cluster: str, config: ElasticConfig, now: float) -> bool:
        wait = self.wait_set(cluster, config, now)
        held = self.clusters.get(cluster)
        if not wait:
            return True
        return held is not None and held.serves(config, now, wait)

    def next_slice(self, cluster: str, config: ElasticConfig, now: float) -> VocabularySlice | None:
        """What the build reads next for a cluster, over its read set;
        returning fields rank after the top-ups of the fields cases wait
        for (see :func:`plan_vocabulary_slice`)."""
        held_back = {f for f in self.returning(cluster, config, now)
                     if (rec := self.returning_failure(cluster, f))
                     and float(rec.get("retry_at", 0.0)) > now}
        ext = self.extend.get(cluster) or {}
        return plan_vocabulary_slice(config, self.clusters.get(cluster), now,
                                     [f for f in self.read_set(cluster, config, now)
                                      if f not in held_back],
                                     waiting=self.wait_set(cluster, config, now),
                                     extend_width=float(ext.get("width", VOCABULARY_SLICE_S)),
                                     extend=float(ext.get("retry_at", 0.0)) <= now)

    def note_extend_failure(self, cluster: str, code: str, width: float, edge: float,
                            now: float) -> dict:
        """An **extension** slice (older days for fields that already serve)
        failed. Charged to the extension, never to the cluster: the recent
        cover is fine, so nothing is marked failed or stale and top-ups are
        not held back. The next attempt at the same edge covers **half**
        the range that failed, down to :data:`VOCABULARY_EXTEND_MIN_S`; at
        the floor it cannot shrink, so the delay doubles from
        :data:`VOCABULARY_RETRY_S` to :data:`VOCABULARY_EXTEND_RETRY_MAX_S`
        instead. Saved. Returns the record (widths, counts, code, times)."""
        rec = self.extend.setdefault(cluster, {"width": VOCABULARY_SLICE_S})
        if not rec.get("attempts"):
            rec.update(attempts=0, since=float(now), at_floor=0)
        rec["attempts"] = int(rec["attempts"]) + 1
        rec["code"], rec["edge"] = str(code), float(edge)
        if width <= VOCABULARY_EXTEND_MIN_S + 1.0:
            rec["width"] = VOCABULARY_EXTEND_MIN_S
            rec["at_floor"] = int(rec.get("at_floor", 0)) + 1
            delay = min(VOCABULARY_EXTEND_RETRY_MAX_S,
                        VOCABULARY_RETRY_S * 2 ** (rec["at_floor"] - 1))
        else:
            rec["width"] = max(VOCABULARY_EXTEND_MIN_S, float(width) / 2.0)
            delay = VOCABULARY_RETRY_S
        rec["retry_at"] = float(now) + delay
        self.save()
        return dict(rec)

    def hold_over(self, cluster: str, fields: Iterable[str]) -> dict[str, list[str]]:
        """A **catch-up jump**: set the cover of each of ``fields`` aside
        (``ClusterVocabulary.held_over``) so the field is read again as a
        first build is - the newest day first, cases served after
        :data:`VOCABULARY_SERVE_DAYS` - and then back through the gap until
        the new cover touches the set-aside one and :meth:`ClusterVocabulary.merge`
        joins them. The names read before the break are **kept and still
        applied** throughout; only the claim of cover moves. Nothing is read
        or learnt here. Returns the set-aside ranges (field -> [from, to]),
        for the log; never a value. Saved."""
        held = self.clusters.get(cluster)
        if held is None:
            return {}
        moved = {f: held.covers[f] for f in fields if f in held.covers}
        if not moved:
            return {}
        covers = {f: c for f, c in held.covers.items() if f not in moved}
        # a field set aside twice keeps the newer range: the older one's
        # names are in ``fields`` already, and its range would sit behind a
        # hole the build will not read across
        kept = {**held.held_over, **moved}
        self.clusters[cluster] = ClusterVocabulary(
            held.covered_from, held.covered_until, held.built_at,
            {f: list(v) for f, v in held.fields.items()}, covers, kept)
        self.catch_up_from.pop(cluster, None)
        self.save()
        return {f: [_iso(a), _iso(b)] for f, (a, b) in moved.items()}

    def note_extend_success(self, cluster: str) -> None:
        """An extension slice landed: the failure count is cleared and the
        width that fitted is **kept** - older days only get slower on the
        storage that motivated this, so growing back would pay the same
        failure again. Saved."""
        rec = self.extend.get(cluster)
        if rec and rec.get("attempts"):
            self.extend[cluster] = {"width": float(rec.get("width", VOCABULARY_SLICE_S))}
            self.save()

    def reach(self, cluster: str, config: ElasticConfig, now: float) -> dict | None:
        """How far back the cover of the fields cases wait for reaches, and
        why it stops there, when the extension has been narrowed or is
        failing. None on a cluster whose extension never failed. Ranges,
        widths, counts, a code and times; never a value."""
        rec = self.extend.get(cluster)
        held = self.clusters.get(cluster)
        if not rec or held is None:
            return None
        wait = [f for f in self.wait_set(cluster, config, now) if f in held.covers]
        if not wait:
            return None
        start = max(held.covers[f][0] for f in wait)
        oldest = now - config.vocabulary_days * 86400.0
        out = {"from": _iso(start), "days": round(max(0.0, now - start) / 86400.0, 2),
               "wanted_days": config.vocabulary_days,
               "complete": start <= oldest + 1.0,
               "width_h": round(float(rec.get("width", VOCABULARY_SLICE_S)) / 3600.0, 2)}
        if rec.get("attempts"):
            out.update(attempts=int(rec["attempts"]), code=rec.get("code", ""),
                       since=_iso(float(rec.get("since", now))),
                       next_try=_iso(float(rec.get("retry_at", now))),
                       stopped=float(rec.get("width", 0.0)) <= VOCABULARY_EXTEND_MIN_S + 1.0
                       and int(rec.get("at_floor", 0)) > 0)
        return out

    def put(self, cluster: str, vocab: ClusterVocabulary) -> str:
        """Fold a finished slice in, field by field. ``merged`` when every
        field it read touches that field's held cover, ``new`` when nothing
        was held, ``replaced`` when some field's cover did not touch - that
        field's held cover is dropped rather than bridged, because a saved
        cover never claims a range with a hole in it."""
        held = self.clusters.get(cluster)
        if held is None:
            self.clusters[cluster] = vocab
            how = "new"
        else:
            how = "replaced" if held.replaces(vocab) else "merged"
            self.clusters[cluster] = held.merge(vocab)
        self.save()
        return how

    def drop_expired(self, cluster: str, config: ElasticConfig, now: float) -> dict[str, int] | None:
        """Drop every field whose cover ends before ``vocabulary.days``
        reaches: every day it covers is one nobody asks about, and reading
        forward from it would spend slices on those days before any case
        could run. Such a field is then built as a first build is (newest
        day first). Returns the dropped fields with their value counts, for
        the log, or None. A cluster left with no field is dropped whole."""
        held = self.clusters.get(cluster)
        if held is None:
            return None
        oldest = now - config.vocabulary_days * 86400.0
        gone = {f: len(held.fields.get(f, [])) for f, (_a, b) in held.covers.items() if b < oldest}
        # a set-aside cover past the window: a field with no cover of its
        # own yet loses its names with it (as a dropped cover does); one
        # with a new cover keeps its names (mixed with the new ones, and
        # hiding more is the safe direction) and loses only the range
        stale_held = {f for f, (_a, b) in held.held_over.items() if b < oldest}
        gone.update({f: len(held.fields.get(f, [])) for f in stale_held if f not in held.covers})
        if not gone and not stale_held:
            return None
        covers = {f: c for f, c in held.covers.items() if f not in gone}
        kept_held = {f: h for f, h in held.held_over.items() if f not in stale_held}
        if not covers and not kept_held:
            del self.clusters[cluster]
            self.catch_up_from.pop(cluster, None)
        else:
            self.clusters[cluster] = ClusterVocabulary(
                held.covered_from, held.covered_until, held.built_at,
                {f: v for f, v in held.fields.items() if f not in gone}, covers, kept_held)
        self.save()
        if not gone:
            return None
        self.save()
        return gone

    def catch_up(self, cluster: str, config: ElasticConfig, now: float) -> dict | None:
        """Where the catch-up stands, for the VOCAB line, es-login and the
        refusal: counts and ranges only. None when no field of the read set
        is behind the bound. The numbers are what the broker will do next:
        slices of ``VOCABULARY_SLICE_S`` forward from the earliest end
        among the fields behind, or a fresh first build when the cover has
        expired."""
        held = self.clusters.get(cluster)
        read = self.wait_set(cluster, config, now)
        if held is None or not held.behind(config, now, read):
            return None
        bound = vocabulary_max_gap(config)
        behind = [f for f in read if f in held.covers and now - held.covers[f][1] > bound]
        until = min(held.covers[f][1] for f in behind)
        oldest = now - config.vocabulary_days * 86400.0
        if until < oldest:
            days = min(VOCABULARY_SERVE_DAYS, config.vocabulary_days)
            first = next_vocabulary_slice(config, None, now) or (now, now)
            return {"expired": True, "slices_left": days, "slices_total": days,
                    "fields": behind,
                    "reading": [_iso(first[0]), _iso(first[1])],
                    "running": cluster in self.in_progress, "failed": self.failed.get(cluster)}
        left = max(1, math.ceil((now - until - 1.0) / VOCABULARY_SLICE_S))
        since = self.catch_up_from.get(cluster, until)
        total = max(left, math.ceil((now - since - 1.0) / VOCABULARY_SLICE_S))
        nxt = (until, min(now, until + VOCABULARY_SLICE_S))
        return {"expired": False, "slices_left": left, "slices_total": total,
                "fields": behind,
                "reading": [_iso(nxt[0]), _iso(nxt[1])],
                "running": cluster in self.in_progress
                and any(f in self.building.get(cluster, ()) for f in behind),
                "failed": self.failed.get(cluster)}

    def backfill(self, cluster: str, config: ElasticConfig, now: float) -> dict[str, dict]:
        """The fields of the read set that do not yet meet the serving rule
        on their own cover and are not behind the bound (those are the
        catch-up's): field -> how many days it covers, how many one-day
        slices are left before it serves and before it reaches
        ``vocabulary.days``, the range read next for it, and whether that
        slice is running, next, or failed and retrying. Field names, counts
        and ranges only; nothing here depends on any query."""
        held = self.clusters.get(cluster)
        read = self.read_set(cluster, config, now)
        back = set(self.returning(cluster, config, now))
        want = min(VOCABULARY_SERVE_DAYS, config.vocabulary_days) * 86400.0
        full = config.vocabulary_days * 86400.0
        bound = vocabulary_max_gap(config)
        out: dict[str, dict] = {}
        for f in read:
            c = held.cover(f) if held is not None else None
            if f in back:
                pass                # read, not waited for: always listed
            elif c is not None and now - c[1] > bound:
                continue            # the catch-up's, not the backfill's
            elif c is not None and c[1] - c[0] >= want - 1.0:
                continue            # serves on its own
            covered = 0.0 if c is None else max(0.0, c[1] - c[0])
            plan = plan_vocabulary_slice(config, held, now, (f,))
            rng = plan.range if plan is not None else (now, now)
            out[f] = {
                "covered_days": round(covered / 86400.0, 2),
                "slices_left": max(0, math.ceil((want - covered - 1.0) / VOCABULARY_SLICE_S)),
                "slices_total": max(0, math.ceil((full - covered - 1.0) / VOCABULARY_SLICE_S)),
                "reading": [_iso(rng[0]), _iso(rng[1])],
                "running": cluster in self.in_progress and f in self.building.get(cluster, ()),
                "failed": self.failed.get(cluster),
                # False: back from over the cap, read but not waited for
                "waited": f not in back,
            }
            rec = self.returning_failure(cluster, f) if f in back else None
            if f in back:
                # its own failures, never the cluster's
                out[f]["failed"] = rec.get("code") if rec else None
                if rec:
                    out[f].update(attempts=int(rec["attempts"]),
                                  failing_since=_iso(float(rec["failing_since"])),
                                  next_try=_iso(float(rec["retry_at"])))
                if c is None and (self.over_cap.get(cluster) or {}).get(f) is not None:
                    # nothing read yet: what it waits for first is a recount
                    out[f]["recount"] = True
        return out

    def note_over_cap(self, cluster: str, field: str, count: int, now: float) -> None:
        """Remember that ``field`` has more distinct values than the cap, so
        the next slice neither counts nor pages it. Saved at once, before
        the slice it was found in is whole: a slice that fails afterwards
        must not cost the same fifty requests again."""
        self.over_cap.setdefault(cluster, {})[field] = {"count": int(count), "at": float(now)}
        self.save()

    def over_cap_fields(self, cluster: str, now: float) -> dict[str, dict]:
        """The over-the-cap decisions still standing for a cluster. They
        expire after :data:`VOCABULARY_OVER_CAP_S` so a cap raised, or a
        field that stops being id-shaped, takes effect on its own."""
        held = self.over_cap.get(cluster) or {}
        return {f: v for f, v in held.items()
                if now - float(v.get("at", 0.0)) < VOCABULARY_OVER_CAP_S}

    # -- a returning field whose own slices fail ----------------------------

    def note_returning_failure(self, cluster: str, fields: Iterable[str], code: str,
                               now: float) -> dict[str, dict]:
        """A slice that read only returning fields failed. Charged to those
        fields, never to the cluster (the fields cases wait for are not
        marked failed or held back), with a retry delay that doubles from
        :data:`VOCABULARY_RETRY_S` to :data:`VOCABULARY_RETURNING_RETRY_MAX_S`.
        Saved with the over-cap record, so a restart keeps the delay.
        Returns field -> attempts, for the log."""
        out: dict[str, dict] = {}
        records = self.over_cap.get(cluster) or {}
        for f in fields:
            rec = records.get(f)
            if rec is None:
                continue
            n = int(rec.get("attempts", 0)) + 1
            rec["attempts"] = n
            rec.setdefault("failing_since", float(now))
            rec["code"] = str(code)
            rec["retry_at"] = float(now) + min(VOCABULARY_RETURNING_RETRY_MAX_S,
                                               VOCABULARY_RETRY_S * 2 ** (n - 1))
            out[f] = {"attempts": n, "next_try": _iso(rec["retry_at"])}
        if out:
            self.save()
        return out

    def note_returning_progress(self, cluster: str, fields: Iterable[str]) -> None:
        """A slice for these fields landed: their failure count starts again."""
        changed = False
        for f in fields:
            rec = (self.over_cap.get(cluster) or {}).get(f)
            if rec is not None and "attempts" in rec:
                for k in ("attempts", "failing_since", "code", "retry_at"):
                    rec.pop(k, None)
                changed = True
        if changed:
            self.save()

    def returning_failure(self, cluster: str, field: str) -> dict | None:
        """``{"attempts", "failing_since", "code", "retry_at"}`` for a
        returning field whose slices are failing, or None."""
        rec = (self.over_cap.get(cluster) or {}).get(field)
        return rec if rec is not None and rec.get("attempts") else None

    def stuck(self, cluster: str, config: ElasticConfig, now: float) -> dict[str, dict]:
        """Returning fields failing for :data:`VOCABULARY_RETURNING_STUCK_S`
        or longer: field -> since, attempts, the last code and the next try.
        Field names, counts, codes and times only."""
        out: dict[str, dict] = {}
        for f in self.returning(cluster, config, now):
            rec = self.returning_failure(cluster, f)
            if rec and now - float(rec["failing_since"]) >= VOCABULARY_RETURNING_STUCK_S:
                out[f] = {"since": _iso(float(rec["failing_since"])),
                          "attempts": int(rec["attempts"]), "code": rec.get("code"),
                          "next_try": _iso(float(rec["retry_at"]))}
        return out

    def load(self) -> None:
        path = self.path
        if path is None or not path.exists():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return  # unreadable or half-written: rebuild rather than guess
        if not isinstance(raw, dict):
            return
        schema = raw.get("schema")
        if schema == self.SCHEMA_V1:
            # one range, no per-field record: see the class docstring. The
            # over-cap decisions are kept - they are dated and expire on
            # their own - and the names go with the cover they came under.
            for name, entry in (raw.get("clusters") or {}).items():
                if isinstance(entry, dict):
                    fields = entry.get("fields") or {}
                    self.untrusted[str(name)] = {
                        "schema": schema,
                        "fields": {str(f): len(v) for f, v in fields.items()
                                   if isinstance(v, list)},
                        "covered_days": round(max(0.0, (
                            float(entry.get("covered_until") or 0.0)
                            - float(entry.get("covered_from") or 0.0)) / 86400.0), 2)}
        elif schema == self.SCHEMA:
            for name, entry in (raw.get("clusters") or {}).items():
                vocab = ClusterVocabulary.from_json(entry)
                if vocab is not None:
                    self.clusters[str(name)] = vocab
        else:
            return
        for name, entry in (raw.get("over_cap") or {}).items():
            if not isinstance(entry, dict):
                continue
            kept = {str(f): {"count": int(v.get("count", 0)), "at": float(v.get("at", 0.0)),
                             # a returning field's failures and retry delay
                             **({"attempts": int(v["attempts"]),
                                 "failing_since": float(v["failing_since"]),
                                 "code": str(v.get("code", "")),
                                 "retry_at": float(v["retry_at"])}
                                if isinstance(v.get("attempts"), int)
                                and isinstance(v.get("failing_since"), (int, float))
                                and isinstance(v.get("retry_at"), (int, float)) else {})}
                    for f, v in entry.items()
                    if isinstance(v, dict) and isinstance(v.get("count"), (int, float))
                    and isinstance(v.get("at"), (int, float))}
            if kept:
                self.over_cap[str(name)] = kept
        for name, rec in (raw.get("extend") or {}).items():
            if isinstance(rec, dict) and isinstance(rec.get("width"), (int, float)):
                keep = {"width": max(VOCABULARY_EXTEND_MIN_S,
                                     min(VOCABULARY_SLICE_S, float(rec["width"])))}
                if isinstance(rec.get("attempts"), int) and rec["attempts"] > 0:
                    keep.update(attempts=int(rec["attempts"]), code=str(rec.get("code", "")),
                                since=float(rec.get("since") or 0.0),
                                retry_at=float(rec.get("retry_at") or 0.0),
                                edge=float(rec.get("edge") or 0.0),
                                at_floor=int(rec.get("at_floor") or 0))
                self.extend[str(name)] = keep

    def save(self) -> None:
        path = self.path
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        body = {"schema": self.SCHEMA,
                "clusters": {n: v.to_json() for n, v in self.clusters.items()},
                "over_cap": {n: v for n, v in self.over_cap.items() if v},
                **({"extend": dict(self.extend)} if self.extend else {})}
        tmp = path.with_suffix(".tmp")
        old = os.umask(0o077)
        try:
            tmp.write_text(json.dumps(body), encoding="utf-8")
            os.chmod(tmp, 0o600)
            tmp.replace(path)
        finally:
            os.umask(old)

    def report(self, cluster: str, config: ElasticConfig,
               now: float | None = None) -> dict:
        """Counts and coverage for the log and the VOCAB line, never a name.

        ``covers`` gives each held field its own range, and ``covered_days``
        is the days **every** field of the read set covers; nothing here
        claims a field covered for a day it was not read. ``backfill``
        names the fields of the read set still short of the serving rule,
        with slices left and the range being read.

        Three kinds of field are named as left out, with the reason each
        time: ``omitted``, which the site map's own ``vocabulary.fields``
        leaves out; ``over_cap``, which a build counted and found too wide
        to read (with the count that decided it); and ``frozen``, a field
        of either kind that *was* read before it left the set - its names
        are kept and still hidden, its cover no longer grows, and the range
        says how far that protection reaches. Field names, counts and
        ranges only. Their later values stay readable in message text,
        which is the whole reason they are reported at all.
        """
        vocab = self.clusters.get(cluster)
        t = time.time() if now is None else now
        over_cap = {f: int(v["count"]) for f, v in self.over_cap_fields(cluster, t).items()}
        read = self.read_set(cluster, config, t)
        if vocab is None:
            # Nothing to read is not the same as not having read it yet: a
            # site map with no learnable field (or one that lists none, or
            # whose every field is over the cap) is ready at once, or every
            # case would wait for a build that is never going to start.
            nothing_to_read = not read
            return {"state": "ready" if nothing_to_read else "building",
                    "serving": nothing_to_read, "complete": nothing_to_read,
                    "fields": {}, "covers": {}, "frozen": {}, "max": config.vocabulary_max,
                    "near_cap": [], "skipped": {}, "over_cap": over_cap,
                    "omitted": list(config.vocabulary_omitted),
                    "backfill": self.backfill(cluster, config, t) if read else {},
                    "catch_up": None, "gap": None}
        counts = {f: n for f, n in vocab.counts.items() if f in read}
        frozen = {f: [_iso(a), _iso(b)] for f, (a, b) in vocab.covers.items() if f not in read}
        cap = config.vocabulary_max
        wait = self.wait_set(cluster, config, t)
        serving = not wait or vocab.serves(config, t, wait)
        complete = not wait or vocab.complete(config, t, wait)
        behind = vocab.behind(config, t, wait)
        until = vocab.until_over(wait)
        age = 0.0 if until is None else max(0.0, t - until)
        # Overdue is measured from when the top-up could have started on
        # *this* bridge: the end of the cover, or the bridge's start if that
        # is later. A bridge restarted a day after the last one holds a cover
        # a day old, and its first top-up is due, not overdue - the age it is
        # charged for is time it was not running. The age itself (age_s) is
        # still the honest one, from the end of the cover.
        chance = until if self.started_at is None or until is None \
            else max(until, self.started_at)
        topping_up = cluster in self.in_progress
        failed = self.failed.get(cluster)
        backfill = self.backfill(cluster, config, t)
        if not serving and behind:
            # some field's cover ends too far back: cases wait for the
            # top-up that reads the gap (plan_vocabulary_slice puts it first)
            state = "catching_up"
        elif not serving:
            # read something, but not far enough back yet to answer a case:
            # a first build, or a field being backfilled (``backfill``)
            state = "building"
        elif age <= VOCABULARY_REFRESH_S:
            state = "ready" if complete else "extending"
        elif topping_up:
            # the top-up is running: names logged since the cover ended are
            # not known yet, and nothing is wrong
            state = "top_up_due"
        elif failed is not None or (chance is not None
                                    and t - chance > VOCABULARY_REFRESH_S + config.vocabulary_budget_s):
            # the top-up had its chance on this bridge and did not finish,
            # or its last attempt failed
            state = "stale"
        else:
            # due, and a slice starts next (plan_vocabulary_slice puts the
            # newest end first). Nothing is wrong yet: reading the first two
            # days at sign-in takes longer than the refresh interval, so this
            # is the state es-login returns to.
            state = "top_up_due"
        out = {
            "state": state, "serving": serving, "complete": complete,
            "topping_up": topping_up,
            "fields": counts, "max": cap,
            "covers": {f: [_iso(a), _iso(b)] for f, (a, b) in vocab.covers.items()},
            "covers_days": {f: round(max(0.0, (b - a) / 86400.0), 2)
                            for f, (a, b) in vocab.covers.items()},
            "frozen": frozen,
            "near_cap": sorted(f for f, n in counts.items() if n >= VOCABULARY_NEAR_CAP * cap),
            "skipped": {},
            "over_cap": over_cap,
            "omitted": list(config.vocabulary_omitted),
            "covered_days": round(vocab.covered_days(t, wait), 2),
            "wanted_days": config.vocabulary_days,
            "age_s": round(age, 1),
            "max_gap_s": vocabulary_max_gap(config),
            # the range the top-up has to read before cases run again, and
            # how it will be read: slices left and total, the one being read
            "gap": ([_iso(until), _iso(t)] if behind and until is not None else None),
            "catch_up": self.catch_up(cluster, config, t),
            "backfill": backfill,
            "returning": list(self.returning(cluster, config, t)),
            "stuck": self.stuck(cluster, config, t),
            "building_fields": list(self.building.get(cluster, ())),
        }
        reach = self.reach(cluster, config, t)
        if reach is not None:
            out["reach"] = reach
        if vocab.held_over:
            # a catch-up jump: names read before the break still hidden, and
            # the days between that cover and the new one not read yet -
            # names logged only then are readable until the build gets there
            out["held_over"] = {
                f: {"names_from": _iso(a), "names_to": _iso(b),
                    "gap": [_iso(b), _iso(vocab.covers[f][0] if f in vocab.covers else t)],
                    "gap_days": round(max(0.0, (vocab.covers[f][0] if f in vocab.covers else t)
                                          - b) / 86400.0, 2)}
                for f, (a, b) in vocab.held_over.items()}
        if state == "stale" and failed is not None:
            out["refused"] = failed
        return out


def plan_vocabulary_slice(config: "ElasticConfig", held: "ClusterVocabulary | None",
                          now: float, read: Iterable[str] | None = None, *,
                          waiting: Iterable[str] | None = None,
                          extend_width: float = VOCABULARY_SLICE_S,
                          extend: bool = True
                          ) -> VocabularySlice | None:
    """The next one-day slice to read for a cluster, **per field**, or None
    if every field in ``read`` is complete and fresh.

    Each field wants, by its own cover, exactly what the one-range rule
    wanted for the cluster: nothing held (or a cover fallen out of
    ``vocabulary.days``) - the newest day, as a first build; an end older
    than the refresh - one slice **forward** from that end (a top-up, or
    the catch-up after a gap); otherwise one more day **behind** its
    start, until it reaches ``vocabulary.days``. Then one want is chosen
    and the fields that share it are read together:

    * fields that do not yet serve a case (no cover, too little of it, or
      behind the gap bound) come first, since they are what refuses every
      case; then top-ups due; then extension backwards;
    * within a class, the latest end first, then the latest start: what a
      case asks about is recent, so a new field's first two days are read
      before anyone's older days;
    * a **forward** slice is shared by every field whose cover touches it
      and ends before it does - so one top-up realigns a field backfilled
      minutes earlier with the rest, at the cost of re-reading those
      minutes for that field once, which is no more than any field pays
      for any top-up; a **first** or **back** slice is shared by the
      fields that want exactly that range.

    **Extension** - a ``back`` slice for fields that already serve - is
    ``extend_width`` wide (a day unless an extension slice failed: see
    :meth:`VocabularyIndex.note_extend_failure`), and is not planned at
    all while ``extend`` is False (an extension waiting out its retry
    delay). A back slice for a field that does not serve yet is always a
    day: it is a first build's, and refusing cases is what it fixes.

    A field in ``read`` but not in ``waiting`` (back from over the cap,
    not yet waited for) never takes the first class: its slices rank after
    the top-ups of the fields cases do wait for, so it cannot push them
    behind the gap bound.

    Fields with identical covers therefore always share a slice, and an
    unchanged field set gets exactly the slices (and request counts) the
    one-range rule gave it. A field added to an existing cover is read on
    slices of its own, newest first, and the fields that already have
    cover are not read again: the backfill costs that field a first
    build's requests (a count and a page per 1,000 values per slice, over
    ``vocabulary.days`` slices) and nothing else. Cases are refused until
    it has :data:`VOCABULARY_SERVE_DAYS`, as for a first build, and run
    while its older days are still being read.
    """
    fields_read = tuple(read) if read is not None \
        else tuple(r.pattern for r in config.vocabulary_rules)
    if not fields_read:
        return None
    oldest = now - config.vocabulary_days * 86400.0
    bound = vocabulary_max_gap(config)
    want = min(VOCABULARY_SERVE_DAYS * 86400.0, config.vocabulary_days * 86400.0)
    cands: list[tuple[int, str, float, float, str]] = []
    for f in fields_read:
        c = held.cover(f) if held is not None else None
        if c is None or c[1] < oldest:
            # nothing held, or a cover that has fallen out of vocabulary.days
            # entirely (the broker drops it before this slice is saved:
            # reading forward from it would read days nobody asks about,
            # and reading from ``oldest`` would leave a hole)
            cands.append((0, f, max(oldest, now - VOCABULARY_SLICE_S), now, "first"))
        elif now - c[1] >= VOCABULARY_REFRESH_S:
            # The newest end first, **forward from the cover's end**, one
            # slice at a time: a gap wider than a slice (a bridge down for a
            # week) is read as whole slices, each with its own budget and
            # saved as it lands, so a failure or a restart resumes rather
            # than re-reading, and the saved cover is always one range with
            # no hole. A ten-minute top-up is one short slice, as before.
            serving = c[1] - c[0] >= want - 1.0 and now - c[1] <= bound
            cands.append((0 if not serving else 1, f, c[1],
                          min(now, c[1] + VOCABULARY_SLICE_S), "forward"))
        elif c[0] > oldest + 1.0:
            serving = c[1] - c[0] >= want - 1.0
            if serving and not extend:
                continue
            width = extend_width if serving else VOCABULARY_SLICE_S
            start = max(oldest, c[0] - width)
            h = held.held_over.get(f) if held is not None else None
            if h is not None and h[1] >= oldest and h[1] < c[0]:
                # back through the gap after a catch-up jump: stop where the
                # set-aside cover ends, so the two touch and join
                start = max(start, h[1])
            cands.append((0 if not serving else 2, f, start, c[0], "back"))
    if not cands:
        return None
    if waiting is not None:
        waited = set(waiting)
        cands = [(1.5 if c[0] == 0 and c[1] not in waited else c[0], *c[1:]) for c in cands]
    _cls, _f, start, until, kind = min(cands, key=lambda c: (c[0], -c[3], -c[2], c[1]))
    if kind == "forward":
        fields = tuple(f for f in fields_read
                       if held is not None and (c := held.cover(f)) is not None
                       and c[1] < until - 1.0 and c[1] >= start - 1.0)
    else:
        fields = tuple(c[1] for c in cands if (c[2], c[3], c[4]) == (start, until, kind))
    if waiting is not None:
        # a returning field never shares a slice with a field cases wait
        # for: its failure must not fail their top-up
        same = _f in waited
        fields = tuple(f for f in fields if (f in waited) == same)
    return VocabularySlice(start, until, fields, kind)


def next_vocabulary_slice(config: "ElasticConfig", held: "ClusterVocabulary | None",
                          now: float) -> tuple[float, float] | None:
    """The range of the next slice over every vocabulary field of the map
    (see :func:`plan_vocabulary_slice`), or None if the cover is complete
    and fresh. The index's :meth:`VocabularyIndex.next_slice` is the one
    the broker uses: it knows the read set."""
    plan = plan_vocabulary_slice(config, held, now)
    return None if plan is None else plan.range



class VocabularyBuild:
    """One **slice** of a cluster's vocabulary: resumable, paged,
    one field per request.

    Why one field per request rather than one aggregation per field in one
    request: the measured cost is per aggregation, not per round trip (8 to
    35 seconds for a page of 1,000 values), and a request carrying every
    field pays all of them before it can be stopped, checked or logged. One
    field at a time makes the budget enforceable between fields, lets
    progress be logged as it happens, and lets a build resume where it
    stopped. Each request also carries an ``exists`` filter on the field
    it reads, which is what makes the job-name read affordable: most
    documents have no job field.

    Fields are read JOB_NAME-first, because a message naming a tenant
    almost always carries the tenant fields on the same document (the page
    harvest covers it) while about three in four messages naming a job do
    not. If a build is interrupted, the valuable half is the part already
    done.

    **Every field is counted before it is paged.** One ``cardinality``
    request per field per slice (no paging, no sort) says roughly how many
    distinct values the field has in the slice, and a field over
    ``vocabulary.max`` is never paged. Without it, an id-shaped field - a
    per-request reference, say, with a fresh value on almost every document
    - was paged to the cap and *then* refused, which cost fifty-one
    requests and failed the whole slice; the slice was retried and failed
    the same way for ever, so no case ever ran. What happens to the field
    now depends on who chose it:

    * **the default field set** (no ``vocabulary.fields`` in the site map):
      the field is left out, the build carries on with the rest, and the
      decision is saved (``dropped``) so later slices and restarts do not
      ask again for :data:`VOCABULARY_OVER_CAP_S`. The cost is stated: that
      field's values stay readable in message text, and the VOCAB line is
      where a site sees it;
    * **a field the map lists itself**: the slice is refused, as before,
      with a message naming the field and saying to remove it or raise the
      cap. A site that named the field asked for it to be read, and reading
      most of it is not that.

    **Nothing is learnt from a partial read.** A field is committed to the
    build only when its last page has come back; a slice is committed to
    the index only when every field is done. An upstream error, a partial
    or misshapen reply, a listed field over ``vocabulary.max``, or the
    slice over ``vocabulary.budget_s`` leaves the index exactly as it was -
    including every slice already saved, which is the point of slicing: one
    bad day does not cost the twenty-nine good ones. A field left out is
    not a partial read of it: nothing it returned is kept.

    One instance covers one slice (:func:`next_vocabulary_slice` decides
    which), so the budget below is per slice, and ``requests`` and
    ``seconds`` are that slice's.
    """

    def __init__(self, config: ElasticConfig, covered_from: float, covered_until: float, *,
                 clock=None, over_cap: dict[str, Any] | None = None, probe: bool = True,
                 fields: Iterable[str] | None = None) -> None:
        self.config = config
        self.covered_from = covered_from
        self.covered_until = covered_until
        #: the fields this slice reads (``plan_vocabulary_slice`` decides);
        #: None: every vocabulary field of the map. The result covers
        #: exactly the fields read, and no other.
        self.only = None if fields is None else frozenset(fields)
        #: fields already known to be over the cap, from an earlier slice or
        #: an earlier run: field -> the count that decided it. They are not
        #: probed and not paged.
        self.remembered: dict[str, int] = {
            f: int((v or {}).get("count", 0)) for f, v in (over_cap or {}).items()}
        #: job names first: see the class docstring
        self.rules = [r for r in sorted(config.vocabulary_rules,
                                        key=lambda r: (r.type != "JOB_NAME", r.pattern))
                      if r.pattern not in self.remembered
                      and (self.only is None or r.pattern in self.only)]
        self.values: dict[str, list[str]] = {r.pattern: [] for r in self.rules}
        #: fields this slice found over the cap: field -> the count that
        #: decided it. The broker saves these, so the next slice skips them.
        self.dropped: dict[str, int] = {}
        self._clock = clock if clock is not None else time.monotonic
        self._t0 = self._clock()
        self._at = 0                      # index of the field being read
        self._after: dict | None = None   # composite after_key for that field
        #: measurement switch, set by nothing in the live path: with it off
        #: a field is paged straight away, which is what the build did
        #: before the probe existed. ``es-eval`` uses it for the "before"
        #: half of the oversized-field figure.
        self._probe = probe
        self._counting = probe            # the next request for this field is the probe
        self.requests = 0
        self.probes = 0
        self.seconds = 0.0
        self.failed: str | None = None

    # -- progress ----------------------------------------------------------

    def pending(self) -> bool:
        return self.failed is None and self._at < len(self.rules)

    @property
    def field(self) -> str | None:
        return self.rules[self._at].pattern if self._at < len(self.rules) else None

    def progress(self) -> dict:
        """Counts only, for the decision log and the VOCAB line."""
        out = {"fields_done": self._at, "fields_total": len(self.rules),
               "fields": [r.pattern for r in self.rules],
               "range": [_iso(self.covered_from), _iso(self.covered_until)],
               "field": self.field, "values": {f: len(v) for f, v in self.values.items() if v},
               "requests": self.requests, "probes": self.probes,
               "seconds": round(self.seconds, 1),
               "budget_s": self.config.vocabulary_budget_s}
        # field names and counts, never a value
        if self.dropped:
            out["over_cap"] = dict(self.dropped)
        if self.remembered:
            out["over_cap_remembered"] = dict(self.remembered)
        return out

    def take_dropped(self) -> dict[str, int]:
        """Fields found over the cap since this was last called, for the
        caller to save. Names and counts."""
        out, self.dropped = dict(self.dropped), {}
        self.remembered.update(out)
        return out

    # -- driving -----------------------------------------------------------

    def request(self) -> dict:
        """The next request for the field being read: its distinct count if
        it has not been counted yet, otherwise its next page. One field,
        one ``exists`` filter, no input from Claude and no value in it."""
        rule = self.rules[self._at]
        self.requests += 1
        if self._counting:
            self.probes += 1
            # precision_threshold at the cap (ES's own ceiling above that):
            # the count is at its most accurate exactly where the decision
            # is made, and it is one request with no paging behind it
            agg: dict[str, Any] = {VOCABULARY_COUNT_AGG: {"cardinality": {
                "field": rule.pattern,
                "precision_threshold": min(VOCABULARY_PRECISION_CEILING,
                                           max(1, self.config.vocabulary_max))}}}
        else:
            comp: dict[str, Any] = {
                "size": VOCABULARY_PAGE,
                "sources": [{VOCABULARY_SOURCE: {"terms": {"field": rule.pattern}}}],
            }
            if self._after is not None:
                comp["after"] = self._after
            agg = {f"{VOCABULARY_AGG}_0": {"composite": comp}}
        # ignore_unavailable: a configured pattern one cluster does not have
        # (no traces in EMEA) reads as no names, not as a failed build
        return {"params": {"index": ",".join(self.config.indices), "ignore_unavailable": True,
                           "body": {
            "size": 0, "track_total_hits": False,
            "query": {"bool": {"filter": [
                {"range": {self.config.time_field: {"gte": _iso(self.covered_from),
                                                    "lte": _iso(self.covered_until)}}},
                {"exists": {"field": rule.pattern}},
            ]}},
            "aggs": agg,
        }}}

    def feed(self, raw: Any) -> None:
        """Take one reply - a distinct count or a page. Raises
        :class:`Refused`; the index is untouched until the slice is whole."""
        rule = self.rules[self._at]
        aggs = self._aggregations(raw)
        if self._counting:
            self._take_count(rule, aggs)
        else:
            self._take_page(rule, aggs)
        self.seconds = self._clock() - self._t0
        if self.pending() and self.seconds > self.config.vocabulary_budget_s:
            raise self._fail("vocabulary", (
                f"reading one slice of the name vocabulary passed "
                f"{self.config.vocabulary_budget_s:g}s (vocabulary.budget_s, which is per "
                f"slice) after {self.requests} requests and "
                f"{self._at} of {len(self.rules)} fields"))

    def _aggregations(self, raw: Any) -> dict:
        klass = error_class(raw) if isinstance(raw, dict) else None
        if klass is not None:
            raise self._fail("upstream_error", f"upstream error: {klass}")
        if not isinstance(raw, dict) or raw.get("isRunning") is True \
                or raw.get("isPartial") is True:
            raise self._fail("vocabulary", "the name vocabulary could not be read from the "
                                           "cluster")
        body = raw.get("rawResponse", raw)
        aggs = body.get("aggregations") if isinstance(body, dict) else None
        if not isinstance(aggs, dict) or body.get("timed_out") is True:
            raise self._fail("vocabulary", "the name vocabulary reply was incomplete")
        return aggs

    def _next_field(self) -> None:
        self._at += 1
        self._after = None
        self._counting = self._probe

    def _take_count(self, rule: FieldRule, aggs: dict) -> None:
        """One distinct count. Over the cap, the field is never paged."""
        node = aggs.get(VOCABULARY_COUNT_AGG)
        value = node.get("value") if isinstance(node, dict) else None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise self._fail("vocabulary", "the name vocabulary count was not the shape it "
                                           "was asked for")
        count = int(value)
        cap = self.config.vocabulary_max
        listed = self.config.vocabulary_fields is not None
        # The count is approximate, so the margin decides what "near the
        # cap" means - and it is applied in whichever direction keeps the
        # build running. A default field within the margin is left out (the
        # build carries on); a listed field within it is paged, because
        # there "over the cap" means refusing the slice and the exact
        # page-time count should be what does that.
        over = count * (1 - VOCABULARY_PROBE_MARGIN) > cap if listed \
            else count * (1 + VOCABULARY_PROBE_MARGIN) > cap
        if over:
            self._over_cap(rule, count, approximate=True)
            return
        self._counting = False

    def _over_cap(self, rule: FieldRule, count: int, *, approximate: bool) -> None:
        """A field with more distinct values than ``vocabulary.max``."""
        cap = self.config.vocabulary_max
        about = f"about {count}" if approximate else f"more than {cap}"
        if self.config.vocabulary_fields is not None:
            # the map asked for this field by name: reading most of it is
            # not what it asked for
            raise self._fail("vocabulary", (
                f"{rule.pattern} has {about} distinct values in the range read, over the "
                f"vocabulary.max cap of {cap}, and the site map lists {rule.pattern} in "
                f"vocabulary.fields; remove it from vocabulary.fields (its values then stay "
                f"readable in message text) or raise vocabulary.max"))
        # the default field set: leave it out, carry on, and remember it
        self.dropped[rule.pattern] = count
        self.values.pop(rule.pattern, None)
        self._next_field()

    def _take_page(self, rule: FieldRule, aggs: dict) -> None:
        agg = aggs.get(f"{VOCABULARY_AGG}_0")
        buckets = agg.get("buckets") if isinstance(agg, dict) else None
        if not isinstance(buckets, list):
            raise self._fail("vocabulary", "the name vocabulary reply was incomplete")
        got = self.values[rule.pattern]
        for b in buckets:
            key = b.get("key") if isinstance(b, dict) else None
            value = key.get(VOCABULARY_SOURCE) if isinstance(key, dict) else None
            if not isinstance(value, str):
                raise self._fail("vocabulary", "the name vocabulary reply was not the shape "
                                               "it was asked for")
            got.append(value)
        if len(got) > self.config.vocabulary_max:
            # the exact count, and the backstop under the approximate one:
            # a field the probe put under the cap, or a probe that was
            # never asked for, is still never read past it
            self._over_cap(rule, len(got), approximate=False)
            return
        after = agg.get("after_key")
        if len(buckets) < VOCABULARY_PAGE or not isinstance(after, dict):
            self._next_field()       # this field is read whole
        else:
            self._after = after

    def _fail(self, code: str, message: str) -> Refused:
        self.failed = code
        return Refused(code, f"the name vocabulary build failed: {message}")

    def result(self) -> ClusterVocabulary:
        """What was read, once every field is done. Never called on a
        failed or unfinished build."""
        if self.pending() or self.failed:
            raise Refused("vocabulary", "the name vocabulary was not read whole")
        self.seconds = self._clock() - self._t0
        return ClusterVocabulary(self.covered_from, self.covered_until, time.time(),
                                 {f: list(v) for f, v in self.values.items()})


def _iso(t: float) -> str:
    """An epoch instant as the UTC timestamp Elasticsearch parses."""
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


_ALNUM = re.compile(r"[A-Za-z0-9]")


def log_vocabulary_only(value: Any) -> bool:
    """A value made of ``pipeline.LOG_VOCABULARY`` words and nothing else
    alphanumeric ("Info", "ERROR", "Warning - Failed"). "Info Systems" and
    "Error42" are not."""
    if not isinstance(value, str) or not pipeline._WORD.search(value):
        return False
    rest = pipeline._WORD.sub(lambda m: "" if pipeline.is_log_word(m.group(0)) else m.group(0),
                              value)
    return not _ALNUM.search(rest)


_DROP = object()


class _KeepStr(str):
    """A string in a keep position (a keep-field leaf, a keep bucket key,
    a hit's ``_index``), marked between the rewrite and the leak check so
    the sweep and the check apply the keep rule. Never leaves the
    scrubber: :meth:`EsScrubber._unmark` turns it back into a str."""

    __slots__ = ()


def _keep_mark(value: Any) -> Any:
    return _KeepStr(value) if isinstance(value, str) else value


def _sub_aggs(bucket: dict) -> dict:
    return {k: v for k, v in bucket.items()
            if k not in {"key", "key_as_string", "doc_count", "from", "to", "from_as_string",
                         "to_as_string"} and isinstance(v, dict)}

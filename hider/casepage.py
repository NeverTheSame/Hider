"""The case page: one local page that shows a case from both sides.

    python -m hider case            # http://127.0.0.1:8791/?k=<one-time key>

Left, what the research session sees and does: the question as it was
sent, every tool call with the arguments it typed, every reply it
received, its answer. Right, what Hider knows about the same things: the
real value behind each label and the real name behind each alias, in the
same place on the same line.

Nothing new crosses to the session. This process is a client of the bridge
like ``es-research`` is: it opens the case over the bridge's socket, starts
Claude Code with the same restricted launch, and reads Claude Code's own
stream of steps. The right-hand side is made here, from the case's label
table (``session.json``, the file ``unmask`` already reads) and the site
map's aliases. A raw reply still never leaves the bridge.

Standard library only, loopback only, one self-contained page with no
external script, font or CDN. Because the page shows real values, every
request needs the key printed at start and a loopback ``Host``.

Two modes. ``demo`` runs the whole path against the synthetic Kibana of
``es-eval`` (invented customers, no sign-in). ``real`` uses the machine's
site map and the bridge ``es-login`` starts.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import elastic, esalias, esbridge, esmcp, espreflight, localcfg, research
from .casepage_html import PAGE

DEFAULT_PORT = 8791
#: per question, unless the page sets another
DEFAULT_BUDGET_USD = 3.0
#: where "Save this case" writes; under ``out/``, which is never committed
SAVED = Path(__file__).resolve().parent.parent / "out" / "cases"
_TOOL_PREFIX = f"mcp__{esmcp.SERVER_NAME}__"
_SERVING = ("ready", "stale", "extending")
_CASE_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
       "connect-src 'self'; img-src data:; form-action 'none'; base-uri 'none'")


# ---------------------------------------------------------------------------
# Both sides of one text
# ---------------------------------------------------------------------------


def pretty(text: str) -> str:
    """A tool reply as a person reads it: indented JSON, with the line
    breaks inside a message (a stack trace) shown as line breaks. The same
    text is shown on both sides, so the two stay line for line."""
    try:
        obj = json.loads(text)
    except (TypeError, ValueError):
        return text if isinstance(text, str) else str(text)
    out = json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True)
    return out.replace("\\n", "\n      ").replace("\\t", "  ").replace("\\r", "")


def reveal(text: str, mapping: dict[str, str],
           names: "esalias.Translator | None" = None, *, prose: bool = False) -> list[dict]:
    """``text`` as Hider knows it: plain runs, and for each label or alias
    that stands in it the real value behind it.

    ``[{"t": "plain"}, {"l": "<Org-01>", "v": "Contoso Ltd", "k": "Org"}, ...]``
    The page draws the left side from ``t`` and ``l`` and the right side
    from ``t`` and ``v``, so a value Hider did not hide looks the same on
    both sides: that is what a person watching is looking for.

    An alias is often an ordinary word (``job``, ``text``), so it is a name
    only where a name stands: a whole quoted string in a tool call or a
    reply, and in ``prose`` (a question, an answer) a cluster or index
    alias as a whole word, a field alias only between quotes or backticks.
    ``"job-step"`` in a document is data, not the field ``job``."""
    if not isinstance(text, str) or not text:
        return []
    table: dict[str, tuple[str, str]] = {}
    parts: list[str] = []
    labels = [k for k in mapping if k in text]
    for label in labels:
        kind = label[1:].rsplit("-", 1)[0] if label.startswith("<") else "name"
        table[label] = (mapping[label], kind.replace("_", " "))
    if labels:
        parts.append(r"(?<![A-Za-z0-9_])(?:"
                     + "|".join(re.escape(k) for k in sorted(labels, key=len, reverse=True))
                     + r")(?![A-Za-z0-9_])")
    if names is not None:
        quoted, bare = [], []
        for kind, alias, real in names.aliases():
            if alias in table or alias not in text:
                continue
            table[alias] = (real, kind)
            (bare if prose and kind != "field" else quoted).append(alias)
        if quoted:
            q = "[\"'`]" if prose else '"'
            parts.append("(?<=" + q + ")(?:" + "|".join(map(re.escape, sorted(quoted, key=len, reverse=True)))
                         + ")(?=" + q + ")")
        if bare:
            parts.append(r"(?<![A-Za-z0-9_.-])(?:" + "|".join(map(re.escape, sorted(bare, key=len, reverse=True)))
                         + r")(?![A-Za-z0-9_-])")
    if not parts:
        return [{"t": text}]
    rx = re.compile("|".join(parts))
    out: list[dict] = []
    cur = 0
    for m in rx.finditer(text):
        if m.start() > cur:
            out.append({"t": text[cur:m.start()]})
        value, kind = table[m.group(0)]
        out.append({"l": m.group(0), "v": value, "k": kind})
        cur = m.end()
    if cur < len(text):
        out.append({"t": text[cur:]})
    return out


def mask_question(text: str, mapping: dict[str, str], masking: dict[str, str]) -> tuple[str, int]:
    """A question with every value the case holds replaced by the label the
    bridge issued for it. The page mints no label of its own: a word that
    only stands inside a held value is left as written, because a label the
    bridge never issued is refused as unknown the moment the session uses it."""
    masked, _extra, hidden = research.mask_prompt(
        text, masking, None, "\n".join([*mapping, *masking.values()]))
    return masked, hidden


def name_parts(text: str, masking: dict[str, str], seeded: list[str]) -> list[str]:
    """Words of a question that are one word of a seeded name (the customer,
    a name the engineer added) and are not a value the case already holds:
    longest first, ordinary words left out. A word that only stands inside
    a learnt name (a job, a service) is not one of these: it is left as
    written, and the grammar decides what a phrase may hold."""
    known = {v.strip().casefold() for v in masking.values()}
    out: list[str] = []
    for w in sorted(set(research._WORDS.findall(research._outside_labels(text))),
                    key=lambda w: (-len(w), w)):
        if (len(w) < 3 or w.isdigit() or research._is_common(w.lower()) or w.casefold() in known
                or w.casefold() in {x.casefold() for x in out}):
            continue
        if any(research._has_word(v, w) for v in seeded):
            out.append(w)
    return out


def _result_text(content: Any) -> str:
    """The text of a tool result in Claude Code's stream: a string, or a
    list of content blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text")
    return ""


def stream_events(line: str) -> list[dict]:
    """One line of ``claude -p --output-format stream-json`` as the page's
    own events: ``say`` (text between steps), ``call`` (a tool call with
    its arguments), ``result`` (what came back), ``answer`` (the end). A
    line that is not one of these is nothing: the format has other lines
    and may grow more."""
    try:
        msg = json.loads(line)
    except ValueError:
        return []
    if not isinstance(msg, dict):
        return []
    kind = msg.get("type")
    out: list[dict] = []
    blocks = (msg.get("message") or {}).get("content") if isinstance(msg.get("message"), dict) else None
    if kind == "assistant" and isinstance(blocks, list):
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and str(b.get("text") or "").strip():
                out.append({"kind": "say", "text": b["text"]})
            elif b.get("type") == "tool_use":
                name = str(b.get("name") or "")
                out.append({"kind": "call", "id": b.get("id"),
                            "tool": name[len(_TOOL_PREFIX):] if name.startswith(_TOOL_PREFIX) else name,
                            "args": b.get("input") if isinstance(b.get("input"), dict) else {}})
    elif kind == "user" and isinstance(blocks, list):
        for b in blocks:
            if isinstance(b, dict) and b.get("type") == "tool_result":
                out.append({"kind": "result", "id": b.get("tool_use_id"),
                            "error": bool(b.get("is_error")),
                            "text": _result_text(b.get("content"))})
    elif kind == "result":
        out.append({"kind": "answer", "text": str(msg.get("result") or ""),
                    "error": bool(msg.get("is_error")) or msg.get("subtype") not in (None, "success"),
                    "cost": msg.get("total_cost_usd"),
                    "blocked": len(msg.get("permission_denials") or [])})
    return out


# ---------------------------------------------------------------------------
# The demo: the synthetic Kibana, a bridge in this process
# ---------------------------------------------------------------------------


class Demo:
    """Everything ``es-research --stub`` builds, kept alive for the page:
    invented documents, a stub Kibana, a bridge on a thread, cases in a
    throwaway directory. The site map is the example one with a few
    aliases added, so the demo shows names being replaced as well."""

    CLUSTER = "stub"

    def __init__(self, docs: int = 300):
        from . import eseval

        self.fixture = eseval.generate(docs=docs)
        esbridge.clock = eseval.NOW.timestamp     # the fixture's clock
        cfg0 = elastic.load(elastic.EXAMPLE)
        self.stub = eseval.StubKibana(eseval.StubEngine(self.fixture, cfg0.indices),
                                      cookie="sid=synthetic-demo").start()
        # a socket path must fit in 104 bytes; the default temp root on macOS is long
        self.base = Path(tempfile.mkdtemp(prefix="hcp-",
                                          dir="/tmp" if Path("/tmp").is_dir() else None))
        raw = json.loads(elastic.EXAMPLE.read_text())
        raw["clusters"] = {self.CLUSTER: {"kibana": self.stub.url}}
        raw["profile_dir"] = str(self.base / "profile")
        role = {"labels.tenant_name": "tenant", "labels.tenant_full_name": "tenant_full",
                "labels.resource_name": "resource", "job.name": "job", "message": "text"}
        raw["aliases"] = {
            "clusters": {self.CLUSTER: "c1"},
            "indices": {p: f"logs{n}" for n, p in enumerate(raw["indices"], 1)},
            "fields": {p: role.get(p, True) for p in raw["fields"]},
        }
        self.config = elastic.parse(raw, source="demo")
        self.sessions = self.base / "cases"
        profile = esbridge.prepare_profile_dir(self.config.profile_dir)
        self.socket = esbridge.broker_socket(profile)
        self.broker = esbridge.Broker(self.config,
                                      lambda: esbridge.UrllibTransport(self.stub.cookie),
                                      sessions_dir=self.sessions)
        self.thread = threading.Thread(target=self.broker.serve, args=(self.socket,), daemon=True)
        self.thread.start()
        for _ in range(250):
            if esbridge.broker_running(self.socket):
                break
            time.sleep(0.02)
        self.client().call("vocabulary", cluster=self.CLUSTER, build=True)

    def client(self, timeout: float = 60) -> esbridge.BrokerClient:
        return esbridge.BrokerClient(self.socket, timeout=timeout)

    def stop(self) -> None:
        self.broker.stopping = True
        self.thread.join(10)
        self.stub.stop()
        shutil.rmtree(self.base, ignore_errors=True)


# ---------------------------------------------------------------------------
# One open case
# ---------------------------------------------------------------------------


class Case:
    """An open case: its bridge token, the one Claude Code conversation it
    holds, and the two-sided record, in memory."""

    def __init__(self, name: str, opened: dict, launch: esmcp.Launch, session_json: Path):
        self.name = name
        self.token = opened["token"]
        self.seeded = [list(x) for x in opened.get("seeded") or []]
        self.launch = launch
        self.session_json = session_json
        self.conversation = str(uuid.uuid4())
        self.where: str | None = None     # the cluster, as the session knows it
        self.many_clusters = False
        self.asked = 0
        self.busy = False
        self.cost = 0.0
        self.events: list[dict] = []
        self.proc: subprocess.Popen | None = None
        self.hold = False
        self.lock = threading.Lock()

    def add(self, event: dict) -> None:
        with self.lock:
            event["seq"] = len(self.events) + 1
            event["at"] = round(time.time(), 3)
            self.events.append(event)

    def mapping(self) -> dict[str, str]:
        return esmcp._read_mapping(self.session_json)


class App:
    """What the page talks to. One case at a time."""

    def __init__(self, *, claude: str = "claude", demo_docs: int = 300):
        self.key = secrets.token_urlsafe(24)
        self.claude = claude
        self.demo_docs = demo_docs
        self.mode: str | None = None
        self.demo: Demo | None = None
        self.config: elastic.ElasticConfig | None = None
        self.cluster: str | None = None
        self.sessions: Path = elastic.SESSIONS
        self.socket: Path | None = None
        self.signin: dict = {"state": "idle", "message": ""}
        self.case: Case | None = None
        self.lock = threading.Lock()

    # -- settings ----------------------------------------------------------

    def settings(self) -> dict:
        """What the machine is set up with, as the page shows it: whether a
        site map and a profile are named, and the clusters by the names the
        engineer knows. Paths and cluster names are the engineer's own."""
        out: dict[str, Any] = {"elastic": None, "profile": None, "clusters": [], "error": None}
        try:
            local = localcfg.settings()
            out["elastic"] = (os.environ.get(elastic.ENV)
                              or (local.get("elastic") if isinstance(local.get("elastic"), str)
                                  else ("in hider.local.json" if local.get("elastic") else None)))
            out["profile"] = os.environ.get("HIDER_PROFILE") or local.get("profile")
            cfg = elastic.active()
        except (RuntimeError, elastic.ConfigError) as e:
            out["error"] = str(e)
            return out
        if cfg is not None:
            names = esalias.Translator.of(cfg)
            out["clusters"] = [{"name": c.name,
                                "alias": names.cluster_out(c.name) if names else c.name}
                               for c in cfg.clusters]
            out["aliases"] = esalias.state(cfg)
        return out

    def save_settings(self, site_map: str, profile: str) -> dict:
        """Write the two paths into ``hider.local.json`` (0600), keeping
        everything else in it. A path that does not load is refused and
        nothing is written."""
        new: dict[str, str] = {}
        for key, value in (("elastic", site_map), ("profile", profile)):
            value = (value or "").strip()
            if not value:
                continue
            path = Path(value).expanduser()
            if not path.is_file():
                raise elastic.Refused("bad_request", f"{key}: no file at that path")
            new[key] = str(path)
        if "elastic" in new:
            try:
                elastic.load(new["elastic"])
            except elastic.ConfigError as e:
                raise elastic.Refused("bad_request", f"the site map does not load: {e}") from e
        if "profile" in new:
            from . import profiles
            try:
                profiles.load(new["profile"])
            except profiles.ProfileError as e:
                raise elastic.Refused("bad_request", f"the profile does not load: {e}") from e
        target = Path(os.environ.get(localcfg.ENV) or localcfg.DEFAULT).expanduser()
        current = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}
        if "elastic" in new and isinstance(current.get("elastic"), dict):
            # a site map written into the file itself is somebody's work; a
            # path typed into a page never replaces it
            raise elastic.Refused(
                "bad_request", "hider.local.json already holds a site map of its own; this page "
                "does not replace it. Start the page with HIDER_ELASTIC set to the other file")
        current.update(new)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(current, f, indent=2)
        os.chmod(target, 0o600)
        from . import profiles
        localcfg.settings.cache_clear()
        profiles.active.cache_clear()
        return self.settings()

    # -- the bridge ----------------------------------------------------------

    def client(self, timeout: float = 60) -> esbridge.BrokerClient:
        if self.mode == "demo" and self.demo is not None:
            return self.demo.client(timeout)
        if self.socket is None:
            raise elastic.Refused("bad_request", "sign in first")
        return esbridge.BrokerClient(self.socket, timeout=timeout)

    def start_demo(self) -> None:
        with self.lock:
            if self.case is not None:
                raise elastic.Refused("bad_request", "close the open case first")
            if self.demo is None:
                self.demo = Demo(self.demo_docs)
            self.mode, self.config = "demo", self.demo.config
            self.cluster, self.sessions = Demo.CLUSTER, self.demo.sessions
            self.signin = {"state": "signed_in", "message": "synthetic cluster, no sign-in"}

    def start_real(self, cluster: str, timeout: float = 600.0) -> None:
        """Sign a cluster in, as ``es-login`` does: start the bridge if it
        is not running, and have it open its Chrome window. Returns at
        once; the page polls :meth:`state`."""
        with self.lock:
            if self.case is not None:
                raise elastic.Refused("bad_request", "close the open case first")
            try:
                cfg = elastic.active()
            except (RuntimeError, elastic.ConfigError) as e:
                raise elastic.Refused("bad_request", str(e)) from e
            if cfg is None or cfg.cluster(cluster) is None:
                raise elastic.Refused("bad_cluster", "pick one of the clusters of the site map")
            if self.signin["state"] in ("starting", "waiting"):
                raise elastic.Refused("busy", "a sign-in is already under way")
            self.mode, self.config, self.cluster = "real", cfg, cluster
            self.sessions = elastic.SESSIONS
            self.socket = esbridge.broker_socket(cfg.profile_dir)
            self.signin = {"state": "starting", "message": "starting the bridge"}

        def work() -> None:
            try:
                if not esbridge.broker_running(self.socket):
                    esbridge.spawn_broker(self.socket, [])
                self.signin = {"state": "waiting",
                               "message": "sign in to Kibana in the window that opened"}
                reply = esbridge.BrokerClient(self.socket, timeout=timeout + 60).call(
                    "login", cluster=cluster, timeout=timeout)
                if reply.get("signed_in"):
                    self.signin = {"state": "signed_in", "message": "signed in",
                                   "profile": reply.get("profile"), "names": reply.get("names")}
                else:
                    self.signin = {"state": "failed", "message": "the sign-in did not finish"}
            except elastic.Refused as e:
                self.signin = {"state": "failed", "message": f"{e.code}: {e.message}"}
            except Exception as e:  # the bridge did not start, the socket went away
                self.signin = {"state": "failed", "message": type(e).__name__}

        threading.Thread(target=work, daemon=True).start()

    def vocabulary(self) -> dict:
        """How far the bridge has read the cluster's names, as counts."""
        if self.mode is None or self.signin.get("state") != "signed_in":
            return {"state": "none"}
        try:
            v = self.client(10).call("vocabulary", cluster=self.cluster)["vocabulary"]
        except elastic.Refused as e:
            return {"state": "busy" if e.code == "busy" else "unknown", "message": e.code}
        except Exception:
            return {"state": "unknown"}
        return {"state": v.get("state"), "serving": v.get("state") in _SERVING,
                "days": v.get("covered_days") or v.get("days"),
                "of_days": getattr(self.config, "vocabulary_days", None)}

    def tenants(self, query: str, limit: int = 20) -> list[str]:
        """Names the bridge already read from the cluster that contain
        ``query``: organisation fields of the saved vocabulary. Read from
        the file on this machine; nothing is asked of the cluster and
        nothing goes to a session."""
        q = (query or "").strip().casefold()
        if len(q) < 2 or self.config is None or self.cluster is None:
            return []
        path = Path(self.sessions) / elastic.VocabularyIndex.FILENAME
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        fields = (((raw.get("clusters") or {}).get(self.cluster) or {}).get("fields") or {})
        found: list[str] = []
        seen: set[str] = set()
        for field, values in sorted(fields.items()):
            rule = self.config.rule(field)
            if rule is None or rule.type != "ORG_NAME" or not isinstance(values, list):
                continue
            for v in values:
                if isinstance(v, str) and q in v.casefold() and v.casefold() not in seen:
                    seen.add(v.casefold())
                    found.append(v)
        found.sort(key=lambda v: (not v.casefold().startswith(q), len(v), v.casefold()))
        return found[:limit]

    # -- a case ------------------------------------------------------------------

    def stops(self) -> list[str]:
        """The short form of es-preflight for the signed-in cluster: what
        stays readable there, as the lines es-research prints."""
        try:
            pf = self.client(30).call("preflight", probes=False, cluster=self.cluster)["preflight"]
        except Exception:
            return []
        short, stops = espreflight.short_form(pf)
        return list(short) if stops else []

    def open_case(self, name: str, customer: str, extra: list[str], accept: bool = False) -> dict:
        with self.lock:
            if self.case is not None:
                raise elastic.Refused("bad_request", "a case is already open; close it first")
            if self.signin.get("state") != "signed_in" or self.config is None:
                raise elastic.Refused("bad_request", "sign in first")
            if not isinstance(name, str) or not _CASE_RE.match(name):
                raise elastic.Refused("bad_request",
                                      "a case name is 1-64 letters, digits, '.', '_' or '-'")
            terms = [t.strip() for t in [customer, *extra] if isinstance(t, str) and t.strip()]
            if not terms:
                raise elastic.Refused("bad_request", "pick the customer first")
            stops = self.stops()
            if stops and not accept:
                raise elastic.Refused("readable_findings", "\n".join(stops))
            opened = self.client(120).call("open_case", case=name, terms=terms, tier2="classifier")
            session_json = Path(self.sessions) / name / "session.json"
            launch = esmcp.prepare_launch(opened["url"], opened["token"], config=self.config,
                                          session_json=session_json)
            self.case = Case(name, opened, launch, session_json)
            names = esalias.Translator.of(self.config)
            where = names.cluster_out(self.cluster) if names and self.cluster else self.cluster
            self.case.where = where
            self.case.many_clusters = len(self.config.clusters) > 1
            self.case.add({"kind": "opened", "case": name, "mode": self.mode, "where": where,
                           "seeded": [{"label": lab, "type": typ, "value": val}
                                      for (lab, typ), val in zip(self.case.seeded, terms)]})
            return {"case": name}

    def ask(self, text: str, budget: float = DEFAULT_BUDGET_USD) -> None:
        case = self.case
        if case is None:
            raise elastic.Refused("bad_request", "open a case first")
        if not isinstance(text, str) or not text.strip():
            raise elastic.Refused("bad_request", "type a question")
        with case.lock:
            if case.busy:
                raise elastic.Refused("busy", "the session is still working on the last question")
            case.busy = True
        try:
            mapping = case.mapping()
            masking = esmcp._read_mapping(case.session_json, for_masking=True)
            findings = esmcp.prompt_findings(
                text, mapping, seedable=esmcp.seedable_types(self.config),
                shapes=esmcp.config_shapes(self.config), known=False,
                names=esalias.prompt_names(self.config))
            if findings:
                case.add({"kind": "refused", "text": text, "reasons": findings})
                case.busy = False
                return
            parts = name_parts(mask_question(text, mapping, masking)[0], masking,
                               [masking[lab] for lab, _typ in case.seeded if lab in masking])
            if parts:
                # a word of the customer's own name, typed alone: the bridge
                # gives it a label of its own (the human step, es-seed), so
                # the session can use that label and never reads the word
                seeded = self.client(60).call("seed_case", case=case.name, terms=parts)["seeded"]
                labels = [r.get("label") if isinstance(r, dict) else r[0] for r in seeded]
                case.add({"kind": "hidden", "value": ", ".join(parts), "labels": labels,
                          "seen_before": 0, "from_question": True})
                mapping = case.mapping()
                masking = esmcp._read_mapping(case.session_json, for_masking=True)
            masked, hidden = mask_question(text, mapping, masking)
        except Exception:
            case.busy = False
            raise
        if not case.asked and case.many_clusters and case.where:
            # the site map lists every cluster; only this one is signed in
            masked = (f"(This case runs on cluster {case.where}. Use cluster {case.where} "
                      f"in every tool call.)\n\n{masked}")
        names = esalias.Translator.of(self.config)
        case.add({"kind": "ask", "text": masked, "sides": reveal(masked, mapping, names, prose=True),
                  "hidden": hidden})
        argv = esmcp.claude_argv(
            case.launch.mcp_config, masked, max_budget_usd=budget, settings=case.launch.settings,
            stream=True, session_id=None if case.asked else case.conversation,
            resume=case.conversation if case.asked else None)
        argv[0] = self.claude
        case.asked += 1
        threading.Thread(target=self._run, args=(case, argv), daemon=True).start()

    def _run(self, case: Case, argv: list[str]) -> None:
        names = esalias.Translator.of(self.config)
        t0 = time.time()
        answered = False
        try:
            proc = subprocess.Popen(argv, cwd=case.launch.workspace,
                                    env=esmcp.claude_env(config=self.config),
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, bufsize=1)
            case.proc = proc
            assert proc.stdout is not None
            for line in proc.stdout:
                for ev in stream_events(line):
                    mapping = case.mapping()    # labels minted by the reply just sent are in it
                    if ev["kind"] == "call":
                        shown = json.dumps(ev["args"], indent=2, ensure_ascii=False, sort_keys=True)
                        ev["sides"] = reveal(shown, mapping, names)
                    elif ev["kind"] == "result":
                        ev["sides"] = reveal(pretty(ev.pop("text")), mapping, names)
                    elif ev["kind"] == "say":
                        ev["sides"] = reveal(ev.pop("text"), mapping, names, prose=True)
                    elif ev["kind"] == "answer":
                        answered = True
                        ev["sides"] = reveal(ev.pop("text"), mapping, names, prose=True)
                        ev["seconds"] = round(time.time() - t0, 1)
                        if isinstance(ev.get("cost"), (int, float)):
                            case.cost += float(ev["cost"])
                        ev["case_cost"] = round(case.cost, 4)
                    case.add(ev)
            rc = proc.wait()
            if not answered:
                # Claude Code's own words about why it stopped: its login,
                # a flag it does not know. Never a tool result.
                tail = (proc.stderr.read() if proc.stderr else "")[-400:].strip()
                case.add({"kind": "failed", "code": rc,
                          "message": tail or "Claude Code ended without an answer"})
        except FileNotFoundError:
            case.add({"kind": "failed", "code": 127,
                      "message": "Claude Code is not installed or not on PATH (the `claude` command)"})
        except Exception as e:
            case.add({"kind": "failed", "code": -1, "message": type(e).__name__})
        finally:
            case.proc = None
            case.busy = False

    def hide(self, text: str) -> dict:
        """A name the person saw readable: seeded into the open case, the
        existing human step (``es-seed``). What the session already received
        cannot be taken back; the page says so."""
        case = self.case
        if case is None:
            raise elastic.Refused("bad_request", "open a case first")
        value = (text or "").strip()
        if not 0 < len(value) <= 128:
            raise elastic.Refused("bad_request", "select up to 128 characters")
        seeded = self.client(60).call("seed_case", case=case.name, terms=[value])["seeded"]
        seen = sum(1 for ev in case.events for s in ev.get("sides") or []
                   if "t" in s and value.casefold() in s["t"].casefold())
        labels = [r.get("label") if isinstance(r, dict) else r[0] for r in seeded]
        case.add({"kind": "hidden", "value": value, "labels": labels, "seen_before": seen})
        return {"labels": labels, "seen_before": seen}

    def set_hold(self, on: bool) -> bool:
        """The hold switch: with it on, the bridge keeps every reply of
        this case back until :meth:`release`."""
        case = self.case
        if case is None:
            raise elastic.Refused("bad_request", "open a case first")
        case.hold = bool(self.client(30).call("hold_case", case=case.name, on=bool(on))["hold"])
        case.add({"kind": "hold", "on": case.hold})
        return case.hold

    def held(self) -> dict | None:
        """The reply that waits for a decision, from both sides, or None."""
        case = self.case
        if case is None or not case.hold:
            return None
        try:
            held = self.client(10).call("held", case=case.name).get("held")
        except Exception:      # the bridge is mid-search: nothing waits yet
            return None
        if not held:
            return None
        names = esalias.Translator.of(self.config)
        return {"id": held["id"], "tool": held["tool"],
                "waited": round(max(0.0, time.time() - float(held["since"])), 1),
                "limit": esbridge.HOLD_TIMEOUT_S,
                "sides": reveal(pretty(held["text"]), case.mapping(), names)}

    def release(self, hold_id: Any, send: bool) -> None:
        case = self.case
        if case is None:
            raise elastic.Refused("bad_request", "open a case first")
        self.client(30).call("release", case=case.name, id=hold_id, send=bool(send))
        case.add({"kind": "released" if send else "withheld", "id": hold_id})

    def save_case(self) -> str:
        """The two-sided record, real values included, to a private file.
        Only when the person asks."""
        case = self.case
        if case is None:
            raise elastic.Refused("bad_request", "open a case first")
        SAVED.mkdir(parents=True, exist_ok=True)
        os.chmod(SAVED, 0o700)
        path = SAVED / f"{case.name}-{time.strftime('%Y%m%d-%H%M%S')}.json"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"case": case.name, "mode": self.mode, "saved": time.strftime("%Y-%m-%dT%H:%M:%S"),
                       "events": case.events}, f, ensure_ascii=False, indent=1)
        return str(path)

    def close_case(self) -> None:
        with self.lock:
            case, self.case = self.case, None
        if case is None:
            return
        if case.proc is not None:
            try:
                case.proc.terminate()   # the exact process this page started
            except OSError:
                pass
        try:
            self.client(30).call("close_case", token=case.token)
        except Exception:
            pass
        case.launch.cleanup()
        forget_conversation(case.conversation)

    def state(self) -> dict:
        case = self.case
        return {"mode": self.mode, "cluster": self.cluster, "signin": self.signin,
                "vocabulary": self.vocabulary() if case is None else {"state": "in_case"},
                "demo_tenants": ([t.name for t in self.demo.fixture.tenants[:6]]
                                 if self.mode == "demo" and self.demo else []),
                "case": None if case is None else {
                    "name": case.name, "busy": case.busy, "events": len(case.events),
                    "hold": case.hold,
                    "cost": round(case.cost, 4), "asked": case.asked}}

    def stop(self) -> None:
        self.close_case()
        if self.demo is not None:
            self.demo.stop()
            self.demo = None


def forget_conversation(conversation: str) -> int:
    """Delete the file Claude Code kept for a case's conversation. It holds
    what the session saw (labels, aliases), and the case is over."""
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    n = 0
    if root.is_dir() and re.fullmatch(r"[0-9a-f-]{36}", conversation):
        for path in root.glob(f"*/{conversation}.jsonl"):
            try:
                path.unlink()
                n += 1
                if not any(path.parent.iterdir()):
                    path.parent.rmdir()
            except OSError:
                pass
    return n


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


def make_handler(app: App, port_holder: list[int]):
    class Handler(BaseHTTPRequestHandler):
        server_version = "hider-case"

        def log_message(self, fmt, *args):  # no paths, bodies or values in the console
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: Any) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _allowed(self, key: str | None) -> bool:
            # a page on another site cannot read this one (no CORS) and cannot
            # name it by a rebinding host either
            host = (self.headers.get("Host") or "").lower()
            port = port_holder[0]
            if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                return False
            if self.headers.get("Origin") not in (None, f"http://{host}"):
                return False
            return isinstance(key, str) and secrets.compare_digest(key, app.key)

        def do_GET(self):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            if url.path == "/":
                if not self._allowed((q.get("k") or [None])[0]):
                    return self._send(403, b"this page needs the address printed in the terminal",
                                      "text/plain; charset=utf-8")
                return self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            if not self._allowed(self.headers.get("X-Hider-Key")):
                return self._json(403, {"error": "forbidden"})
            try:
                if url.path == "/api/state":
                    return self._json(200, {**app.state(), "settings": app.settings()})
                if url.path == "/api/events":
                    case = app.case
                    since = int((q.get("since") or ["0"])[0])
                    events = [] if case is None else case.events[since:]
                    return self._json(200, {"events": events,
                                            "busy": bool(case and case.busy),
                                            "hold": bool(case and case.hold),
                                            "held": app.held(),
                                            "cost": 0 if case is None else round(case.cost, 4)})
                if url.path == "/api/tenants":
                    return self._json(200, {"names": app.tenants((q.get("q") or [""])[0])})
            except elastic.Refused as e:
                return self._json(400, {"error": e.code, "message": e.message})
            except Exception as e:
                return self._json(500, {"error": "failed", "message": type(e).__name__})
            self._json(404, {"error": "not found"})

        def do_POST(self):
            url = urlparse(self.path)
            if not self._allowed(self.headers.get("X-Hider-Key")):
                return self._json(403, {"error": "forbidden"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if 0 <= n <= 1_000_000 else None
            except ValueError:
                body = None
            if not isinstance(body, dict):
                return self._json(400, {"error": "bad_request", "message": "a JSON object"})
            try:
                if url.path == "/api/settings":
                    return self._json(200, app.save_settings(str(body.get("elastic") or ""),
                                                             str(body.get("profile") or "")))
                if url.path == "/api/demo":
                    app.start_demo()
                    return self._json(200, {"ok": True})
                if url.path == "/api/signin":
                    app.start_real(str(body.get("cluster") or ""))
                    return self._json(202, {"ok": True})
                if url.path == "/api/case":
                    extra = body.get("extra") if isinstance(body.get("extra"), list) else []
                    return self._json(200, app.open_case(str(body.get("name") or ""),
                                                         str(body.get("customer") or ""),
                                                         extra, bool(body.get("accept"))))
                if url.path == "/api/ask":
                    budget = body.get("budget")
                    app.ask(str(body.get("text") or ""),
                            float(budget) if isinstance(budget, (int, float)) and 0 < budget <= 50
                            else DEFAULT_BUDGET_USD)
                    return self._json(202, {"ok": True})
                if url.path == "/api/hold":
                    return self._json(200, {"hold": app.set_hold(bool(body.get("on")))})
                if url.path == "/api/release":
                    app.release(body.get("id"), bool(body.get("send")))
                    return self._json(200, {"ok": True})
                if url.path == "/api/hide":
                    return self._json(200, app.hide(str(body.get("text") or "")))
                if url.path == "/api/save":
                    return self._json(200, {"path": app.save_case()})
                if url.path == "/api/close":
                    app.close_case()
                    return self._json(200, {"ok": True})
            except elastic.Refused as e:
                return self._json(400, {"error": e.code, "message": e.message})
            except Exception as e:
                return self._json(500, {"error": "failed", "message": type(e).__name__})
            self._json(404, {"error": "not found"})

    return Handler


def make_server(app: App, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    holder = [port]
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app, holder))
    holder[0] = server.server_address[1]
    return server


def serve(port: int = DEFAULT_PORT, *, demo: bool = False, open_browser: bool = True,
          claude: str = "claude") -> int:
    app = App(claude=claude)
    server = make_server(app, port)
    url = f"http://127.0.0.1:{server.server_address[1]}/?k={app.key}"
    print(f"case page: {url}\n(this machine only; the address holds a one-time key, and the "
          "page can show real customer values - do not share it)\nCtrl-C stops it and closes "
          "the open case", file=sys.stderr)
    if demo:
        threading.Thread(target=app.start_demo, daemon=True).start()
    if open_browser:
        import webbrowser
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        app.stop()
    return 0



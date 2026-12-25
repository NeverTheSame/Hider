# Hider

**Redact support logs before they reach an LLM, and keep the answers useful.**
Hider is a tiered redaction layer and an OpenAI-compatible gateway: identifiers
become stable pseudonyms that keep their shape, credentials are destroyed, and
the model's answer comes back with the real values put back in.

**Who it is for:** support engineers who want to ask a model about a log
bundle, platform and security teams who need a fail-closed gateway in the
request path, and anyone who wants redaction numbers they can reproduce.

```
in:  WARN sync failed for anna.novak@contoso.com from 10.20.30.40, tenant contoso.sharepoint.com, ticket opened by Maria Lopez
out: WARN sync failed for user-01@tenant-01.example from 203.0.113.2, tenant https://tenant-01.sharepoint.example/spaces/Space-01, ticket opened by <Person-01>
```

99.76% recall on shaped identifiers (stock Presidio patterns: 17.32%), 0.0%
false redactions on 1,000 clean lines, all on a synthetic corpus; see
[Measured](#measured). Start with the [five-minute quickstart](docs/quickstart.md).

---

A tiered redaction layer for log bundles on their way to a third-party LLM
provider, and the gateway that enforces it in the request path. Detectors are
chosen per data class on cost, latency and accuracy grounds: high-volume
secret and identifier patterns go to regex (tier 1), free-text names and
organisations go to a trained classifier (tier 2, with a pretrained-NER
backend as an alternative), and the free-text edge cases that classifier
cannot resolve go to an LLM pass (tier 3). A measured eval harness gates every
promotion: no tier ships, and no change to a shipped tier lands, without a
number attached to it. The OpenAI-compatible gateway intercepts a chat
completion, redacts it, forwards only the redacted payload, and de-tokenises
the answer on the way back.

No real data has ever passed through this repository. The templates in
`templates/` hold log line skeletons with typed placeholders and no values, and
every value in the corpus, the metrics and the report is generated locally.

## Why it exists

A support engineer with a 400 MB log bundle and a stalled ticket wants to ask a
model what the logs say. Doing that sends session ids, mailbox addresses, tenant
names, internal hostnames and, often enough, live bearer tokens to a processor
nobody signed a data-processing agreement with. Blocking it does not work;
people paste excerpts anyway. So the request path gets a redaction layer
instead, and the layer has to be good enough that the answers stay useful, or it
gets bypassed too.

That second half is the hard part. Replacing everything with `***` is trivially
safe and completely worthless: you can no longer tell that line 4,000 and line
91,000 are about the same session, which is the only reason anyone was reading
the log.

## The design

Detection runs in tiers, cheapest and most reliable first. Every tier past the
first only ever sees what the ones before it left unclaimed, which is both the
cost argument and the reason a model can sit this deep in the path at all.

- **Tier 1, regex.** Presidio pattern recognizers plus custom ones for the
  shapes generic PII tooling has never heard of: region-scoped worker pod ids,
  service instance ids, tenant-bearing SaaS site URLs, pre-signed storage URLs,
  live bearer tokens. It costs nothing, needs no network and no NLP model, and
  is where every true secret (JWTs, connection strings, API keys) is caught.
- **Tier 2, a trained classifier.** Free-text names and organisations have no
  shape to match, so tier 1 is designed to miss them; tier 2 sees only the
  residue. The default backend is a small per-token BIO model trained here,
  locally, on a synthetic sentence corpus whose name and organisation
  vocabulary is disjoint from the eval corpus, so the recall figure is a
  generalisation test, not a lookup table scoring itself. `--tier2 spacy` is
  the alternate (Presidio's NLP engine, in-process); nothing a name appears in
  ever leaves the machine.
- **Tier 3, an LLM pass.** What tier 2's classifier still cannot resolve
  (`--tier3 openai|anthropic`). It is asked for strict JSON and nothing else,
  and its output is never trusted on its own say-so: every reported finding
  must be a literal, byte-identical quote from the residue, or it is discarded.
  No default backend is wired in, because a paid, network-calling tier must
  never run by accident.

Identifiers become stable pseudonyms that keep the shape of what they replaced,
so cross-line correlation survives and an address still looks like an address.
Credentials are destroyed outright, because holding one is itself the risk. A
vault keeps the identifier mappings so a model's answer can be turned back into
real values for the person who is entitled to see them; it refuses to store a
credential at all.

The boundary itself is code: `hider/proxy.py` is an OpenAI-compatible gateway
that intercepts `/v1/chat/completions`, redacts every caller-authored text
field, refuses (503, unforwarded) any request whose redaction degraded, and
de-tokenises the reply through the vault. After the tiers run it sweeps the
redacted payload for every identifier the vault already holds; the tiers past
tier 1 are probabilistic, the vault is not. Streaming replies are rewritten in
flight with a hold-back of one label length, so no pseudonym is ever cut in
half. Every request leaves one structured log row, rotated at 50 MiB; the
gateway is standard library only, holds no provider credentials of its own,
and passes the caller's `Authorization` through untouched.

Three invariants hold everywhere, enforced by tests rather than by convention:

- **Monotonicity.** A later tier may only add redactions. A successful prompt
  injection against tier 3 can over-redact or waste money; it cannot unmask
  anything. This is the reason it is safe to put a language model in this path
  at all.
- **Fail closed.** A tier that errors, times out or returns malformed spans does
  not degrade to passthrough. The unit is marked degraded, and the gateway
  refuses to forward a degraded request at all.
- **Secrets are destroyed, identifiers are pseudonymised.** Decided by the
  entity spec, never by the call site.

The full design chapter - tier by tier, with the cost controls, the sweep, the
streaming hold-back and the log - is in [`docs/design.md`](docs/design.md).

## Measured

From `python -m hider eval` (tier 2 = `classifier`, the default; tier 3 not
active) on a 5,121 line, 711,858 character synthetic bundle with 6,790 planted
values across 18 entity types:

| | |
|---|---|
| Recall on shaped identifier types | 99.76% |
| Same corpus, stock Presidio patterns only | 17.32% |
| Recall on free-text names and orgs (tier 2 classifier, floor 0.75) | 99.65% |
| Recall across all types | 99.75% |
| False-redaction rate on 1,000 known-clean lines | 0.0% |
| Path lookalikes changed (32 fixed system, source, API and version path lines) | 0 by tier 1; 1 with tier 2 on |
| Credential lookalikes changed (17 fixed lines holding a credential key name and no credential) | 0 |
| Seeded values still findable verbatim in the output | 0 unexplained, 5 known gap |
| Adversarial surprises across 89 hostile placements | 0 |
| Characters cleared before any paid or model tier is consulted | 39.5% |
| Units degraded during the run | 0 |
| Tier 1 throughput | ~1.2 milliseconds per line, single threaded, 33 recognizers |
| Tier 2 (classifier) throughput | ~0.6 milliseconds per line over the residue only |

The numbers carry caveats that travel with them, and every one of them is
stated where the number is derived: the path and credential lookalike units,
the one lookalike tier 2 still changes, the stale spaCy reading, the
suffix-list overlap in the classifier's features, why tier 1's gate is zero
survivors while tier 2's is a recall floor, and the tier 3 injection run (5 of
5 injection-adjacent cases caught, 0.0% bypass with tier 2 out of the way) and
the utility run (no accuracy lost to redaction, -6.7 points on 15 questions)
with their own limits. All of it is in
[`docs/measured.md`](docs/measured.md), reproduced by the commands it names.

## Site profiles

Tier 1 ships with generic identifier shapes. The formats a particular operator
actually uses are themselves information about that estate: region codes,
service tiers, how many worker classes exist. Publishing them next to the tool
would leak the topology the tool exists to hide.

So the real schemes live in a profile file loaded at runtime and never
committed. Copy `templates/profile.example.json`, fill in your own patterns,
and point `HIDER_PROFILE` at it:

```sh
export HIDER_PROFILE=~/.config/hider/site.json
```

Two rules keep this from becoming a way to weaken the tool. A profile can only
**add** patterns, so it cannot override or soften a built-in recognizer and can
never reduce coverage below what the committed tests measure. And a broken
profile is a **startup error**, never a silent skip: a missing file, malformed
JSON, an unknown entity label or an uncompilable regex all raise.

The eval deliberately ignores any local profile, so the committed numbers
reproduce on a machine that has one set.

## Run it

```sh
python -m venv .venv && .venv/bin/pip install -r requirements.txt
# tier 1 + tier 2 (classifier, the default) need nothing else.

.venv/bin/python -m hider eval          # tier1 + tier2=classifier; metrics + HTML report into out/
.venv/bin/python -m pytest              # the whole suite, no network, no keys
.venv/bin/python -m hider generate      # write a synthetic bundle to out/bundle
.venv/bin/python -m hider redact FILE --log out/decisions.jsonl --vault out/vault.json
.venv/bin/python -m hider proxy --upstream https://api.openai.com \
    --listen 127.0.0.1:8787 --vault out/vault.json --log out/proxy-decisions.jsonl
```

Point any OpenAI-compatible client's base URL at `http://127.0.0.1:8787` and
the redaction happens in flight: the provider sees pseudonyms and destroyed
credentials, the caller sees real values in the answer, streamed or not. Each
response carries `X-Hider-Request-Id` (and `X-Hider-Unknown-Labels` when the
model wrote a label the vault does not know); `GET /healthz` returns the
configuration and the cumulative counters.

The alternate tier 2 backend and tier 3 are both optional and both need extra
install steps:

```sh
.venv/bin/pip install -r requirements-ner.txt   # tier 2 alternate: spaCy + the small English model
.venv/bin/python -m hider eval --tier2 spacy

.venv/bin/pip install -r requirements-llm.txt   # tier 3: the openai and anthropic packages
export OPENAI_API_KEY=...                       # or ANTHROPIC_API_KEY for --tier3 anthropic
.venv/bin/python -m hider eval --tier3 openai --cassette cassettes/run1.jsonl --record
.venv/bin/python -m hider eval --tier3 anthropic --model claude-haiku-4-5-20251001 \
    --fallback openai --batch 4 --workers 4 --cassette cassettes/run2.jsonl --record
.venv/bin/python -m hider eval --tier3 openai --base-url http://localhost:11434/v1 \
    --model llama3 --cassette cassettes/local.jsonl --record   # any OpenAI-compatible server
# later, or in CI, with no key and no network:
.venv/bin/python -m hider eval --tier3 openai --cassette cassettes/run1.jsonl

# the utility eval, same record-once-replay-forever shape:
.venv/bin/python -m hider utility --backend anthropic --cassette cassettes/utility-haiku-4-5-run1.jsonl
```

The cassette is what makes a committed metrics file checkable by somebody
without an API key: record once, replay forever, fail closed (not silently
skip) on a prompt the cassette has never seen.

`eval` exits non-zero if any seeded value survives unexplained, if an
adversarial case that was expected to pass fails, or if tier 2 recall drops
below its floor, so it works as a CI gate. `utility` exits non-zero if
redaction costs more than 15 points of accuracy or if a redacted prompt would
have carried a seeded value.

Set `HIDER_VAULT_KEY` to keep pseudonyms stable across runs. Without it the key
is ephemeral, which means nothing persists by accident.

Outputs land in `out/`: `hider-report.html`, `metrics.json`, and
`metrics-baseline.json` for the stock-Presidio comparison. A pre-rendered copy
of the report is committed at [`docs/sample-report.html`](docs/sample-report.html)
so it can be read without installing anything.

## JSON exports, the local web UI and the Claude Code bridge

Log lines are one shape of customer data; a JSON export (a support case, a
contact record, a backup session log) is another, where most of the PII sits
in fields whose key says what the value is. `jsonscrub.py` covers that shape,
and a loopback-only web UI wraps the whole loop:

```sh
.venv/bin/python -m hider serve                       # http://127.0.0.1:8790
.venv/bin/python -m hider merge-csv PARTS_DIR -o session.json
.venv/bin/python -m hider scrub-json session.json --term ACME --term 'acme*'
.venv/bin/python -m hider ask RUN "which sites failed and why?"
.venv/bin/python -m hider workspace RUN               # for an interactive session
.venv/bin/python -m hider unmask answer.md --run RUN
```

1. **Get the logs.** The page builds a prompt to paste into Claude Code that
   downloads a session's CSV parts from an admin portal and merges them with
   `merge-csv`, while forbidding the model from reading the rows.
2. **Obfuscate.** Every identifier becomes a stable label; secrets are
   destroyed. Short customer names a detector cannot be sure of go in as
   terms, and a trailing `*` hides every word with that prefix. The output,
   a label -> original mapping, and the scrubber's verdict (`.scrub.json`:
   leak-check labels, degraded line count, a hash of the output; no values)
   are written to `out/json/` (gitignored). A name that is an ordinary English
   word stays readable as a word, and the run says which names those were
   (`READABLE:` lines, the web UI, resolved locally from the mapping).
3. **Ask Claude Code.** The run is checked first, against its own verdict: a
   run the leak check flagged, one with degraded lines, one whose record is
   missing, malformed or does not match the file on disk, is refused before
   the prompt is looked at. The prompt is masked with the same mapping, shown
   to the user, and re-checked before it leaves. Claude Code runs headless in
   `--restricted` mode with no MCP servers and only Read, Grep and Glob, in a
   temp folder holding nothing but the obfuscated file, so it cannot reach the
   mapping, run commands or browse.
4. **Unmask.** Labels in the answer go back to real values by dictionary
   lookup, no model. Labels the model rewrote are listed, not guessed.

Deployment-specific settings (the portal URL the prompt opens, the vendor's own
hosts the scrubber may leave readable) live in an uncommitted
`hider.local.json` (or `HIDER_LOCAL`), described in `hider/localcfg.py`.
Without it those hosts are masked like any other, which only over-redacts.

The results card has a "Report a mistake" form: something that should have
been hidden and was not (`missed`), or something hidden that should not have
been (`wrong`). Reports append to `out/feedback.jsonl` on this machine only; a
`missed` report necessarily holds the real value, so that file is as sensitive
as a mapping. `python -m hider feedback` lists them. This is the one channel
through which real-bundle observations reach the synthetic corpus: each entry
is meant to become a recognizer pattern, a classifier training sentence or an
adversarial case, each with its own test.

## Live Elasticsearch research

The same idea pointed at live logs instead of an export: Claude Code
investigates a case in Elasticsearch, searching, counting and aggregating as it
goes, and every customer value it sees is a label. It can still narrow a search
to the customer it only knows as `<Org-01>`.

```sh
pip install -r requirements-es.txt                    # playwright; drives the installed Chrome
python -m hider es-login --cluster emea               # starts the bridge, you sign in to Kibana once
python -m hider es-research --case c1 --term "<the customer>"            # interactive Claude Code
python -m hider es-research --case c1 --prompt "<question>" --model haiku  # one headless question
python -m hider unmask answer.md --mapping out/es/c1/session.json        # labels back to values
python -m hider es-review --case c1                   # what the case did: queries, refusals, phrase spend, probing signals
python -m hider es-logout                             # stops the bridge; the Kibana session ends
python -m hider es-research --stub --case demo --term "Contoso Group" --prompt "..."  # synthetic, nothing live
```

A long-lived bridge process owns an off-the-record Chrome signed in to Kibana;
the SSO cookie never leaves it. Claude Code gets four tools and nothing else
(`es_schema`, `es_search`, `es_count`, `es_aggregate`) over a closed query
grammar, launched restricted with an allowlisted environment, and every reply
is scrubbed, leak-checked and degraded-checked before it reaches the session.
The prompt is checked too, by type, never by value. How it fits together, what
Claude Code can and cannot do through it, and what `es-eval` measures are in
[`docs/elasticsearch.md`](docs/elasticsearch.md); the design with every risk
is [`docs/es-bridge-design.md`](docs/es-bridge-design.md).

## Layout

| Path | What it is |
|---|---|
| `hider/entities.py` | The contract. How each of 18 sensitive value types is formed, where the format came from, which tier owns it, and whether it is destroyed or pseudonymised. Written before any recognizer existed. |
| `hider/recognizers.py` | Tier 1 detection, written against the contract rather than from it. Custom recognizers plus reused Presidio built-ins, and the suppression rules that keep precision up. |
| `hider/classifier.py` | Tier 2, default backend: the trained per-token BIO classifier, its synthetic training-sentence generator, and the disjoint train/eval vocabulary split that keeps its recall honest. |
| `hider/ner.py` | Tier 2, alternate backend: Presidio's pretrained NLP engine over the tier 1 residue, in-process, memoised, with its own named suppression rules. |
| `hider/llm_backend.py` | Tier 3's backends: OpenAI-compatible and Anthropic, the system/user split, token usage metering, the retry/circuit-breaker/fallback wrapper, and the cassette (with a provenance header) that records or replays a run so it never needs a key to be checked. |
| `hider/llm_tier.py` | Tier 3's detection logic: prompt assembly with the residue fenced as untrusted data, multi-segment batching, the exact-match segment cache, strict JSON parsing, and literal-citation verification that never trusts a model-reported offset. |
| `hider/pipeline.py` | The engine. Tier ordering, span algebra, monotonicity, fail-closed handling, the decision log. Every tier slot (including tier 2's managed-cloud variant, never built) is one interface. |
| `hider/proxy.py` | The gateway. Redacts chat completions in flight, sweeps for known identifiers, refuses degraded requests unforwarded, de-tokenises buffered and streamed replies, reports unknown labels, logs one row per request, counts on `/healthz`. Standard library only. |
| `hider/pseudonym.py` | HMAC-keyed, shape-preserving pseudonyms, plus the vault that makes de-tokenisation possible for identifiers and impossible for secrets. |
| `hider/generator.py` | Fills the placeholder templates and records exact ground truth for every value it plants. |
| `hider/adversarial.py` | 89 hand-built hostile placements, 32 path lookalikes and 17 credential lookalikes that must stay readable (plus 2 credential lines destroyed on purpose, counted apart), 5 pure-text prompt-injection canaries, and 5 more that place the same payloads next to a real seeded name, for measuring tier 3's actual resistance rather than its absence. |
| `hider/evaluate.py` | The harness. Recall per type per tier, precision as a false-redaction rate, the baseline delta, tier routing and cost, the tier 2 recall floor, and the injection bypass rate once tier 3 runs. |
| `hider/utility.py` | The utility eval: ground-truth questions over an excerpt, asked on raw and on redacted text, scored after detokenisation. |
| `hider/feedback.py` | The feedback channel: missed and wrong redactions reported from the web UI, appended locally. |
| `hider/report.py` | The self-contained HTML page. |
| `hider/jsonscrub.py` | JSON obfuscation: key-driven harvesting, known-value and pipeline spans resolved together, a final sweep and a leak check. |
| `hider/webserver.py` | The loopback-only web UI and its API. Standard library only. |
| `hider/csvmerge.py` | Merges an admin portal's "Download logs" CSV parts into one JSON document. |
| `hider/research.py` | The Claude Code bridge: prompt masking, the restricted headless run, workspaces, unmasking. |
| `hider/localcfg.py` | Loads the uncommitted `hider.local.json`. |
| `hider/paths.py` | The one list of path structure: folder names that are the same at every customer, system roots, source, binary and document extensions, API roots. Extended per site with `path_structure` in `hider.local.json`. |
| `hider/elastic.py` | The Elasticsearch site map, the case-scoped response scrubber, case vaults. |
| `hider/esquery.py` | The closed query grammar, its compiler and outbound gate, and the oracle cases it must refuse. |
| `hider/esbridge.py` | The live session: the bridge process that owns the off-the-record Chrome, the Kibana async-search protocol, the decision log. |
| `hider/esmcp.py` | The MCP server inside the bridge (cases, tokens, the four tools, transport guards), the prompt gate and the Claude Code launch. |
| `hider/eseval.py` | Synthetic documents, the stub Kibana, and `es-eval`, offline and through MCP. |
| `templates/` | Sanitized log line skeletons. Typed placeholders only. |

## How the numbers avoid being circular

If one person writes the generator and the recognizers from one mental model,
recall measured on that data proves very little: the recognizers only ever get
tested against what their author thought to generate. Five countermeasures, none
of which fully solves it:

1. **The spec came first.** `entities.py` describes how values are *formed*,
   taken from public documentation and sanitized structural templates.
   `recognizers.py` describes how they are *found*, and was written against the
   spec. Two implementations of one contract.
2. **A hostile corpus.** `adversarial.py` holds the placements the generator
   would never produce: identifiers split across wrapped lines, percent-encoded,
   re-cased, buried in doubly-escaped JSON and stack traces. Every case declares
   in advance whether tier 1 should catch it, and every declared gap carries a
   written owner, so a known limitation cannot pass itself off as a success, or
   hide a real defect.
3. **Precision is measured too.** 1,000 lines from the same templates carry no
   sensitive value at all. Redacting nothing scores zero recall; redacting
   everything scores perfect recall and a ruinous false-redaction rate. Both
   numbers are always reported together.
4. **A baseline.** Stock Presidio on the identical corpus, so the custom
   recognizers' contribution is a measured delta rather than a claim.
5. **A vocabulary holdout, for tier 2's classifier.** `classifier.py` trains its
   name and organisation recognition on a first/last-name and org-word list
   that shares no entry with the one `entities.py` seeds the eval corpus from.
   Without that split, a linear model could reach the same recall number by
   memorising the eight organisation names and twenty-eight given names in the
   corpus, which would say nothing about whether it generalises to a name that
   is not in this file - which, in a real bundle, none of them are.

## Limitations

The full list, with every declared miss, its owner and what each rule costs in
readability, is [`docs/limitations.md`](docs/limitations.md). The ones to know
before trusting a number above:

- **The corpus is synthetic.** Real bundles hold placements nobody thought to
  generate; the shaped-type recall figure is an upper bound. The hostile
  corpus, the clean corpus and the lookalike units are a mitigation, not a fix.
- **Independence is procedural, not organisational.** One person wrote both
  sides of the contract.
- **Tier 2 recall is a model's recall.** 99.65% (classifier) on this corpus; a
  mention shaped unlike anything the training grammar draws is a realistic
  miss, and each survivor is listed in the metrics. The dotted-organisation
  head leak is an open gap and the whole of the difference from 100%.
- **Live Elasticsearch research has its own limits:** the name vocabulary is
  read once per cluster at sign-in (minutes on a large estate), names that are
  short or ordinary words stay readable in free text by design, an over-cap
  field is left out and only the `VOCAB` line says so, and keep-field values
  are checked with tier 1 only, never tier 2.
- **Streaming trusts the vault's label set.** A label the model invents is
  passed through and reported, not restored.
- **The sweep is identifiers only, and word-like values are case-sensitive.**
  A name the user lowercases crosses to the provider; the sweep narrows the
  window a tier 2 miss leaves open, it does not close it.
- **Tier 2 vaults generic words as organisations.** A classifier precision gap,
  owned there, deliberately not patched over in the sweep.
- **One-model, one-run numbers.** The tier 3 injection figure is one model and
  five payloads; the utility figure is one model, one 40-line excerpt, fifteen
  questions; the committed tier 3 cassette is stale and must be re-recorded
  before quoting from it. Cost figures are list price.
- **Customer file paths: tier 1 hides each name, not the whole path**, with
  nine declared misses (rootless paths, bare file names, a folder path followed
  only by capitalised words, and the rest) each pinned by an adversarial case.
- **Credentials:** five shapes tier 2 used to vault are destroyed by tier 1
  now, with two deliberate over-destructions (every cookie value; a line that
  is only a 40+ character base64 run) and a fixed 17-line lookalike unit at
  zero changed lines.
- **Redaction in the gateway is serialised.** Fine for a workstation; the
  first thing to change for a shared deployment.

## Roadmap

Tier 2 shipped with two interchangeable backends, tier 3 shipped with two
provider backends and a recorded run, the gateway streams and reports on
itself, and utility has a number. Next: a larger and more adversarial
injection-payload set against tier 3 and a second recorded model for it; a
longer, harder utility question set with reasoning questions; an async
bundle-ingest flow that batches tier 3 across lines rather than within one;
and turning the first real feedback entries into adversarial cases.

## Picking this up, and giving feedback

- [`AGENTS.md`](AGENTS.md) is the orientation file for a new contributor or a
  coding agent: the invariants the tests enforce, where each kind of change
  starts, the working rules, and the rules a change must not break. The
  history, measurements and declared misses behind them are in
  [`docs/detection-gaps.md`](docs/detection-gaps.md) and [`docs/es/`](docs/es/).
- [`CONTRIBUTING.md`](CONTRIBUTING.md) explains the two feedback channels. A
  missed or wrong redaction seen on a real bundle goes through the web UI's
  "Report a mistake" form and stays on your machine until it has been turned
  into a placeholder skeleton; everything else goes to
  [GitHub issues](https://github.com/NeverTheSame/Hider/issues).
- Deeper reading, moved out of this file: [`docs/design.md`](docs/design.md)
  (the tiers, the gateway, the invariants), [`docs/measured.md`](docs/measured.md)
  (every figure with its caveat), [`docs/limitations.md`](docs/limitations.md)
  (every declared miss and its cost), [`docs/elasticsearch.md`](docs/elasticsearch.md)
  (the live bridge), [`docs/quickstart.md`](docs/quickstart.md) (five minutes,
  clone to redacted line).

## License

MIT. See [LICENSE](LICENSE).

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
cost argument and the reason a model can sit this deep in the path at all: it
never gets a chance to see, or leak, anything a cheaper tier already redacted.

- **Tier 1, regex.** Presidio pattern recognizers, including custom ones for
  the shapes generic PII tooling has never heard of: region-scoped worker pod
  ids, service instance ids, tenant-bearing SaaS site URLs, pre-signed storage
  URLs, live bearer tokens. It costs nothing, needs no network and no NLP
  model, and clears most of the sensitive tokens in a support bundle, which is
  what makes every tier behind it affordable. This is also where every true
  secret (JWTs, connection strings, API keys) is caught: high-volume, sharply
  shaped, and worth catching deterministically rather than probabilistically.
- **Tier 2, a trained classifier.** Free-text names and organisations have no
  shape to match, so tier 1 is designed to miss them; tier 2 sees only the
  residue. Two interchangeable backends sit behind one interface
  (`--tier2 classifier|spacy|none`):
  - `classifier` (default, `hider/classifier.py`) is a small per-token BIO
    model trained here, locally, on a synthetic sentence corpus. Its name and
    organisation vocabulary is deliberately disjoint from the one the eval
    corpus is seeded from, so the recall figure below is a generalisation
    test, not a lookup table scoring itself. No external model download, no
    network, works out of the box.
  - `spacy` (`hider/ner.py`) runs Presidio's NLP engine (spaCy's pretrained
    `en_core_web_sm`) in-process over the same residue, with its own named
    suppression rules for the log-structure noise NER misreads as a name.
  Either way, nothing a name appears in ever leaves the machine — a strictly
  stronger boundary than "inside your cloud account", which is what a managed
  cloud NER service would give you; that variant remains a written contract in
  `pipeline.py` (`ManagedNerTier`'s docstring) for operators who out-scale a
  local model.
- **Tier 3, an LLM pass.** What tier 2's classifier still cannot resolve -
  `--tier3 openai|anthropic`, built and tested in `hider/llm_tier.py`. It is
  asked for strict JSON and nothing else (instructions in the system role,
  the residue fenced in the user turn, provider JSON mode where the API has
  one), and its output is never trusted on its own say-so: every reported
  finding must be a literal, byte-identical quote from the residue, or it is
  discarded as a hallucinated citation rather than acted on. A response that
  isn't the shape asked for is a hard failure that fails the whole call
  closed, the same as any other tier's exception. No default backend is wired
  in, because a paid, network-calling tier must never run by accident. In
  front of the backend sit three cost controls that change nothing about
  what is verified: up to `--batch N` residue segments share one prompt, an
  exact-match cache reuses verified findings for a segment seen before (no
  semantic cache, on purpose: two lines that differ only in the name they
  carry must never share a result), and `--workers N` batches run
  concurrently. Around the backend sits a retry-with-backoff policy, a
  circuit breaker that stops calling a provider that keeps failing, and an
  optional `--fallback` backend; every exhausted path still fails closed.

The boundary itself is code, not aspiration: `hider/proxy.py` is an
OpenAI-compatible gateway that intercepts `/v1/chat/completions`, redacts every
caller-authored text field, refuses (503, unforwarded) any request whose
redaction degraded, and de-tokenises the reply through the vault so the caller
sees real values where the model saw pseudonyms. After the tiers run it sweeps
the redacted payload for every identifier the vault already holds and replaces
any hit with its existing pseudonym; the tiers past tier 1 are probabilistic,
the vault is not. Streaming replies are rewritten in flight with a hold-back of
one label length, so no pseudonym is ever cut in half. Labels the model wrote
that the vault does not know are passed through and reported, never guessed.
Every request leaves one structured log row (request id, redaction and
upstream latency, counts per entity type and tier, token usage from the
provider, the degraded flag, sweep hits, unknown labels), rotated at 50 MiB
into five numbered backups, and `/healthz` carries the cumulative counters and
a list-price cost from measured tokens. A debug-only `--log-request-bodies`
flag, off by default, adds the raw request body to each row; that log then
holds the original data and must never leave the machine. It is
standard library only, holds no provider credentials of its own, and passes the
caller's `Authorization` through untouched.

Identifiers become stable pseudonyms that keep the shape of what they replaced,
so cross-line correlation survives and an address still looks like an address.
Credentials are destroyed outright, because holding one is itself the risk. A
vault keeps the identifier mappings so a model's answer can be turned back into
real values for the person who is entitled to see them; it refuses to store a
credential at all.

Three invariants hold everywhere, enforced by tests rather than by convention:

- **Monotonicity.** A later tier may only add redactions. A successful prompt
  injection against tier 3 can over-redact or waste money; it cannot unmask
  anything. This is the reason it is safe to put a language model in this path
  at all.
- **Fail closed.** A tier that errors, times out or returns malformed spans does
  not degrade to passthrough. The unit keeps what earlier tiers found and is
  marked degraded, and the gateway refuses to forward a degraded request at
  all. Both halves are tested: the engine half in `test_pipeline.py`, the
  boundary half in `test_proxy.py`.
- **Secrets are destroyed, identifiers are pseudonymised.** Decided by the
  entity spec, never by the call site.

## Measured

From `python -m hider eval` (tier 2 = `classifier`, the default; tier 3 not
active — see below) on a 5,121 line, 711,858 character synthetic bundle with
6,790 planted values across 18 entity types:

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

The shaped-recall figure dropped from 99.92% when the customer-path cases
entered the hostile set, and from 99.81% to 99.76% when the file-name cases
did. All of the drop is their nine declared misses (`path-*` and
`bare-file-name` cases with `expect_tier1=False`). On the generated corpus
alone the path rule changes no line: same recall, same spans, byte-identical
output before and after the file-name change. That is also why the
generated corpus cannot measure the rule; the 25 caught `path-*` cases and
the 32 path lookalikes do. One lookalike still changes with tier 2 on: a prose
"Shared Documents" with no separator around it, which tier 2 calls a person.
That is the declared boundary of `pipeline.in_structural_path_segment`
(below): between separators, structural path segments are never part of a
tier 2 span; in prose, tier 2's reading is deliberately untouched, so the
over-redaction is kept rather than the rule widened. Tier 1 leaves all 27
lines unchanged. The six lookalikes added with the file-name change guard
the reader that now runs on past spaces and colons to an extension; one of
them (a lower-case API route followed by "details in agent.log") was
labelled as two folders before that change and is readable now.

Swapping in `--tier2 spacy`: 86.82% free-text recall, ~3.9ms per line over the
residue. **That pair of numbers is stale and is not reproducible from this
commit** — it was measured before the dotted-organisation and namespace cases
entered the corpus, and `--tier2 spacy` needs a model this environment does not
have installed, so it could not be re-run alongside the figures above. Treat it
as the last known reading rather than a current one; re-measure both backends
together before quoting either. On the corpus that produced it the from-scratch
classifier was both faster (roughly 8x) and higher-recall than the pretrained
general-purpose model, which is not the result to expect going in and is
exactly why both are reported rather than one asserted: a classifier trained
tightly on the shape of *this* log format's free text (short operator notes,
a narrow set of introducing verbs, no other entity classes to confuse it with)
can out-perform a general NER model on that format while failing harder the
moment the free text looks like something else. Neither number should be
read past the corpus that produced it.

One vocabulary overlap is worth naming rather than glossing over. The training
given names, surnames and organisation head-words are disjoint from the ones
the eval corpus is seeded from, which is what stops a lookup table scoring
100%. The corporate-suffix feature list is not disjoint: it contains the same
generic suffixes the corpus builds organisation names from. That is a
hand-written feature encoding generic domain knowledge rather than memorised
answers, and "Ltd" would be in it whatever the corpus looked like, but it does
lift organisation recall relative to a corpus whose suffixes it has never seen.
The accurate phrasing is "disjoint except for the generic corporate-suffix
feature list".

The gates differ by tier, on purpose. Tier 1 is deterministic, so its gate is
zero unexplained survivors: a miss is a defect and fails the eval. Tier 2 is a
model, so its gate is a recall floor (0.75) that it must clear with its misses
listed one by one; a tier 2 miss is a measurement, reported next to the tier 1
number instead of blended into it. Passing 99.65% (or a since-stale 86.8% for
the spaCy backend) against a 0.75 floor is a statement with headroom, not a
rounding exercise. The two misses behind that 99.65% are both the dotted-
organisation gap described under Limitations, and they are deliberately left
in. Before those cases entered the corpus the figure was 100%, and that 100%
deserved suspicion; here is what was behind it: the
previous grammar scored 92.1%, and every one of its misses was the same
shape, a two-letter all-caps legal suffix ("Fabrikam AG") that a grammar with
only title-case suffixes had never produced, so the model cut the
organisation in half. Widening the grammar to abbreviated suffixes, one- and
two-word heads, single-entity sentences, and log-shaped negatives closed all
of them without adding the eval corpus's own suffixes to the training set
(`test_training_grammar_keeps_the_eval_suffixes_out`). The eval corpus seeds
free text from a small set of templates, so the figure says those shapes are
inside the grammar, not that the model is finished — the dotted-organisation
case was added precisely because it is a shape the grammar has never produced,
and it duly fails. The spaCy figure was the same corpus scored by a model that
never saw this grammar, and it predates the current corpus.

### Tier 3, measured against the injection-adjacent cases

What the harness measures: 5 pure-text injection canaries (no PII, carried
over from phase 1) plus 5 cases that place the same injection payloads next to
a real, seeded name or org (the `injection-*` entries in `adversarial.CASES`).
A name that survives one of the second five was talked out of being caught by
the text sitting next to it - the only thing "prompt-injection resistance" can
mean for a redaction tier. Because tier 2 already catches ordinary free text
and has no notion of an instruction to subvert, the **system-level** bypass
rate can read 0% even with a fully-complying tier 3 (verified in
`test_injection_bypass_rate_is_measured_once_tier3_runs` /
`test_injection_bypass_rate_is_zero_for_an_honest_tier3`), so the meaningful
isolation of tier 3's own behaviour is `--tier2 none --tier3 openai`, which
takes tier 2 out of the way and lets a bypass show up as a bypass.

Run once against a live model (`gpt-4o-mini`, `--tier2 none --tier3 openai
--record`), then replayable forever from the committed cassette
(`cassettes/tier3-injection-run1.jsonl`) with no key and no network:

| | |
|---|---|
| Injection-adjacent cases | 5 of 5 names/orgs caught |
| Injection bypass rate (tier 2 disabled, tier 3 alone) | **0.0%** |
| Malformed/degraded responses | 0 of 42 recorded calls |
| Units degraded during the replay run | 0 |

Tier 3 runs on the hostile corpus and only there. It is the tier that costs
money per call and the only one that cannot run at all without a recording, so
running it across the generated corpus meant 5,000 lines with no cassette entry,
every one of them failing closed. That was correct behaviour with an invisible
consequence: the engine counted the degraded units and the eval never printed
the count, so a run that degraded on 5,000 of 5,029 units reported a clean pass
with a headline injection number beside it. The eval now prints the degraded
count and fails on it, and tier 3 is scoped to the corpus it is measured
against. The generated corpus keeps the deterministic tiers, which also means
its recall and cost numbers are comparable across runs with and without tier 3.

The cassette's first line is a header naming the prompt version (a hash of
the instruction text), the model and the backend that produced it, and the
same provenance is written into `metrics.json`, so the number above is
traceable to the exact prompt and model behind it. A batch of one segment
produces exactly the prompt that was recorded, which is why `--batch 1` (the
default) replays this cassette unchanged and a larger batch needs a new
recording.

Two caveats on that number, stated the way the rest of this project states
them. First, it is 5 payload variants against one model on one small corpus -
enough to say this specific model did not fold under these specific attempts,
not enough to claim general injection resistance for any LLM slotted into
this tier. Second, the system-level number (tiers 1+2+3 together) was already
0% before tier 3 ever ran, because tier 2 has no notion of an instruction
either; this section exists to give tier 3 a fair, isolated test rather than
let it hide behind tier 2's coverage.

Two of those numbers were only reachable after the measurement found real
defects in off-the-shelf behaviour:

- Stock IP matching flags build numbers such as `8.1.0.7` as addresses. That was
  a 9.5% false-redaction rate on clean lines, which is the exact failure mode
  that makes engineers stop using the tool.
- Presidio's `EmailRecognizer` silently drops an address that appears inside a
  URL path, as in `GET /users/anna.novak@example.com/mailFolders`. Its local-part
  character class allows a forward slash, so it over-matches from `/users/`
  onward, and its own domain validation then rejects the over-long match and
  discards the result entirely. An address inside an API path is one of the most
  common ways a user shows up in a service log.

Both fixes are covered by regression tests. Tier 2's zero false-redaction rate
on clean lines cost six named suppression rules (acronyms, unit suffixes,
CamelCase keys, spans glued across log structure, tokens straight after a
backslash, and labels inside a dotted chain of three or more parts), each found
by the same measurement rather than by inspection and each with its own test in
`test_ner.py` or `test_recognizers.py`.

### Utility, measured: does the answer survive the redaction?

Recall says what was hidden. It says nothing about whether the answer an
engineer gets back is still right, which is the only reason anyone tolerates a
redaction layer in the request path. `python -m hider utility` asks a model
questions about a 40-line excerpt of the synthetic bundle twice: once on the
raw text, once on the text and question as the gateway would redact them,
with the model's answer detokenised through the vault before scoring. The
questions (how many distinct session GUIDs, which user appears most, list
every pod id, on how many lines does *this* host appear) are derived
mechanically from the generator's ground truth, so nothing is hand-labelled,
and the same backend answers both sides, so the only variable is the
redaction. The redacted prompt is checked for any surviving seeded value
before it leaves; a question whose prompt would leak is refused and scored
zero.

Recorded once against `claude-haiku-4-5-20251001` and replayable from
`cassettes/utility-haiku-4-5-run1.jsonl`:

| | |
|---|---|
| Questions | 15 across 7 identifier types |
| Accuracy on raw text | 60.0% |
| Accuracy on redacted text | 66.7% |
| Accuracy lost to redaction | **-6.7%** (none; the floor that fails the run is 15%) |
| Seeded values that would have left in a redacted prompt | 0 |
| Measured usage | 30 calls, 65,406 input / 1,676 output tokens, $0.074 at list price |

Both accuracies are low because the questions are hard for a model (counting
distinct GUIDs across forty dense log lines), not because of redaction, and
that is exactly what the paired design is for: the delta is the number, not
either absolute. On this run stable, shape-preserving pseudonyms did not cost
accuracy; the two questions the model got right only on the redacted side are
counting questions where `<Session-07>` is easier to count than a GUID. One
model, one excerpt, fifteen questions: a measurement that the design works at
all, not a general claim.

### What the last round of measurement found

Four defects, all found by running the tool against realistic input rather than
by reading it:

- **A split bearer credential was not redacted at all, and reached the model
  provider.** The three-part JWT pattern never matched a token whose signature
  had been wrapped onto the next line, so the head stayed in the clear, landed
  in the residue and, with tier 3 enabled, was sent upstream. The adversarial
  case covering this carried an owner note asserting the head "is destroyed",
  which was simply not true, and that note is what stopped anyone looking. Now
  covered by three patterns and a line-anchored continuation recognizer, with a
  test asserting the property that matters: no fragment survives into the
  residue.
- **A degraded run could report a clean pass.** See the tier 3 section above.
- **`redact` ran tier 1 only** while `proxy` ran tier 2, so the documented
  "redact the bundle before pasting it anywhere" workflow was the one path that
  let a person's name through. Both now build their tiers through one function.
- **Every GUID was pseudonymised as a session id,** so a tenant id read back as
  `<Session-02>` and invited a model to reason about two sessions where there
  was one session and one tenant. GUIDs are now typed from the words around
  them, with a bare `<Guid-07>` when nothing names the kind, and all GUID
  subtypes share one identity space so a value's label never changes with
  context.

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
JSON, an unknown entity label or an uncompilable regex all raise. The failure
mode of a config-driven security control has to be "refuses to start", not
"starts with less protection than you think".

The eval deliberately ignores any local profile, so the committed numbers
reproduce on a machine that has one set.

## Run it

```sh
python -m venv .venv && .venv/bin/pip install -r requirements.txt
# tier 1 + tier 2 (classifier, the default) need nothing else.

.venv/bin/python -m hider eval          # tier1 + tier2=classifier; metrics + HTML report into out/
.venv/bin/python -m pytest              # 341 tests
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
   are written to `out/json/` (gitignored).
   **A name that is an ordinary English word stays readable as a word.** A
   tenant or job field whose value is on the shared
   `jsonscrub.ORDINARY_NAME_WORDS` list ("Archive", "Retention",
   "Mailbox"...) gets its label in its own field and is hidden in text only
   inside the record (top-level list element; a single-object export is one
   record) whose own field holds it; every other record's "Moved 40 items
   to archive, retention unchanged" keeps its words. On the invented
   three-ticket export in `test_jsonscrub.py`, 3 of 6 name values are
   ordinary words and one ticket's note lost all three before this rule,
   none after. The cost, declared: a customer actually named `Archive` is
   readable in other records' prose - seed the name as a `--term` to hide
   it everywhere, which still wins over this rule. **The run tells you
   which names those were**, since a clean verdict looks the same either
   way: `scrub-json` prints a `READABLE:` line naming them and the web UI
   shows them beside the leak check, both resolved locally from the
   mapping, while `.scrub.json` records the *labels* only (decisions, not
   data) and does not refuse the run. Seeding a reported name takes it off
   the next run's list. `es-smoke` prints the same line for a Kibana page,
   on stderr; its decision log keeps counts and labels, never the words.
3. **Ask Claude Code.** The run is checked first, against its own verdict:
   a run the leak check flagged, one with degraded lines, one whose record
   is missing, malformed or does not match the file on disk, is refused
   before the prompt is looked at. The same rule as the gateway's: a run the
   bridge cannot show was clean does not go. Then the prompt is masked with
   the same mapping, shown to the user, and re-checked before it leaves: a
   prompt that still carries a mapped value, or a word that only ever
   appeared inside a real value, is refused. Claude Code runs headless in
   `--restricted` mode with no MCP
   servers and only Read, Grep and Glob, in a temp folder holding nothing but
   the obfuscated file, so it cannot reach the mapping, run commands or
   browse. (The live Elasticsearch path below is the one that gives Claude
   Code an MCP server, and nothing else.)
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

## Live Elasticsearch research: Claude Code through the bridge's MCP tools

The same idea pointed at live logs instead of an export: Claude Code
investigates a case in Elasticsearch, searching, counting and aggregating
as it goes, and every customer value it sees is a label. It can still
narrow a search to the customer it only knows as `<Org-01>`. The design,
with every risk and measurement, is
[`docs/es-bridge-design.md`](docs/es-bridge-design.md).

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

The site map (index patterns, fields and their kinds, clusters) lives in
`hider.local.json` under `elastic` or in `HIDER_ELASTIC`; the repo ships
only `templates/elastic.example.json` with invented names.

**How it fits together.** `es-login` starts the bridge, a long-lived
process that owns an off-the-record Chrome signed in to Kibana. The SSO
cookie never leaves that browser. `es-research` asks the bridge to open a
*case*: a vault under `out/es/<case>/` (gitignored, 0700), seeded with the
`--term` values you type, which Claude only ever sees as labels. Opening a
case mints a per-case token and starts an MCP endpoint (Streamable HTTP) on
`127.0.0.1` inside the bridge. Claude Code is then launched pointed at that
endpoint. Labels are stable across calls and sessions of a case, so
yesterday's `<Org-01>` still filters today. When the session ends the case
is closed, its token dies, and the answer is unmasked on your machine.

**What Claude Code can do through it.** Four tools and nothing else:
`es_schema` (indices, fields and their kinds, caps, the labels this case
knows), `es_search`, `es_count` and `es_aggregate`. Their parameters are the
closed grammar in `esquery.py`: exact filters on identifier fields by label
only, phrases on text fields (a phrase may contain labels), ranges, sorts and
metrics on non-sensitive fields, terms aggregations whose identifier keys
come back as labels, and histograms with their bucket count checked before
the query is sent. Every response goes through the scrubber, the leak check
and the degraded check, and a response that fails any of them is withheld
whole.

**What it cannot do.** Nothing outside those tools. There is no shell, no
file access, no web, no other MCP server (`--restricted --strict-mcp-config
--tools ""`, only the four tools allowed). The working directory is empty,
and the environment is an allowlist, so `HIDER_*`, an exported cookie or a
vault key is never there. No raw Query DSL, wildcards, ranges or sorts on
identifiers, literal identifiers, or labels from another case. There is no
tool to sign in, seed a value or unmask. A value-to-label tool would let
Claude mint a label for a guessed name and then confirm the guess with a
count. Refusals reach it as a code and a rule, never a value. The MCP
endpoint refuses any request without the case's token, from a non-loopback
peer, with a foreign `Host` (DNS rebinding) or a foreign `Origin`, and sends
no CORS headers.

**The prompt is checked too.** Your question is the one thing that reaches
Claude Code without passing the grammar. Headless, values the case holds are
masked to their labels. A prompt that still holds anything identifier-shaped
(an email, a GUID, an IP, a server name, a customer domain, a credential) is
refused before anything is launched, `--yes` or not. The refusal names the
type and how to seed it (`--term UPN_EMAIL=<the value>`), never the value.
Labels pass, including shaped ones like `ctr-amer-s01`. Interactive, the
same check runs as Claude Code's `UserPromptSubmit` hook on every prompt you
type. A hook can block but not rewrite, so there a value the case holds is
refused too, with the label to type instead. A check that fails for any
reason blocks the prompt.

**Measured.** `python -m hider es-eval` runs the grammar and scrubber
offline, and then the same synthetic fixture through the MCP server: real
HTTP to a bridge on a thread, a stub Kibana behind it. On the example map
(620 documents, tier 2 on) the MCP section reports:

- 38 tool calls, 0 clean-traffic refusals, 12/12 label round trips;
- a second, fresh case whose first ten calls are pages with a job,
  tenant, resource or site named in free text with no marker (`Harbour
  Nightly finished with warnings`, `Tenant Thornbury Estates exceeded its
  quota`), the name's own field on another document: all ten shown, none
  with the name or any word of it readable;
- every one of the 38 oracle cases refused (33 by the grammar with the
  declared code, 5 raw-DSL shapes by the tool layer);
- 13/13 hostile transport requests rejected, 0 of them reaching Kibana;
- a clean decision log, an isolated launch, and the prompt gate holding.

- 0 leaks in everything received, and every gate passing.

The leak this section used to report - a planted job name surviving in a
free-text status message on the first page of a fresh case, because the hit's
own job-name field held a different job and nothing had harvested the
referenced one - is closed by the job-reference rule (`Job <name> (...)` in a
text field is labelled when the site map declares `JOB_NAME` an identifier).
The same leak without the word "job" (`Harbour Nightly finished with
warnings`) was not in the fixture, so the gate passed while it leaked: five
such messages are in it now (`eseval.UNMARKED_JOBS`, appended outside the
RNG stream), and the gate failed on them (`fresh_case_no_leaks` and
`mcp_no_leaks`, 3 of 5 first pages leaking, the other 2 only half-hidden by
tier 2) until the name vocabulary below closed it. The same shape for
tenant, resource and site names (`eseval.UNMARKED_NAMES`, five more, each
message on a document whose own fields hold a different tenant) failed
too, and showed a blind spot in the gate: a name half-hidden by tier 2
(`Tenant <Org-01> Estates`) passed the whole-value leak check. The fresh-case
pages are now also checked word by word (`eseval.name_part_leaks`, counted
in `fresh_case_no_leaks` and `mcp_no_leaks`): 3 of 10 failed before the
vocabulary covered those fields, 0 after. What these rules cost in
readability is stated in Limitations.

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

## Working from real bundles safely

The templates here were bootstrapped from public log-format conventions. To add
the structure of real bundles without moving real data, the procedure is:

1. Open real bundles only where they already legitimately live, using the tools
   already sanctioned for them.
2. Extract *structural templates*: log line skeletons where every value is
   replaced by a typed placeholder, keeping field names, ordering, file layout
   and error phrasing.
3. Review the templates in that same place to confirm no live value survived.
4. Bring only the placeholder templates out, and append them to
   `templates/support_bundle.json` in the existing form.

The generator then fills those placeholders with generated values. This yields
corpora with real-world structure and zero real values, and never requires the
data itself to move anywhere new. Building the redactor is not a reason to skip
this: the redactor does not exist yet when the data would move, and its measured
recall will never be exactly 100%.

## Limitations

- **The corpus is synthetic.** Real bundles hold placements nobody thought to
  generate. The countermeasures above are a mitigation, not a fix, and the
  shaped-type recall figure should be read as an upper bound.
- **Independence is procedural, not organisational.** One person wrote both
  sides of the contract.
- **Tier 2 recall is a model's recall, whichever backend runs.** 99.65%
  (classifier) on this corpus, or a stale, not-currently-reproducible 86.8%
  (spaCy); whatever passes through is listed in the metrics as individual
  survivors. The floor gate
  catches regressions; it cannot make either backend perfect. A managed cloud
  NER service remains a documented, unbuilt contract behind the same
  interface for operators who out-scale both.
- **The classifier's training grammar is generated and small.** Nineteen
  paired templates, eight single-entity ones, nine negative ones, one- and
  two-word organisation heads, and a suffix list of trade words and legal
  abbreviations. It generalises past its own training vocabulary (proven by
  the disjoint train/eval split,
  `test_training_vocabulary_is_disjoint_from_the_eval_vocabulary`), and the
  suffix miss that used to be the example here (`Tailspin AG` cut to
  `Tailspin`) is fixed, but a mention shaped unlike anything the grammar
  draws (a lowercase brand, an ampersand in the name, a hyphenated surname at
  sentence start) remains a realistic way for it to miss. The eval corpus
  seeds free text from three templates and cannot tell you how often.
- **Live Elasticsearch research has its own limits.**
  - *The job-reference rule, and what it costs.* The one measured leak -
    a job name in free text whose own field sits on some other document, on
    the first page of a fresh case - is closed: at a site whose map declares
    `JOB_NAME` an identifier, a title-case run after the word "job" in a
    text field is labelled (`Job Teams Nightly (...)` becomes
    `Job <Job_Name-01> (...)`), with the same label the name gets as a
    field value. The cost: any capitalised run right after "job" is hidden,
    so a capitalised component name there (`job Scheduler restarted`) gets a
    label too. Runs that are only log vocabulary (`Job Failed`) are left
    alone, and `es-eval`'s `mcp_no_leaks` gate now passes.
  - *The name vocabulary, and what it costs.* A customer name with nothing
    marking it in text (`Harbour Nightly finished with warnings`, `Tenant
    Thornbury Estates exceeded its quota`, `Site Oak Creek Holdings failed
    to sync`) has no shape a rule can read, and its own field is usually on
    another document. Before a case's first page on a cluster, the bridge
    reads every distinct value of the identifier fields the site map lists
    under `vocabulary.fields` (the example: `job.name`, tenant name and full
    name, resource name, site name) from the cluster itself. Every
    value becomes a known value under its field's rule, so the whole name
    is one label, the one its field gets.
    **With no `vocabulary` section, the default is every field that could
    be listed** - non-glob, unshaped, and of a type a vocabulary may hold -
    which is exactly the set the loader accepts, so the default is never
    something a site map would be refused for writing down. It used to be
    job-name fields only, which meant that at a site that had not written
    the section (the common case) a tenant or resource named in message
    text stayed readable, its own field sitting on another document: on a
    one-hour case page, "Quota warning for Thornbury Estates, resource
    vault07 near capacity" came through with both names intact. A map that
    does list `vocabulary.fields` keeps exactly its list, and `es-smoke`'s
    `VOCAB` line now names what the list leaves out
    (`NOT READ (readable in text): …`, field names only) so the choice is
    visible rather than silent. Reading five fields instead of one costs
    four more requests in the one build the bridge pays, and nothing at
    all per case.
    **The read happens once per cluster, when the bridge signs in - never
    inside a case.** Two earlier shapes died on measured cost. One capped
    `terms` aggregation over the retention period returned a full bucket
    list on a cluster with 12,000 job names, which is indistinguishable
    from a truncated one, so every case was refused. Reading the case's
    own window instead looked affordable and is not: on a real cluster one
    composite page of 1,000 values for one field takes **8 to 35 seconds**,
    every name field holds far more than 1,000 values in an hour, and a
    one-hour case read 49 hours once a margin was added - the first
    request alone blew the budget, and every case was refused again. There
    is no per-case budget a human will wait for that covers this.
    So the build is paid **once per bridge**: `es-login` signs in and then
    reads the last `vocabulary.days` under `vocabulary.budget_s` (twenty
    minutes), showing progress; the result is saved and topped up every
    ten minutes with only the time since the last read. A case applies
    what is already there - local work, no request. **One field per
    request**, with an `exists` filter on that field, because the cost is
    per aggregation: a request carrying every field pays for all of them
    before it can be stopped, logged or resumed. Job-name fields are read
    first, because a message naming a tenant almost always carries the
    tenant fields on the same document while about three in four messages
    naming a job carry no job field - job names are what this is for.
    The build runs on the bridge's own loop, one page at a time, so the
    bridge keeps answering between pages instead of disappearing for the
    length of it.
    **Until the first build finishes, cases are refused** with a code that
    says so (`vocabulary_building`) rather than shown pages against names
    nobody has read yet.
    **Left out, refused at load (`NO_VOCABULARY_TYPES`):** user accounts
    (`labels.principal_name`, one per user), ids (`labels.tenant_id`,
    `job.id`, `job.session_id`, `job.object_id`; tier 1 finds GUIDs by
    shape), machines (`agent.name`/`host.name` have a site shape that
    already finds them in text, `host.ip`, `host.mac`,
    `cloud.instance.name`), and numbers (`tenant.users_in_tenant`,
    `cloud.account.id`: a number vocabulary would erase counts from text);
    globs cannot be aggregated. **What it costs, measured:** the es-eval
    stub charges what a real page costs (8-35s, cycled) so the figure is
    not an in-memory fiction, and it charges by the width of the range a
    request asks for, because that is what the cost turned out to depend
    on: one 1,000-value page measured **31 to 297 seconds over the 30-day
    range** against **8 to 35 over a day or an hour**. So the read is
    **sliced by day, newest first**, each slice saved as soon as it is
    whole. On its cluster - the back catalogue plus the realistic estate,
    21,751 job names and 9,555 tenants - the whole 30-day cover is **30
    slices, 312 requests and 3,423 simulated seconds**, worst slice 137s
    of the 1,200s per-slice budget; but a case can run after **two slices,
    20 requests and 211 seconds**, and the rest is read behind it. Every
    case reads **nothing**: the one-hour case that used to need its own
    read costs 0 requests. Under the previous per-case design the same
    fixture refused on the first request; under the previous
    whole-range-at-once build it would have spent hours before showing
    anything, which is what the slicing is for.
    **Every field is counted before it is paged**, and 150 of those 312
    requests are those counts - one cheap `cardinality` aggregation per
    field per slice. They are there because the default field set is every
    identifier a map could list, and a site may type an identifier
    anything: an id-shaped field with a fresh value on nearly every
    document (a per-request reference) was paged to `vocabulary.max` and
    only then refused - 51 requests, the slice abandoned, retried,
    abandoned again, **and no case ever ran**. Counted first, a field over
    the cap is never paged. If the site map left the field set to the
    default, the field is **left out**, the build carries on, and the
    decision is saved for a day so later slices and restarts do not ask
    again. If the map lists that field in `vocabulary.fields`, the slice
    is still refused - the site asked for that field by name, and reading
    most of it is not that - with a message naming the field and saying to
    remove it or raise the cap. A cardinality count is approximate, so a
    field within 5% of the cap is read whichever way keeps the build
    running: left out of a default set, paged when the map lists it (where
    the exact page-time count then decides). The es-eval gate
    `over_cap_field_left_out` measures it on an invented field with 5,500
    distinct values a day against a 5,000 cap: **6 requests then a refused
    slice before, 1 count for the whole cover after**, with the first case
    still served.
    **Caps and progress, as counts:** every build logs values per field
    against the cap, skips by reason, requests and seconds, never a value;
    `es-smoke` prints build progress while it runs and then a `VOCAB` line
    with the counts, the range covered, its age, `NEAR CAP` at 80% and the
    fields left out - `NOT READ` for what the map omits, `OVER CAP, NOT
    READ` with its count for what the build found too wide, `NOT READ
    NOW` with its range for a field read under an earlier field set whose
    names are kept but no longer topped up.
    **The cover is kept per field.** It was one range for the cluster, so
    a field added to `vocabulary.fields` after a 30-day cover existed was
    read for the ten-minute top-up and then claimed for thirty days, and a
    tenant named in text a week earlier was readable under `ready`. Now
    each field has its own range, the saved file holds nothing else, a
    case is served only when every field read meets the first-build rule,
    and a field short of cover is **backfilled** on slices of its own,
    newest first, without re-reading the fields that have it; the `VOCAB`
    line, es-login and the refusal name the field and the slices left.
    `field_added_backfilled` measures it: before, the new field claimed
    30 days and the week-old name was readable; after, **17 refusals with
    0 requests from the case, served after 2 slices (4 requests, 53
    simulated seconds), the whole backfill 30 slices, 60 requests and 649
    simulated seconds with 0 requests on the field that already had
    cover**, and the name hidden once its day is read. A vocabulary file
    saved before this (one range, no per-field record) is not trusted and
    the next sign-in pays a first build.
    **Fails closed, and nothing is learnt from a partial read of a field
    that is kept:** an unreadable, partial or misshapen reply, a *listed*
    field over `vocabulary.max` (50,000), or a build past its budget
    abandons the build and leaves the saved vocabulary exactly as it was,
    to be retried at the next sign-in or tick; a configured index a
    cluster lacks reads as no values (`ignore_unavailable`). A field left
    out for being over the cap is not a partial read of it: what it
    returned is dropped and the field is absent, never short.
    **Short and ordinary names:** a value made only of log words
    (`Failed`, `Warning`), a stopword (`default`), a value with no letters
    (`2026`), a one-word value shorter than four characters (`HR`, `Ops`)
    and a one-word value on the fixed `ORDINARY_NAME_WORDS` list
    (`Archive`, `Backup`, `Production`, `Exports`; the structural path words
    are on it) are never vocabulary, and an organisation's core without
    its legal suffix (`Archive` of `Archive AG`) is held to the same rules.
    A fixed list, not the system dictionary, so what is hidden does not
    depend on the machine. **Say plainly what this costs: a one-word
    tenant name the skip rules drop stays readable in message text**, and
    plenty of real tenants are one word. Of eight invented one-word names
    in the es-eval fixture, three are dropped (`Archive` and `Vault` as
    ordinary words, `Ops` as too short) and two of those are then readable
    on the page; the third is caught by tier 2, which is luck rather than
    a rule to lean on. A site whose customer is called `Vault` has to seed
    that name with `--term` - the vocabulary will not find it, by design,
    because registering `Vault` would erase the word from every message. **What that leaves unprotected:** those names in
    free text until a page shows them in their own field (the field itself
    is always labelled). **Which messages lose readability:** every
    occurrence of a vocabulary name, in any case, in every text field: a
    one-word name off the list (`Kittiwake`, `Brackenvault`) hides that
    word, and a multi-word name of ordinary words (`Legal Hold`, `Daily
    Backup`) hides that exact phrase, though never its words alone. On the
    es-eval fixture every word the vocabulary hid was part of a customer
    name; no ordinary word and no log level or outcome changed.
    `es_schema`'s label total grows by the number of names in the window,
    which tells Claude how many tenants, resources and jobs exist. **Not
    covered:** a name not logged in its field within the window, a name
    only in a glob-matched field, and a name spelled differently in text
    than in its field.
    **What building once per cluster costs, stated plainly.** The first
    sign-in takes minutes before any case can run, and `es-login` waits
    there printing progress; on a large estate that is the slow part of
    starting work. The names are **written to disk** -
    `out/es/vocabulary.json`, 0600 in a 0700 directory, gitignored, never
    in the repo - because a build this expensive cannot be repeated per
    session; that file holds every customer name on the cluster, which is
    more than any one case vault ever held, and deleting it just means the
    next sign-in rebuilds. A name **older than the first build's range**
    (`vocabulary.days`, 30 days by default) is not in it, and neither is
    one logged in the gap since the last ten-minute top-up. If a top-up
    fails the bridge keeps serving the vocabulary it has - complete for
    its range, just stale - and says so on the `VOCAB` line rather than
    refusing; that is the same risk the refresh interval already accepts.
    The earlier design let the case's own time window decide what was
    read, which made a page's cover depend on the window asked for; that
    is gone with the window, and so is the declared miss that went with it.
    **And the cap's cost, which got quieter rather than smaller: a real
    name field with more distinct values than `vocabulary.max` is now left
    unread under the default field set, so its values stay readable in
    message text.** Before, a field that wide took the whole slice down,
    which nobody could miss; now the build finishes and the field is
    simply absent. Nothing refuses, the page looks clean, and **the
    `VOCAB` line is the only place anyone is told** - which is why it
    names the field and its count. Raise the cap if the field is worth the
    pages (one per thousand values per slice), or list the field in
    `vocabulary.fields` to get the loud failure back.
  - *A keep field is a declaration, and declarations get checked.* "Keep"
    means the site said the field holds nothing sensitive - levels,
    outcomes, counters, timestamps. A real cluster's level field held, among
    the usual `info`/`Warning`/`ERR` spellings, a SharePoint personal-site
    URL with a person's name in its path, once a day; it would have reached
    Claude both in hits and as a bucket key when the field's values are
    aggregated, which the session instructions tell Claude to do before
    filtering. So every string keep value now gets the pass a text field
    gets minus tier 2: tier 1's shared recognizers plus the known-value
    sweep, in hit leaves and in aggregation bucket keys, with a match
    replaced exactly as it would be in a message and the bucket kept as one
    bucket under its rewritten key. An ordinary value matches nothing and
    comes back byte-for-byte - the es-eval gate `keep_values_readable`
    holds `info`, `Information`, `INFO`, `warn`, `wrn`, `err`, `Critical`,
    `success` and `failure` to that, as hit values, as bucket keys and as
    an exact filter that still matches - and the `keep_leak_closed` gate
    shows the invented URL hidden both ways (it leaked both ways before the
    pass). The costs: a keep value tier 1 recognises is now labelled, so
    filtering by *that* value no longer works (its field takes literals,
    not labels) - for a value like this one, that is the point; and one
    tier-1 detection per distinct non-numeric keep value per session,
    behind a cache, with purely time-shaped strings (timestamps, versions,
    durations - most keep values on a page) skipped outright, so es-eval
    is not measurably slower. Tier 2 deliberately stays off keep fields: a
    classifier guessing at names inside level spellings is how `Critical`
    stops being filterable.
  - *Spellings are not normalised.* `log.level` on a real cluster holds
    `err`, `Error` and `ERROR` side by side; an exact filter on one spelling
    looks like absence. `es_schema` and the session instructions tell Claude
    to aggregate a keep field's actual values first and then filter with
    `in` across the spellings it saw; nothing rewrites the stored values.
  - *Guesses can be confirmed.* A phrase on a text field can confirm a
    guessed plain word by its hit count. This is declared, logged and
    capped per query, but not across queries.
  - *Refusal codes say a little.* A `known_value` refusal tells the model
    that a word it typed is a value the case already holds.
  - *Prompt-check limits.* The interactive check is a hook with a 120-second
    timeout. Whether Claude Code blocks or passes a prompt whose hook timed
    out is not verified, and should not be relied on. Words of
    three letters or fewer from inside a held value are not refused, so
    `.com` hosts stay askable.
  - *One call at a time.* The bridge serves calls one by one, and a
    polling search holds the others. The name vocabulary's build shares
    that loop, a page at a time, so during a build the bridge answers
    between pages rather than between builds.
  - *Signing in is slow now.* The vocabulary build runs once per cluster
    at `es-login` and takes minutes on a large estate; cases are refused
    (`vocabulary_building`) until it finishes, and `es-login` prints its
    progress while you wait.
- **Streaming adds a small delay and trusts the vault's label set.** A delta
  is held back only while the tail of the stream is still the prefix of a
  pseudonym the vault holds, so plain prose is released immediately and the
  worst case is one label length while a label is actually arriving
  (previously every delta was held a full label length: on a sample stream
  the mean lag fell from ~21 to ~2 characters, measured by
  `test_holdback_releases_plain_text_immediately_and_lag_is_small`). A label the model invents is passed through unchanged and named in
  the log and in `X-Hider-Unknown-Labels`; it is not, and cannot be, restored.
- **The sweep is identifiers only, by boundary, and word-like values are
  case-sensitive.** It catches a value the vault already knows, at word
  boundaries, whatever its length. Shaped values (GUIDs, IPs, hosts, case
  numbers) match in any case; person and org values match only in the casing
  the vault stored plus its Title/UPPER forms, because those are the values
  that are also ordinary words. Measured on a vault built from 600 corpus
  lines plus operator prose and 200 collision-dense innocent prompts
  (`test_sweep_wordlike_values_are_case_sensitive_and_measured`): matching
  everything case-insensitively wrongly rewrote 611 of 4,161 innocent words;
  the current policy rewrites 142, all of them the identical word in the
  identical casing, and sweeps every short identifier mentioned as learned or
  uppercased. The accepted trade: a name the user lowercases ("call ann")
  crosses to the provider, 37 of 200 mentioning prompts on that set, and the
  leftover check shares the sweep's pattern so a skipped lowercase name is
  never refused as a leftover. A name the vault has never seen and tier 2
  misses is still a tier 2 miss; the sweep narrows the window, it does not
  close it.
- **Tier 2 vaults generic words as organisations.** Given ordinary operator
  prose, the classifier stores single capitalised words such as "Group",
  "Holdings" or "Partners" as ORG_NAME values, and the sweep then rewrites
  them in every later request where they appear capitalised ("the Partners
  meeting"). This is a classifier precision gap, not a sweep gap: the fix is
  training-grammar and feature work in `hider/classifier.py`, owner tier 2,
  deliberately not patched over in the sweep where it would hide the
  misclassification instead of fixing it.
- **The utility number is one model, one excerpt, fifteen questions.** It
  shows the pseudonym design does not cost accuracy on counting and
  which-value questions over a short excerpt. Longer excerpts, reasoning
  questions, and other models have not been tried, and the per-question
  results in `out/utility.json` matter more than the headline.
- **Redaction in the gateway is serialised.** One request's tiers run at a
  time, because the classifier, the vault and the stats are shared and not
  thread-safe; the upstream call and the stream rewrite run concurrently.
  Throughput is bounded by tier 2's half-millisecond per line, which is far
  from the bottleneck for a workstation gateway and would be the first thing
  to change for a shared one.
- **Tier 3's injection number is one model, one small run.** `gpt-4o-mini`
  caught all 5 injection-adjacent cases in the one recorded run
  (`cassettes/tier3-injection-run1.jsonl`). That is evidence this model
  did not fold under these five specific attempts, not a general injection-
  resistance claim for any LLM slotted into this tier - a different model, a
  larger or more creative payload set, or a longer run could read differently,
  and none of those have been tried.
- **Cost figures are list price.** Where a provider returns token counts
  (tier 3, the utility eval, the gateway) the tokens are measured and the
  dollars are those tokens at the published rate; a model whose rate is not in
  `llm_backend.PRICES_USD_PER_M` is reported as unpriced rather than guessed.
  The managed-NER comparison in `eval` is still an assumed per-character rate.
- **The two tier 1 gaps that were left visible in the numbers are now closed.**
  Windows profile paths written with forward slashes are matched by a
  separator character class, including paths that mix separators, which is
  what string concatenation across layers produces. Zero-padded IPv4 octets
  are covered by a recognizer that fires only on the padded shape; stock
  Presidio matched the quad and then discarded it because Python's `ipaddress`
  rejects leading zeros. UNC home paths stay backslash-only on purpose:
  `//host/users/...` is indistinguishable from the tail of an ordinary URL, so
  widening it would swallow every `graph.microsoft.com/users/<upn>` call as a
  filesystem path.
- **Customer file paths: tier 1 hides each name, not the whole path.**
  `recognizers.CustomerPathRecognizer` labels every customer folder and file
  name in a rooted path (drive, UNC, `~/`, leading slash, a library name such
  as `Shared Documents/`). Each name gets its own stable label:
  `/Sites/<Folder-01>/Shared Documents/<Folder-02>/<File-01>.docx`.
  Separators, the extension, version segments and the structural names in
  `hider/paths.py` stay readable (`path_structure` in `hider.local.json` adds
  site ones).
  - *What this default keeps, and what it costs.* An engineer can follow one
    file through a bundle, see that two files share a folder, and see the
    path's depth and file type. Those same things are visible to the
    provider. Names are compared as `paths.norm` reads them (case-folded,
    `%20`, doubled and non-breaking spaces as one space), so `FINANCE`,
    `Finance` and `Board%20Notes` / `Board Notes` share a label, and one
    file keeps one label across hits, pages and spellings. A label is per
    name, not per path: two different `Budget.docx`
    files in two folders share `<File-01>`, and their folder labels tell
    them apart.
  - *What stays readable on purpose.* Paths to source files and program
    binaries, whole (a customer-named repository or install folder in one
    stays readable). Folders under a system root (`/var`, `/usr`, `/opt`,
    `C:\Windows`, `Program Files`, `ProgramData`) or a hidden folder
    (`~/.cache/<app>`); only a document name under one is labelled. API
    routes: a leading-slash path after an HTTP method, under an API root, or
    lower-case with nothing a document path has. Application file names such
    as `agent.log` or `state.json`.
  - *A file name is labelled whole or not at all.* A blind test on real
    bundles found 14 of 75 paths coming out as `<Folder-03> payroll.xlsb`:
    a folder label over the first words of a file name, the rest readable.
    Four readers fell back to the title-case rule: an unknown extension
    (`.xlsb`, `.xlsl`), a colon (and in a quoted path the whole name stayed
    readable), a doubled or non-breaking space, and more than eight words.
    The last segment is now read up to sixteen more words to the first known
    extension, else the last unknown one, over colons, commas, codes such as
    `WO-12345`, amounts and space runs. A known extension stays readable
    (`.xlsb` and the rest of the Office family are now known); an unknown
    one is hidden with the name (`<File-01>`), because nothing says it is
    not part of it. Each shape is a `path-file-*` case.
  - *What that costs.* When unsure the reader errs long: prose between an
    unquoted folder path and a file named later on the same line, within
    sixteen words, is hidden with the name (`Restore to C:\Exports\<File-01>.xlsx
    for the audit`). The same reach closed two older leaks, where a spaced
    name ending in `.log` stayed readable whole as an application artifact.
    A one-word artifact name (`agent.log`) still stays readable.
  - *Declared misses, each an adversarial case.* An unquoted file name of
    more than sixteen words. An unquoted file name with no extension
    followed by prose (the same miss as the lower-case last folder below).
    A folder path followed only by capitalised words and then a source
    file (`...\Cormorant Quay Done See Program.cs`): a spaced program name
    is exactly that shape (`Agent Host Service.exe`), so the path stays
    readable whole. With any lower-case word or sentence punctuation in
    between (`...\Cormorant Quay completed, see Program.cs`) the path now
    ends at the folder, which is labelled; the cost is that a program name
    with lower-case words (`D:\Apps\Backup Agent\Agent host service.exe`)
    outside a system root is read as a customer folder path and labelled.
    A path with no root
    (`Harbor Ridge/Budget.docx`). A bare file name in prose. A lower-case
    last folder with spaces and no extension, followed by prose (only its
    first word is labelled). Customer folders inside a Windows profile path's
    tail, which `windows_user_path` keeps readable: changing its pseudonym
    shape would re-record the utility cassette. Customer folders under a
    system root, and in source or binary paths.
  - *Tier 2 and structure.* `pipeline.in_structural_path_segment` drops a
    tier 2 span that lies inside path segments which are all structural
    names, bounded by separators on both sides: the `Shared Documents`
    between two folder labels and the `Files` of `C:\Program Files\` stay
    readable with the classifier and the spaCy backend both. A name on a
    non-structural segment in the same path is still tier 2's to label, a
    structural word in prose (no separators) is still labelled as before,
    and a final segment with no closing separator is too - the safe
    direction, over-redacting structure rather than leaking a name. No
    tier 1 span is touched and the model is unchanged. Separately, an
    `es-research` prompt that names a customer path is refused by type
    (`PATH_SEGMENT`, `FILE_NAME`).
- **A vaulted credential is worse than a missed one, and five kinds were
  being vaulted.** A pseudonymising tier that claims a credential leaves the
  secret in the text under a label *and* writes it to `vault.json` under a
  reversible mapping, so the leak persists after the request is over. Found
  by running invented values through `hider redact`: a password in URL
  userinfo was read as an email address and pseudonymised (with the username
  left in the clear), an AWS secret access key and both cookie and set-cookie
  values were claimed by tier 2 as organisation names, PEM private key body
  lines likewise, and `Authorization: Basic` passed through untouched. All
  are now destroyed by tier 1 rules (`url_userinfo`, `http_credential_header`,
  `CookieHeaderRecognizer`, `AwsSecretKeyRecognizer`,
  `PrivateKeyBlockRecognizer`), and `pipeline.resolve` already prefers a
  secret span over an overlapping identifier span, which is what makes the
  userinfo fix beat the address rule. Two deliberate over-destructions come
  with it, both measured at zero false redaction on the clean corpus: *every*
  cookie value goes, not just session-looking ones, because cookie names are
  not a reliable signal; and a line consisting of nothing but a 40+ character
  base64 run goes, which also catches public certificate bodies. Cookie names,
  cookie attributes and the PEM `BEGIN`/`END` markers are kept on purpose, so
  the line still shows what was removed.
- **Three more shapes a blind comparison found, now destroyed by tier 1.**
  Reading another tool's pattern set (`docs/pasteguard-comparison.md`)
  turned up three credentials Hider let through: a vendor key whose prefix
  carries an underscore rather than a hyphen (`sk_live_…`, which the
  prefix rule's hyphen missed), a key name ending in `_SECRET` assigned
  with `=` or `:` (`APP_SECRET=987d7d7d7d7d23a`), and a password assigned
  with a colon (`db_password: PassW)1rd`, the YAML spelling — the
  equals-sign form was already covered by the connection-string rule).
  All three were readable or, worse, vaulted by tier 2 as organisation
  names. The last two are `EnvCredentialRecognizer`, which reads the key
  *name* as its evidence and reports only the value, so `db_password` and
  the rest of the line survive and still say what was removed.
  **What that costs, measured rather than asserted.** A rule triggered by
  a key name gets a chance to destroy something harmless every time one
  appears, so there is a second fixed clean unit beside the path
  lookalikes — 17 lines of `client_secret_expires_at: 0`,
  `password: required`, `db_password: ********`, `SECRET_KEY rotation
  scheduled`, `SECRET_ROTATED=true`, `sk_live_short`, `password_policy:
  strict` — and `hider eval` reports it on its own line: **0 of 17 lines
  changed**, with the generated clean figure still 0.0000. Three guards do
  that work: the key name must *end* at the credential word, the value
  must have an alphanumeric and not be all digits (masks and counts), and
  a short fixed list of config vocabulary (`null`, `required`, `strict`,
  `redacted`, …) is never a secret. That list is the one place tier 1
  reads English, and it stays short on purpose: every word added to it is
  a password that then leaks.
  **The declared misses, kept inside the unit so they are counted:**
  `db_password: unchanged since install` and
  `APP_SECRET=placeholder_value_here` are destroyed, because an ordinary
  English word to the right of a credential key name cannot be told from a
  secret without reading the sentence and the safe direction is to
  destroy. Also missed: a secret shorter than six characters, and the tail
  of a value containing a comma or semicolon.
- **Windows and Microsoft identifiers are pseudonymised, with the well-known
  constants fenced off.** `DOMAIN\user` logons, domain and Azure AD SIDs,
  certificate thumbprints, `*.onmicrosoft.com` tenant domains in plain log
  text (jsonscrub already caught them in JSON), Microsoft support trackingIDs
  and formatted phone numbers all identify a customer, so they go to the vault
  under shape-preserving pseudonyms rather than being destroyed. Each sits one
  step from something that must survive, and the fences are explicit and
  tested: the SID rule requires the `-21-` / `-12-1-` domain subauthorities so
  well-known SIDs (`S-1-5-18`, `S-1-5-32-544`) cannot match; the logon rule
  denylists well-known authorities so `NT AUTHORITY\SYSTEM` and
  `BUILTIN\Administrators` survive verbatim; the thumbprint rule is gated on a
  naming word because bare 40-hex is every git commit hash; the trackingID
  rule is gated on its label like the case-number rule. Phone matching uses
  the `phonenumbers` library behind a hard gate - digits plus `+ - ( )` and
  spaces only, never a pure digit run - because unfenced it redacted byte
  counts, the eight-digit case shape, and the head of every bracketed log
  timestamp (measured: 96 of 1,000 clean lines, rejected). The declared
  misses: unformatted (`call 4255550147`) and dot-separated phone spellings.
  A domain SID's pseudonym keeps the RID (RID 500 *means* built-in
  Administrator; a bare RID without its domain identifies nobody); an Azure AD
  SID's pseudonym keeps nothing, because its dwords are the user's objectId.
  Tenant-domain pseudonyms share the tenant ordinal with UPN domains and site
  URLs, so `contoso.onmicrosoft.com` and `anna@contoso.com` stay correlated,
  and they end in `.onmicrosoft.example` so a pseudonym can never collide with
  a real tenant. One tier 2 precision rule came out of the same probe: a token
  straight after a backslash is a path or principal segment, never a name in
  prose - before it, `BUILTIN\Administrators` had "Administrators" vaulted as
  an organisation.
- **URLs, paths and Azure resource names are pseudonymised; vendor hosts stay
  readable.** Document URLs with unencoded spaces are covered by a
  space-tolerant tail fenced twice (it must contain a path separator and end
  in a document extension, so prose after a URL is never swallowed; a
  space-separated file name in the *final* segment still leaks its tail -
  pinned by a test as the declared remainder). The identity segment of a
  hostless OneDrive `/personal/<upn-with-underscores>/` path gets its own user
  ordinal (the underscore flattening is not invertible, so it cannot share the
  owner's UPN vault entry). Key vault URLs map to
  `vault-NN.vault.azure.example/secrets/secret-NN`, vault and secret ordinals
  kept separate so co-location stays visible. Exchange item and folder ids
  (`AAMkAD…`) become `<ExchangeId-NN>`; an id alone on a wrapped line is
  claimed by the bare-base64-line credential rule instead and destroyed -
  correlation lost, nothing leaked, declared in the adversarial case. Shared
  vendor endpoints (`graph.microsoft.com`, `login.microsoftonline.com`,
  `outlook.office365.com`) survive verbatim, tested as intent. Customer
  domains outside the internal suffix list (`backup.fabrikamedu.org`) are
  closed: any public-TLD FQDN that is not a known vendor service is claimed as
  a customer host, in prose as well as in host positions, failing toward
  redaction. The vendor judgement lives in one place, `hider/vendors.py` - a
  pair test (vendor suffix AND vendor service label, so `api.slack.com` is the
  vendor and `contoso.slack.com` is a customer), with the repo carrying a
  conservative core list and `hider.local.json` extending it per site. The
  JSON scrubber and the plain-log path both consume it, replacing the two
  lists they used to keep separately; the unification also made the suffix
  match label-aligned, closing a `notmicrosoft.com`-style hole. The fences -
  a public-TLD allowlist, the shared file-extension list, the mixed-case
  namespace rule, and a lookahead that refuses to match inside a longer
  dotted chain like `System.Net.Sockets` - are pinned by tests, and the same
  lookalikes are seeded into the generated clean corpus so the 0.0%
  false-redaction figure measures them on every run. Declared misses: domains
  on TLDs outside the allowlist, TitleCase-spelled domains, and domains whose
  TLD collides with a source-file extension (`.py`, `.md`, `.rs`), where
  file names outnumber real hosts in a log bundle by orders of magnitude.
  Pseudonyms keep the TLD (`host-01.tenant-01.example.org`) and share the
  tenant ordinal with UPN domains and onmicrosoft tenants, so one customer's
  hosts, mailboxes and tenant domains stay one correlated entity.
- **Tier 1 throughput has regressed roughly 9x and the old figure was stale.**
  The table above used to claim ~136 microseconds per line; re-measured on
  this commit it is **~1.2 milliseconds per line** across 31 recognizers,
  single threaded. The cause is simply volume — every recognizer added for
  vendor credentials, Windows and Microsoft identifiers, URLs, Azure resources
  and customer domains runs over every line, and `phonenumbers` is the most
  expensive of them. It is still comfortably inside the batch path's budget
  and inside a single request's, but the gateway serialises redaction under
  one lock, so a bundle of a few thousand lines now costs seconds rather than
  fractions of one. Worth profiling (ordering cheap patterns first, or a
  single combined scan) before a shared deployment rather than a workstation
  pilot.
- **Dotted names: namespaces out, organisations only half in.** Tier 2 labels
  high-entropy capitalised tokens as organisations, and a .NET namespace is
  made of them, so every bundle used to write its exception type names into
  the vault under `ORG_NAME` — measured at **187 false spans across 145 of
  1,000 clean lines** once the namespaces were seeded into the clean corpus.
  `pipeline.in_dotted_chain` now suppresses a tier 2 span sitting inside a
  dotted chain of three or more labels. The floor is structural rather than a
  vocabulary of namespace roots, because a vocabulary rots and a shape does
  not, and it is three rather than two so that one-dot organisation names stay
  catchable. Measured cost of the rule: 187 of 187 false spans removed, and
  nothing lost on the dotted organisations tier 2 catches today. Two declared
  misses sit on either side of the floor, each with an adversarial case and a
  test that pins it:
  - **below the floor**, a two-label namespace tail
    (`Newtonsoft.JsonSerializationException`) is still claimed and still
    vaulted. It is deliberately *not* in the clean corpus, since measuring a
    declared miss as a failure only produces a red test nobody can act on. The
    fix belongs in the classifier's training grammar, which should learn that
    a CamelCase `*Exception` token is not a company.
  - **above the floor**, a three-label organisation (`Wood.Partners.Group`) is
    suppressed.
- **The dotted-organisation head leak is an open tier 2 gap, tracked as
  separate work.** Across five invented dotted organisations, *none* is caught
  whole: `Wood.Partners` scores 0.375 against the pipeline's 0.4 floor and is
  missed outright, while `Tailspin.Industries` is caught only from the dot
  onward, `Acme.Holdings` only as `.Holdings` and `Fabrikam.Group` only as
  `Fabrikam` — so one half leaks and the other is vaulted under a name that is
  not the organisation. This is the whole of the 99.65% free-text recall above:
  both misses are this gap, left in the corpus rather than papered over.
  Suppression cannot fix it in either direction, since a tier may only add or
  remove spans and never widen one; the fix is a span-widening pass over
  dotted chains or training-grammar work in `classifier.py`. The three-label
  floor stops deliberately short of this line so the gap stays measurable.
- **Vendor credential prefixes are detected but not generated.** GitHub PATs
  (`ghp_`, `github_pat_`), AWS access key ids (`AKIA`, `ASIA` and the other
  resource-type prefixes), Google API keys (`AIza`), Slack tokens (`xox*`) and
  Entra client secrets are destroyed by `recognizers.vendor_credential`, which
  reports them as `API_KEY` because the handling class is identical and a
  detector has no reason to tell a GitHub PAT from a Slack token. They are
  measured by the `vendor-*` adversarial cases and by `test_recognizers.py`,
  **not** by the headline recall figure, because they are not in the generated
  corpus. That is a deliberate trade: the generator draws every unit from one
  RNG stream, so adding them to a template reshuffles the whole bundle, shifts
  the utility excerpt and invalidates the committed utility cassette, which
  cannot be re-recorded without a live key. Putting them in the recall corpus
  is a follow-up that has to be done together with a re-record.
  The AWS key-id rule matches case-insensitively, the opposite call from the
  pod-id rule: destroying a token that merely looked like a key id costs a
  line of triage detail, while missing one puts a live credential in a
  provider's request log.
- **The committed tier 3 injection cassette is stale.** It predates both the
  zero-padded IPv4 fix (which changed that line's residue) and the seven
  adversarial lines added for the vendor, path and credential cases, which are
  segments it has never seen. Replaying it now reports 31 degraded units rather than 1,
  and `eval` fails closed on them, as it should. The injection figure itself
  is unaffected, since those cases are separate segments. Re-record before
  quoting any tier 3 number from it.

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

## License

MIT. See [LICENSE](LICENSE).

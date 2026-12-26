# The design

Moved verbatim from the README, which keeps the summary and links here.
The rules a change to this area must not break are in
[`AGENTS.md`](../AGENTS.md); the history, measurements and declared misses
behind them are in [`detection-gaps.md`](detection-gaps.md).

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

## What the gateway forwards

Only `/v1/chat/completions` and `/v1/completions`, with allowlisted headers,
fields, roles and plain text content (`hider/proxy.py`). Tools, images,
metadata and unknown fields are refused with 400 before the upstream is
contacted; an unlisted header is dropped.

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

# Hider

**Redact support logs before they reach an LLM, and keep the answers useful.**
Identifiers become stable pseudonyms that keep their shape, credentials are
destroyed, and the model's answer comes back with the real values put back in.

```
in:  WARN sync failed for anna.novak@contoso.com from 10.20.30.40, tenant contoso.sharepoint.com, ticket opened by Maria Lopez
out: WARN sync failed for user-01@tenant-01.example from 203.0.113.2, tenant https://tenant-01.sharepoint.example/spaces/Space-01, ticket opened by <Person-01>
```

99.76% recall on shaped identifiers (stock Presidio patterns: 17.32%), 0.0%
false redactions on 1,000 clean lines, all on a synthetic corpus; see
[Measured](#measured). Start with the [five-minute quickstart](docs/quickstart.md).

## What it is

A redaction layer for log bundles on their way to a third-party LLM provider,
and an OpenAI-compatible gateway that enforces it in the request path. The
provider sees pseudonyms and destroyed credentials; the caller sees real
values in the answer. Fail closed: a request whose redaction degraded is
refused, never forwarded.

No real data has ever been in this repository. Templates hold typed
placeholders; every value in the corpus, the metrics and the report is
generated locally.

## Why it exists

A support engineer with a 400 MB log bundle and a stalled ticket wants to ask a
model what the logs say. Doing that sends mailbox addresses, tenant names,
internal hostnames and, often enough, live bearer tokens to a processor nobody
signed a data-processing agreement with. Blocking it does not work; people
paste excerpts anyway. So the request path gets a redaction layer instead, and
it has to keep the answers useful, or it gets bypassed too: replacing
everything with `***` is trivially safe and worthless, because you can no
longer tell that line 4,000 and line 91,000 are the same session.

## How it works

Three tiers, cheapest first, each seeing only what the ones before it left:

- **Tier 1, regex.** Credentials and shaped identifiers (the shapes generic
  PII tooling misses too: tenant-bearing URLs, pre-signed URLs, bearer tokens).
- **Tier 2, a local classifier.** Free-text names and organisations, trained
  here on a synthetic corpus. `--tier2 spacy` is the alternate backend.
- **Tier 3, an LLM pass** (optional, off by default). Only what tier 2 could
  not resolve; its output is a finding only if it quotes the input verbatim.

Identifiers keep their shape (`user-01@tenant-01.example` is still an
address), so cross-line correlation survives. Credentials are destroyed, never
stored. A vault maps pseudonyms back for the answer. An OpenAI-compatible
gateway (`python -m hider proxy`) applies all of it in flight, to streamed
replies too, and logs one row per request.

Three invariants, enforced by tests: **monotonicity** (a later tier may only
add redactions, which is why a model may sit in this path at all), **fail
closed**, and **secrets destroyed, identifiers pseudonymised** (decided by the
entity spec, never a call site).

The design in full, with the cost controls and the sweep: [`docs/design.md`](docs/design.md).

## Measured

From `python -m hider eval` on a 5,121-line synthetic bundle with 6,790 planted
values across 18 entity types:

| | |
|---|---|
| Recall on shaped identifier types | 99.76% |
| Same corpus, stock Presidio patterns only | 17.32% |
| Recall on free-text names and orgs (tier 2 classifier, floor 0.75) | 99.65% |
| False-redaction rate on 1,000 known-clean lines | 0.0% |
| Seeded values still findable verbatim in the output | 0 unexplained, 5 known gap |
| Adversarial surprises across 89 hostile placements | 0 |

Every number carries its caveat and its command: [`docs/measured.md`](docs/measured.md).

## Run it

```sh
python -m venv .venv && .venv/bin/pip install -r requirements.txt

.venv/bin/python -m hider eval          # metrics + HTML report into out/
.venv/bin/python -m pytest              # the whole suite, no network, no keys
.venv/bin/python -m hider redact FILE --log out/decisions.jsonl --vault out/vault.json
.venv/bin/python -m hider proxy --upstream https://api.openai.com \
    --listen 127.0.0.1:8787 --vault out/vault.json --log out/proxy-decisions.jsonl
```

Point any OpenAI-compatible client at `http://127.0.0.1:8787` and redaction
happens in flight. Each response carries `X-Hider-Request-Id`; `GET /healthz`
returns the configuration and the cumulative counters.

Also built in, all loopback-only and keyless:

- **JSON exports and a local web UI**: `python -m hider serve` on
  `127.0.0.1:8790`, with a restricted Claude Code bridge over the obfuscated
  file. [`docs/reference.md`](docs/reference.md).
- **Live Elasticsearch research**: Claude Code investigates a case through a
  closed query grammar, seeing every customer value as a label.
  [`docs/elasticsearch.md`](docs/elasticsearch.md).
- **Site profiles**: your own identifier shapes in an uncommitted file, never
  in the repo. [`docs/reference.md`](docs/reference.md).

## Limitations

The digest: the corpus is synthetic (recall is an upper bound); one person
wrote both sides of the contract; tier 2's recall is a model's recall; the
tier 3 injection and utility figures are one model, one run each; redaction in
the gateway is serialised. Each has its paragraph, owner and cost, with the
full list, in [`docs/limitations.md`](docs/limitations.md).

## Reading further

| Want | Read |
|---|---|
| Five minutes, clone to a redacted line | [`docs/quickstart.md`](docs/quickstart.md) |
| The design, the tiers, the invariants | [`docs/design.md`](docs/design.md) |
| Every figure with its caveat | [`docs/measured.md`](docs/measured.md) |
| Every declared miss and its cost | [`docs/limitations.md`](docs/limitations.md) |
| Commands, profiles, the code layout, how numbers avoid being circular | [`docs/reference.md`](docs/reference.md) |
| The live Elasticsearch bridge | [`docs/elasticsearch.md`](docs/elasticsearch.md) |
| Contributing, and reporting a redaction mistake | [`CONTRIBUTING.md`](CONTRIBUTING.md) |
| Orientation for a contributor or a coding agent | [`AGENTS.md`](AGENTS.md) |

## License

MIT. See [LICENSE](LICENSE).

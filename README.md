# Hider

**Redact support logs before they reach an LLM, and keep the answers useful.**
Identifiers become stable pseudonyms that keep their shape, credentials are
destroyed, and the model's answer comes back with the real values put back in.

![The same account fails twice. The model sees user-01 both times and a redaction marker in place of the password. Hider restores anna@example.com in the answer.](docs/images/gateway.svg)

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

In the default gateway configuration, detection runs locally. The vault
stays on your machine and restores identifiers in the answer.

```mermaid
flowchart LR
    A[Client] -->|Logs| R
    subgraph H[Local Hider gateway]
        R[Regex] --> C[Local classifier]
        C --> P[Pseudonymise] --> S[Sweep]
        R -->|Credentials| D[Destroy]
        P -. Identifiers .-> V[(Vault)]
        V -. Known labels .-> S
        V -. Original values .-> B[Restore answer]
    end
    S -->|Redacted logs| M[External model]
    M -->|Answer with labels| B
    B --> A
```

If a tier fails, the gateway returns HTTP 503 before contacting the upstream
model. The optional third tier runs after the classifier and before the sweep.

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

![Shaped identifier recall on the same synthetic corpus. Hider 99.76%, stock Presidio 17.32%.](docs/images/recall.svg)

`python -m hider eval` tests a 5,121-line synthetic bundle with 6,790 planted
values across 18 entity types.

| Additional checks | Result |
|---|---|
| Recall on free-text names and orgs (tier 2 classifier, floor 0.75) | 99.65% |
| False-redaction rate on 1,000 known-clean lines | 0.0% |
| Seeded values still findable verbatim in the output | 0 unexplained, 5 known gap |
| Adversarial surprises across 89 hostile placements | 0 |

**Can the model still answer questions?** In one recorded run, Claude Haiku 4.5
answered 9 of 15 questions correctly on raw logs and 10 of 15 on redacted logs.
That small sample showed no loss in accuracy. It cannot establish an improvement.

Every number carries its caveat and its command: [`docs/measured.md`](docs/measured.md).

## Investigate live logs with Claude Code

Claude Code searches Elasticsearch through a restricted set of tools. The
case page shows what Claude sees on the left and restores names locally on
the right. Turn on **Hold** to inspect a reply, hide another name, or refuse
the reply before Claude sees it.

![Illustrated synthetic case. Claude searches for Org-01. An engineer reviews and releases the result. The local view shows two failed job records for Contoso Group.](docs/images/case.gif)

Try the [case page](docs/es/session.md#the-case-page) with synthetic data
using `python -m hider case --demo`, or read the
[Elasticsearch setup guide](docs/elasticsearch.md).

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

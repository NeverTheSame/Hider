# Positioning (draft)

Every figure in these drafts is from the README's "Measured" section, which
is reproduced by `python -m hider eval` and the committed cassettes. Do not
add a number that is not there. Where a figure has a caveat in the README,
the caveat goes with it.

## One sentence

Hider redacts support logs before they reach an LLM provider, replacing
identifiers with stable pseudonyms that keep their shape and destroying
credentials, so the answer stays useful and the provider never sees the data.

## Three audiences

**Support engineers.** "Ask a model about the log bundle without pasting your
customer into it." What they care about: the answer still works. Proof
point: same value, same pseudonym on every line; one model's answer accuracy
did not drop on redacted text (15 questions, one 40-line excerpt).

**Platform and security teams.** "A fail-closed redaction gateway in the
request path, not a policy people route around." What they care about:
nothing leaks when something breaks. Proof points: OpenAI-compatible proxy,
a tier that errors refuses the request with 503 and never forwards it,
credentials destroyed rather than vaulted, decision logs that carry the
substitute and never the original.

**Privacy and compliance leads.** "Redaction numbers you can re-run, not a
vendor claim." What they care about: evidence. Proof points: 99.76% recall
on shaped identifiers against 17.32% for stock Presidio patterns on the same
corpus, 0.0% false redactions on 1,000 clean lines, every declared miss
listed, all on a synthetic corpus (no real data has been in the repository).

## Claims we can make (and their caveats)

| Claim | Caveat that travels with it |
|---|---|
| 99.76% recall on shaped identifier types | synthetic corpus; an upper bound for real bundles |
| 17.32% for stock Presidio patterns, same corpus | same corpus, patterns only |
| 99.65% recall on free-text names and orgs (tier 2) | the two misses are a declared gap (dotted organisation names) |
| 0.0% false redactions on 1,000 known-clean lines | synthetic clean lines |
| 0 adversarial surprises across 89 hostile placements | cases written by the same author |
| 0.0% injection bypass, tier 3 alone | one model (gpt-4o-mini), five payloads, one run |
| No accuracy lost to redaction (−6.7 points) | one model (Claude Haiku 4.5), one excerpt, 15 questions |

## Claims we must not make

- "Catches all PII" or any 100% claim.
- "Production-proven" or customer counts: there is no published deployment.
- Comparisons to named commercial products beyond the stock-Presidio baseline the README measures.
- "Safe for any LLM": the injection number is one model.

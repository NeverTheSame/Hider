# Measured

Moved verbatim from the README, which keeps the headline table and links
here. Every figure in this file is reproduced by `python -m hider eval`,
`python -m hider utility` or a committed cassette; a number that cannot be
reproduced is a claim, not a figure. The caveats travel with the numbers:
do not quote one without the paragraph beside it.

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
([limitations](limitations.md)): between separators, structural path segments are never part of a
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
organisation gap described under [Limitations](limitations.md), and they are deliberately left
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


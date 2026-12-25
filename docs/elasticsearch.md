# Live Elasticsearch research: Claude Code through the bridge's MCP tools

Moved verbatim from the README. The full design, with every risk and
measurement, is [`es-bridge-design.md`](es-bridge-design.md); the per-area
documents are in [`es/`](es/).

## Live Elasticsearch research: Claude Code through the bridge's MCP tools

The same idea pointed at live logs instead of an export: Claude Code
investigates a case in Elasticsearch, searching, counting and aggregating
as it goes, and every customer value it sees is a label. It can still
narrow a search to the customer it only knows as `<Org-01>`. The design,
with every risk and measurement, is
[`es-bridge-design.md`](es-bridge-design.md).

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
readability is stated in [Limitations](limitations.md).


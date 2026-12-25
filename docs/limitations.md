# Limitations

Moved verbatim from the README, which keeps a short digest and links here.
A declared miss in this file is a decision, not a bug: do not "fix" one
without reading the section that declares it and the doc it names.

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


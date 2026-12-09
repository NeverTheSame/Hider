# Show HN (draft)

**Title:** Show HN: Hider – redact support logs before they reach an LLM, keep the answers useful

**URL:** https://github.com/NeverTheSame/Hider

**Text:**

Support engineers paste log excerpts into chat models whether or not they
are allowed to. Those excerpts carry session ids, tenant names, internal
hostnames and, often enough, live bearer tokens. Blocking it does not work,
and replacing everything with *** makes the answer useless: you can no longer
tell that line 4,000 and line 91,000 are about the same session.

Hider is a redaction layer and an OpenAI-compatible gateway for that case.
Identifiers become stable pseudonyms that keep their shape (an address still
looks like an address, the same value gets the same label everywhere),
credentials are destroyed outright, and the gateway puts the real values
back into the model's answer for the caller.

Detection runs in tiers, cheapest first: regex for shaped identifiers and
every credential, a small classifier trained locally for free-text names
and organisations, and an optional LLM pass. A later tier can only add
redactions, so a prompt injection against the LLM tier can waste money but
cannot unmask anything. A tier that errors refuses the request instead of
passing it through.

On a synthetic 5,121-line bundle with 6,790 planted values: 99.76% recall on
shaped identifiers (stock Presidio patterns: 17.32% on the same corpus),
0.0% false redactions on 1,000 clean lines. The corpus is synthetic, so read
that as an upper bound; the README lists every declared miss and how each
number is reproduced (`python -m hider eval`, cassettes for the LLM parts,
no key needed).

Standard library HTTP, Presidio and scikit-learn, MIT. I would most like to
hear about identifier shapes in your own logs that it should catch and
does not.

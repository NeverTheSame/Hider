# Reddit drafts

Check each subreddit's self-promotion rules before posting; both prefer a
post that is useful on its own over a link drop. Post from an account with
history, reply to comments, do not cross-post the same text the same day.

## r/devops

**Title:** Open-sourced a redaction gateway for sending logs to LLMs: pseudonyms that keep their shape, credentials destroyed, fails closed

People on my team kept pasting log excerpts into chat models, with tenant
names, hostnames and the occasional bearer token included. Blocking it just
moved it to personal accounts, so I built a gateway instead.

Hider sits in front of any OpenAI-compatible API. It redacts each request,
forwards only the redacted text, and puts the real values back into the
answer. What makes it usable rather than just safe:

- the same value gets the same pseudonym on every line, and it keeps its
  shape (`user-01@tenant-01.example`, `203.0.113.2`), so the model can still
  correlate across a log;
- credentials are destroyed, never stored in the mapping vault;
- if any detection tier errors, the request gets a 503 and is never forwarded;
- one structured decision log row per request, with the substitute, never the original.

Numbers, from a synthetic bundle (so an upper bound): 99.76% recall on shaped
identifiers vs 17.32% for stock Presidio patterns on the same corpus, 0.0%
false redactions on 1,000 clean lines. Every figure is reproducible with one
command, no API key.

Repo: https://github.com/NeverTheSame/Hider (MIT). Feedback on log formats it
mangles is the most useful thing you could give me.

## r/sysadmin

**Title:** Tool for scrubbing support bundles before you paste them into ChatGPT/Claude (open source, runs locally)

If you have ever sent a vendor log to an AI chat to make sense of it, you
probably sent your internal hostnames, user addresses and tenant names with
it. Hider is a local tool that redacts that first:

    hider redact service.log > service.redacted.log

Addresses, IPs, hosts, GUIDs, tenant URLs, paths and names become consistent
placeholders (the same user is `user-01` everywhere, so the model can still
follow them), and passwords, tokens and keys are removed entirely. It runs
on your machine with no model download and no account; the optional LLM pass
is off by default.

There is also a proxy mode if you want it in the request path for a team.

It is measured on synthetic data, not on real customer logs, and the README
says where it misses. Repo: https://github.com/NeverTheSame/Hider (MIT).

# Hider in five minutes

Hider redacts log text before it reaches an LLM provider. Identifiers become
stable, shape-preserving pseudonyms, credentials are destroyed, and the
OpenAI-compatible gateway puts real values back into the answer for you.
Nothing in this guide needs an API key or a network connection, except
step 4 when it talks to a real provider.

## 1. Install (1 minute)

From a checkout, which is what the rest of this guide assumes:

```sh
git clone https://github.com/NeverTheSame/Hider && cd Hider
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

Python 3.11 or newer. Tier 1 (regex) and tier 2 (a classifier trained
locally at start-up) need nothing else: no model download, no key.

Once a release is published, `pip install hider-gateway` installs the same
`hider` command (see the packaging PR; the PyPI name `hider` belongs to an
unrelated project).

## 2. Redact a line (1 minute)

```sh
printf '2026-08-20 09:14:02 WARN sync failed for anna.novak@contoso.com from 10.20.30.40, tenant contoso.sharepoint.com, ticket opened by Maria Lopez\n' > one.log
.venv/bin/python -m hider redact one.log
```

```
2026-08-20 09:14:02 WARN sync failed for user-01@tenant-01.example from 203.0.113.2, tenant https://tenant-01.sharepoint.example/spaces/Space-01, ticket opened by <Person-01>
```

The address is still an address, the IP is still an IP, the tenant URL still
has a tenant in it, and the same value gets the same pseudonym on every line,
so "line 4,000 and line 91,000 are the same session" survives. A credential
would have become `<REDACTED:...>` and is never stored anywhere.

## 3. Redact a whole bundle (1 minute)

```sh
.venv/bin/python -m hider generate --lines 200 --out out/bundle     # a synthetic bundle, no real data
.venv/bin/python -m hider redact out/bundle/logs/backup-service/service.log \
    --log out/decisions.jsonl --vault out/vault.json
```

`--log` writes one decision row per redaction (type, tier, substitute, never
the original). `--vault` keeps the pseudonym mapping so `hider unmask` can
turn a model's answer back into real values. Both live under `out/`, which is
gitignored because a vault holds real values.

## 4. Put the gateway in the request path (1 minute)

```sh
.venv/bin/python -m hider proxy --upstream https://api.openai.com --listen 127.0.0.1:8787
```

Point any OpenAI-compatible client at `http://127.0.0.1:8787` instead of the
provider. The gateway redacts every caller-authored text field, forwards only
the redacted request, and de-tokenises the reply (streamed or not). Your
`Authorization` header is passed through untouched; the gateway holds no key.
A request whose redaction failed is refused with 503 and never forwarded.

```sh
curl -s http://127.0.0.1:8787/healthz       # configuration and counters
```

## 5. Check the numbers yourself (1 minute)

```sh
.venv/bin/python -m hider eval      # recall, precision, adversarial cases; report in out/hider-report.html
.venv/bin/python -m pytest          # the whole suite, no network, no keys
```

`eval` exits non-zero if a seeded value survives unexplained, so it works as
a CI gate. The README's figures come from this command and from replaying the
committed cassettes.

## Where next

- [README](../README.md): what Hider is, the headline numbers, where everything lives.
- [docs/design.md](design.md): the tiers, the gateway and the invariants, in full.
- [docs/measured.md](measured.md): every figure with its caveat.
- [docs/limitations.md](limitations.md): every declared miss and what it costs.
- Tier 3 (an optional LLM pass) and the spaCy backend: [docs/reference.md](reference.md).
- JSON exports and the local web UI: `python -m hider serve`.
- Live Elasticsearch research: [docs/elasticsearch.md](elasticsearch.md).
- Site-specific patterns: `templates/profile.example.json` and `HIDER_PROFILE`; never in the repository.

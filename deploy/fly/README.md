# Public demo gateway on Fly.io

A public, keyless demo of the Hider gateway. It runs the offline tiers only
(tier 1 regex, tier 2 the locally trained classifier) in front of a stand-in
provider (`demo_upstream.py`) that lives in the same machine and never calls a
model. A visitor POSTs an OpenAI-style chat completion and gets back, under
`hider_demo.upstream_received`, the request exactly as a provider would have
received it: labels where the values were.

What it does not have, on purpose: no provider key, no tier 3, no `--vault`
file, no decision log, no volume. The vault is in memory and is emptied when
the idle machine stops.

## Deploy (owner, once)

```sh
fly auth login                       # once per workstation
fly apps create hider-demo           # once; pick another name if it is taken, and set it in fly.toml
fly deploy                           # from the repository root; builds deploy/fly/Dockerfile remotely
```

Every later release is `fly deploy` alone. To take it down: `fly apps destroy hider-demo`.

## Try it

```sh
curl -s https://hider-demo.fly.dev/healthz
curl -s https://hider-demo.fly.dev/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"demo","messages":[{"role":"user","content":"Ticket from anna.novak@contoso.com, host 10.20.30.40: why did the backup fail?"}]}'
```

`upstream_received` then reads `user-01@tenant-01.example` and `203.0.113.2`
where the address and the host were.

## Run the same image locally

```sh
docker build -f deploy/fly/Dockerfile -t hider-demo .
docker run --rm -p 8080:8080 hider-demo
```

## Before sharing the URL

- Anyone can send it text. Say on the landing page that it is a demo and that
  real data does not belong in it; it keeps nothing, but the visitor cannot
  verify that.
- `soft_limit`/`hard_limit` in `fly.toml` cap concurrent requests per machine;
  the gateway serialises redaction under one lock ([docs/limitations.md](../../docs/limitations.md)), so a
  burst queues rather than fans out.
- Cost: `shared-cpu-1x` with 1 GB, stopped when idle (`min_machines_running = 0`);
  the first request after idle waits for a cold start of roughly 10-20 seconds
  while presidio loads and the classifier trains.

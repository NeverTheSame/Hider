# Hider privacy verification plan

**Decision as of 2026-12-26 — start with a local pilot.** Keep customer bundles
away from external providers while the gateway can forward uninspected fields
and retain some credentials. Start with one text-only chat client, one gateway
and a local HTTP receiver. Expand one workflow at a time.

## What we want to demonstrate

For a named release, client and policy, show what reached the receiver, what
Hider refused, what the vault retained and whether an engineer could still
resolve the incident. A zero count applies only to the values and routes tested.
A detector can miss sensitive text without raising an error.

If the requirement is that no personal data may leave the environment, keep
the investigation local. For a narrower external task, consider sending only
reviewed aggregate results built from an allowlist. Exclude free text, rare
groups and combinations that could identify someone.

## Starting point

At gateway commit `447333c`, two runs of the [egress audit](egress-audit.md)
agreed on the original counters. Each of the 3,000 lines from the
[Project Bastion v0.2 synthetic test split](https://huggingface.co/datasets/Project-Bastion/log-pii-synthetic/tree/3817ebe4e42fef9e2ecaa2b2d99b7af982813335/v0.2)
went through the gateway as a separate chat request with a fresh vault.

- **2,144 of 2,984 forwarded requests** contained at least one complete labeled value.
- **16 requests were refused** because a known identifier remained after the sweep.
- **75 labeled secrets** appeared in local vault entries classified as GUIDs.
- **0 of 164** forwarded lines without labels changed.

| Dataset label | Forwarded spans | Original still visible |
|---|---:|---:|
| Email | 624 | 0 |
| Secret | 607 | 0 |
| IP address | 1,081 | 1 |
| Hostname | 1,725 | 595 |
| Phone | 602 | 300 |
| Payment card | 468 | 440 |
| MAC address | 509 | 497 |
| SSN | 609 | 602 |
| Username | 735 | 735 |

The audit searches for each complete, case-sensitive value in the received
message. It can miss partial disclosures and count coincidental matches.
The [internal evaluation](measured.md) uses different labels and examples.
Report the two benchmarks separately.

The same synthetic email disappeared from chat text, text parts and completion
prompts. It reached the receiver in **metadata, tool arguments, Responses API
input and a custom header**. Treat those paths as unsupported until tested.

## Progress

- Priority 1 done: the outbound allowlist. Metadata, tool arguments and
  Responses input are refused; an unlisted header is dropped. Tools, images and
  other structured fields are unsupported until they can be inspected.
- Priority 2 done for strong cues: vaulted labeled secrets fell from 75 to 17.
  The 17 follow weak cues and stay a declared miss.
- Priority 3 partly done, same split: readable SSNs 602 to 0, MAC 497 to 0,
  phones 300 to 66, cards 440 to 112, hosts 595 to 472, usernames 735 to 403.
- Priority 4 done: `hider/verify.py` blocks on e-mail, SSN, card, MAC, JWT,
  private key or AWS key id in the serialized request. It does not check IP
  addresses, phones, hosts, users or names.
- **Phase 2 has not passed**: 940 forwarded requests still hold a labeled value
  and 17 labeled secrets are vaulted. The new rules were written while reading
  this split, so its figures are not evidence about unseen logs; the reserved
  examples in Phase 1 are still needed.
- Phase 3 waits for operator authorization and an isolated machine.

## Phase 1 — Establish an independent benchmark

- [x] Pin the dataset revision and verify its digest before each run.
- [x] Inspect HTTP requests at a loopback receiver and check vault contents.
- [x] Repeat the run and compare aggregate results.
- [ ] Add a second set of log layouts. Review [LogHub](https://github.com/logpai/loghub)
  usage terms first. Keep source logs outside the repository. Plant synthetic
  values with known offsets and score only those additions as ground truth.
- [ ] Reserve unseen examples for release checks. Include multiline traces,
  nested JSON, multilingual text and repeated values across a shared vault.

**Exit criterion.** A second operator can reproduce the baseline from the
[run instructions](egress-audit.md#repeat-the-independent-check). Every request
has a recorded outcome. Report incomplete runs separately from failed checks.

## Phase 2 — Close the highest-risk gaps

| Priority | Work | Acceptance test |
|---|---|---|
| 1 | Restrict the outbound request | Only approved endpoints, fields, roles and headers pass. Unsupported inputs are refused before any upstream call. |
| 2 | Keep secrets out of the vault | Synthetic credential cases disappear from the request, vault and decision log. Ordinary GUIDs still correlate across lines. |
| 3 | Improve identifier coverage | Add cases for usernames, hosts, phones, cards, MAC addresses, SSNs and the remaining IP match. Block unsupported input classes in the pilot. |
| 4 | Verify the final payload independently | Check the serialized request with a separate policy or detector. A finding or verifier failure prevents transmission. |

Start with the four exposed request locations. For each fix, add a synthetic
regression case first, run the [gateway tests](../tests/test_proxy.py), and
compare the audit before and after. For detection changes, also run
`python -m hider eval` before and after and record any loss in recall or utility.

**Exit criterion.** No prohibited test value reaches the receiver or enters
the vault as a secret. Every refusal produces zero receiver calls. Approved
benign requests must still succeed. Report refusals, changed clean lines and
answer accuracy so that blanket blocking cannot count as success.

## Phase 3 — Pilot one real workflow locally

1. Use an isolated test machine with outbound access denied by default.
   Keep external Tier 3, raw request logging and provider fallback disabled.
2. Point the actual client at Hider and Hider at the local receiver. Exercise
   ordinary calls, retries, streaming, errors and attempts to connect directly.
   Reconcile client requests, gateway decisions, receiver calls and network logs.
3. Once the synthetic checks pass, use an approved local model. With permission,
   review representative bundles in restricted storage outside the repository.
   Have a second reviewer label sensitive values before comparing outputs.
4. Ask the same incident questions on original and redacted logs. Check that
   the engineer can identify repeated failures, correlate events and explain
   the cause. Record wrong answers and blocked questions separately.

**Exit criterion.** No unexplained outbound connection, prohibited disclosure
or secret retention. A reviewer signs off on the supported input types and
utility results. On any failure, stop forwarding, preserve aggregate evidence
and reproduce the issue with invented data.

## Phase 4 — Publish evidence for each release

- [ ] Record the commit, configuration, dataset digest, client and approved routes.
- [ ] Publish request totals, refusals, exact matches by type, vault findings,
  network checks, false redactions, utility results and untested cases.
- [ ] Keep raw logs, vaults, private profiles and customer examples out of Git.
- [ ] Follow the [operational pilot plan](pilot-plan.md) before expanding.
  Require explicit approval for any external provider or new client path.

**Release decision.** Mark each check passed, failed or untested. Keep the
workflow local if a required check fails or lacks evidence. Report a bounded
finding such as “No labeled email address appeared verbatim in 624 forwarded
email spans on this test split.” Never extrapolate that result to all PII.

## First working session

Run the [audit script](../tools/audit_egress.py) from the repository root
after [downloading the pinned split](egress-audit.md#repeat-the-independent-check).

```sh
.venv/bin/python -m tools.audit_egress out/audit/test.jsonl > out/audit/report.json
```

The current baseline returns exit code 1 with a complete report. Start by
turning the four exposed request locations into refusal tests. Keep the
existing report for comparison.

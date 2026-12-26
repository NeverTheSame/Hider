# What actually reaches the model?

Start with a local receiver. Do not send customer logs to an external model
on the strength of a benchmark. A recognizer can miss a value without raising
an exception. Refusing degraded requests does not cover that case.

## Repeat the independent check

From the repository root with the core dependencies installed, download the
[Project Bastion synthetic log test split](https://huggingface.co/datasets/Project-Bastion/log-pii-synthetic/tree/3817ebe4e42fef9e2ecaa2b2d99b7af982813335/v0.2)
(Apache-2.0). Only the download needs internet access.

```sh
mkdir -p out/audit
curl -fLsS https://huggingface.co/datasets/Project-Bastion/log-pii-synthetic/resolve/3817ebe4e42fef9e2ecaa2b2d99b7af982813335/v0.2/test.jsonl -o out/audit/test.jsonl
.venv/bin/python -m tools.audit_egress out/audit/test.jsonl > out/audit/report.json
```

The audit checks the dataset hash and uses the gateway's regex and classifier
tiers without a site profile or LLM. Each line is a separate chat request with
a fresh in-memory vault. The gateway handles the request in process and sends
HTTP to a loopback stub. The stub returns no model text. Reports contain only
counts and probe outcomes. Exit 1 with a complete report means the strict
check failed. An exception or missing report is an incomplete run.

The test counts a labeled span as visible if its full original string occurs
anywhere in the decoded forwarded message, case sensitive. Repeated values
can count more than once. Common words can match by coincidence. Partial
exposure, re-identification, unlabeled data, attachments, other processes
and direct client traffic are outside this measure. An absent string does
not prove destruction. The vault check separately looks for whole labeled
secrets inside stored originals on forwarded requests.

## Baseline at gateway commit 447333c

Two runs agreed on the original counters. Of 3,000 requests, 16 were refused
because a known identifier remained after redaction. Of 2,984 forwarded
requests, 2,144 retained at least one exact labeled value. None of the 164
forwarded lines without labels changed.

| Dataset label | Forwarded spans | Exact matches |
|---|---:|---:|
| CARD | 468 | 440 |
| EMAIL | 624 | 0 |
| HOST | 1725 | 595 |
| IP | 1081 | 1 |
| MAC | 509 | 497 |
| PHONE | 602 | 300 |
| SECRET | 607 | 0 |
| SSN | 609 | 602 |
| USER | 735 | 735 |

The local vault held 75 dataset-labeled secrets as GUIDs. A GUID shape alone
cannot tell a credential from an identifier. The email probe was absent from
chat text, text parts and completion prompts. It reached the receiver in
metadata, tool arguments, Responses input and a custom header. These probes
test forwarding to a stub, not whether a provider accepts a particular body.

## After the allowlist and the GUID cue rule

Same split, same settings: 2,144 of 2,984 forwarded requests still hold a
labeled value and 16 are refused, as before. Labeled secrets in the vault: 17,
was 75. Metadata, tool-argument and Responses-input probes are refused and the
custom header is dropped.

With the SSN, card, MAC and phone rules: 1,269 requests hold a labeled value;
SSN 0, MAC 0, phone 66, card 112, host 595, username 735.

With the username and host field rules and the outbound verifier: 2,982
forwarded, 18 refused (15 known value, 3 verifier); 940 hold a labeled value;
host 472, username 403, card 112, phone 66. These rules were written against
this split: measure on unseen data before quoting them.

## Pilot gates

1. **Choose one workflow.** Start with a dedicated text-only chat client and
   synthetic requests. Allow only a fixed endpoint, model, message roles and
   plain text content. Reject unknown fields and query parameters. Construct
   outbound headers from an allowlist. Keep credentials for provider access
   separate from customer content. Keep external Tier 3 and raw logging off.
   These are requirements for a restricted pilot, not current gateway defaults.
2. **Close the known gaps.** For each miss, write a minimal invented regression
   case before changing detection. Prioritize secrets entering the vault and
   fields forwarded without inspection. Treat unsupported sensitive categories
   as blockers for that input. Track refusals and over-redaction separately.
   Keep a new unseen evaluation set for the next release.
3. **Check the actual client.** Use an isolated test machine with a default-deny
   outbound policy. Permit only the gateway to contact the designated receiver.
   Test direct connections, retries, streaming, failure and fallback. Compare
   sent requests with receiver counts and network-denial records. A refused
   request must produce zero receiver calls. No external model is needed.
4. **Review representative bundles locally.** With permission, keep originals
   and vaults outside the repository in restricted storage. Have a second
   reviewer label sensitive values independently, including site-specific
   names and indirect identifiers. Test full conversations with shared vaults,
   nested JSON, multilingual text and multiline traces. Review residual text
   and check that incident questions can still be answered. Keep only aggregate
   findings and synthetic regressions in source control.
5. **Decide what may leave.** If no personal data may leave, keep investigation
   local. For narrowly defined external tasks, build new messages from approved
   coarse categories and aggregated counts, suppress rare groups, and reject
   free text. Review the output policy and obtain authorization before use.

Record the commit, dataset digest, configuration, client, allowed fields,
refusals, readable spans by type, vault findings and residual limitations.
Report zero observed matches only for the specific tested scope. Follow the
[operational pilot plan](pilot-plan.md) once the relevant gates pass.

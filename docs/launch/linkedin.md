# LinkedIn post (draft)

Your support team is already pasting customer logs into AI chat tools.
Blocking it doesn't stop it. It just moves it somewhere you can't see.

I've open-sourced Hider, a redaction layer for exactly that path.

→ Identifiers become stable pseudonyms that keep their shape. The model can
still tell that two lines are about the same user, without knowing who the
user is.
→ Credentials are destroyed, not stored.
→ It runs as an OpenAI-compatible gateway: redact on the way out, put real
values back in the answer on the way in.
→ If any detection step fails, the request is refused, not passed through.

The part I care most about: every number is reproducible. On a synthetic
bundle with 6,790 planted values, 99.76% recall on shaped identifiers,
against 17.32% for stock Presidio patterns on the same data, and 0.0% false
redactions on 1,000 clean lines. Synthetic data means that is an upper
bound, and the README lists every known miss.

MIT licensed: https://github.com/NeverTheSame/Hider

If you run support, platform or privacy for a team that uses LLMs on
operational data, I'd value your view on what it still misses.

#LLM #Privacy #DevOps #Security #OpenSource

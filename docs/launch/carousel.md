# Six-slide carousel outline (draft)

Format: 1080×1350, one idea per slide, at most 25 words of body text.

**1. Hook.** "Your logs are already in someone's chat window." Visual: a log
line with an address, an IP and a tenant URL highlighted.

**2. The problem with ***.** "Masking everything is safe and useless: the
model can't tell two lines are the same session." Visual: the same line
fully starred out.

**3. What Hider does.** "Same value, same pseudonym, same shape. Credentials
destroyed." Visual: the before/after line from the README
(`anna.novak@contoso.com` → `user-01@tenant-01.example`, `10.20.30.40` → `203.0.113.2`).

**4. How.** "Regex first, a local classifier second, an optional LLM last. A
later tier can only add redactions." Visual: three stacked tiers, each
seeing less text.

**5. The numbers.** "99.76% recall on shaped identifiers. Stock Presidio
patterns: 17.32%. 0.0% false redactions." Footnote on the slide: "Synthetic
corpus, 5,121 lines; reproducible with `python -m hider eval`."

**6. Call to action.** "Open source, MIT, runs locally. github.com/NeverTheSame/Hider"
Visual: the gateway command and the quickstart link.

# Pre-registration v2: second held-out set (t11–t20)

I wrote this after test run 1 (`results/test-20261227-015229/`, NO-GO on cafe 7/10 and a 16.6 s worst-case first result), before any t11–t20 audio existed. Run 1 stays in the repo and gets reported as run 1.

**What changed since run 1.** All of it was validated on calib only:

1. **Comparator.** A repeated extracted concept with the same polarity as one already matched no longer counts as an insertion. A repeat with the opposite polarity still counts as a negation flip. Order-closing phrases ("nothing else", "that's all", "that's everything", …) are ignored. "buttered" normalizes to "butter". Calib re-score from logs, no new calls: run `014238` went 67 → 69 of 132 exact, codecheck went 13 → 18 of 26. Every change was false → true and caused by exactly these repeats. Nothing went true → false. Instrument check on ground-truth text: 16/16.
2. **Latency.** Try 1 drafts 2 rewrite candidates in parallel (temperature 0.3 and 0.7) and sends the first one that passes the text guard. Retry cap is still 3 tries.

**Frozen.** Code and prompts at commit `affc48e`. That covers the extractor prompt and calib few-shots, the rewrite prompt, the models (`deepseek/deepseek-v4.1-flash-1214`, `google/gemini-4-hydrogen`, `elevenlabs/eleven-multilingual-v2`, Deepgram `nova-3` + `smart_format`), the comparator, 2 probe seeds per condition, and 2 first-try candidates.

**New held-out set.** `fixtures/orders_test2.json` was committed together with this file, before TTS. It has 10 orders with the same tricky categories as t01–t10 (teen/-ty numbers, two/to, four/for, no/not/without/don't/can't/un-, decaf vs not decaf, 2–3 item orders, a split quantity, one control with no negation) but new wording and items, and the same voice rotation. Labels follow the calib conventions. They won't be edited after this commit, even if the instrument check flags one; any such order gets reported as-is.

**Audio.** Same TTS model and voices through the Sprites OpenRouter connector, same decode and normalize step (−20 dBFS active), same noise chain and seed rule (`sha256("<id>|<cond>")`). Levels: cafe 1 dB and bad_line 8 dB (as in PREREG.md), plus the v1 levels cafe 5 dB and bad_line 0 dB as a stress row.

**Gate.** One run: `scripts/gate.py --split test2`. GO needs, at 8/1 dB: ≥80% of rewrites all-fields exact in each condition, zero negation flips, ≥3 baseline failures recovered, regressions reported, and first result ≤15 s on every order. Nothing gets tuned after the numbers are in.

**Hash note (added 27 Dec 2026, after a path-scrubbing history rewrite).** `affc48e` is now `4edf717`. The full map is in `results/HASHMAP.md`.

# Pre-registration: held-out noise levels for the test gate

Written before any test-split audio was rebuilt or scored.

**Rule.** The held-out levels were chosen on the calib split only, by original failure rate: the target was 50–75% of original (un-rewritten) orders failing all-fields-exact. The results come from `results/calib-20261227-014238/severity_sweep.txt`, 6 calib orders × 2 sweep seeds, never the held-out seeds.

| condition | old level | calib original exact at new level | new level |
|---|---|---|---|
| bad_line (babble, 300–3400 Hz, AMR-NB 4.75k, dropouts) | 0 dB | 3/12 (75% fail) | **8 dB** |
| cafe (babble + clatter + pink) | 5 dB | 5/12 (58% fail) | **1 dB** |

Everything else in both chains stays the same: same beds, seeds (`sha256("<id>|<cond>")`), band-pass, codec, dropout procedure.

**Frozen.** Extraction prompt + few-shots, rewrite prompt, models (`deepseek/deepseek-v4.1-flash-1214` extractor, `google/gemini-4-hydrogen` rewriter, `elevenlabs/eleven-multilingual-v2` TTS, Deepgram `nova-3` + `smart_format`), comparator and normalizer, retry cap 3, 2 probe seeds per condition: all frozen at commit `ac84768`. The only code change after this file is the level constants (the agent's own probes use the same new levels, on probe seeds), the v2 fixture builder, and a stress row in `gate.py`.

**Disclosure.** The 8 dB level was proposed after the calib sweep's rewrite numbers had been seen, so the choice isn't fully blind to the method. The test split has not been seen at any level.

**Plan.** Rebuild the noisy test files at 8 dB / 1 dB into `fixtures/v2/`, run `scripts/gate.py --split test` exactly once, and in the same run score the original 0 dB / 5 dB fixtures as a stress row. GO needs, on the 8/1 dB rows: ≥80% rewrites all-fields exact in each condition, zero negation flips, ≥3 baseline failures recovered, regressions reported, first result ≤15 s. Nothing gets tuned after the test numbers are seen.

**Hash note (added 27 Dec 2026, after a path-scrubbing history rewrite).** `ac84768` is now `5689866`. The full map is in `results/HASHMAP.md`.

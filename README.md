# Bad Line

You type a coffee order. An agent running on a [Fly Sprite](https://sprites.dev) speaks it over a simulated bad connection, checks what a speech recognizer actually heard, and rewrites the message, up to three tries, until every locked field of the order (quantity, item, size, milk, extras, and above all the "no"s and "not"s) comes through. If none of the tries gets everything through, it keeps the best one and tells you. It only keeps a rewrite if it recovers what failed without changing anything you locked.

All of this is about **machine transcription**. Nothing here says a human barista would hear the rewrite better. We never tested that.

- Live app: https://badline-b6vmo.sprites.app
- Demo post (video): https://x.com/olaph_lol/status/2138105150887936403

## What happens when you hit Run

1. **Lock the order.** The order text goes through an LLM parser (strict JSON schema, temperature 0) and you get the fields back. Edit anything it got wrong. These locked fields are the ground truth from here on.
2. **Speak it.** The original wording is synthesized with an ElevenLabs voice.
3. **Probe.** The agent runs the audio through two noise chains (below) with its own *probe* seeds, sends it to Deepgram, parses the transcript with the same parser, and diffs it against the locked fields. Negation flips ("not decaf" heard as "decaf") are counted separately from things that just went missing.
4. **Rewrite.** An LLM writes a line-friendly version: short sentences, numbers confirmed a second way ("fifteen, that is one five"), every negation in its own sentence said twice, no contractions, and a "to confirm" read-back at the end. On the first try it drafts two candidates in parallel.
5. **Guard.** Each draft gets parsed *as text* before any audio is made. If the script itself doesn't say exactly the locked order (something added, dropped or changed), it's thrown away and that goes into the feedback.
6. **Re-test.** The surviving draft is synthesized in the same voice and pushed through the same noise chains, then transcribed, parsed and diffed. If every probe comes back exact it's accepted. If not, the failures (what the line actually heard) go back to the rewriter, up to three tries in total.
7. **Final check.** The original and the chosen rewrite both go through both noise chains again on fresh seeds the agent never tuned against, and you see them side by side, with audio.

Every step is logged as it happens. The page shows the transcripts, per-field diffs and audio players for each attempt.

## The noise

Both chains are fixed and seeded, so a given order and seed always gives the same audio.

- **Busy cafe, 1 dB SNR.** A babble bed of six overlapping talkers (chit-chat with no orders, numbers or negations in it), synthetic cup clatter, and pink noise.
- **Bad phone line, 8 dB SNR.** Babble, then a 300–3400 Hz band-pass, an AMR-NB 4.75 kbps codec round trip, and short hard dropouts. The dropout density stays fixed, so a longer rewrite gets proportionally more dropouts and doesn't get an easier ride.

The original fixtures used 5 dB and 0 dB. At 0 dB on the phone line the recognizer gets back fragments ("Hi. Can I extra help? So") no matter how the order is worded. That's the wall, and we report it below.

## Architecture

```
browser ──► Sprite URL ──► app/server.py (stdlib HTTP, port 8080, runs as a Sprite service)
                               │
                               ├── agent/badline.py
                               │     noise chain (ffmpeg + libopencore-amrnb)
                               │     comparator / normalizer (deterministic, no LLM)
                               │
                               ├──► Sprites connector: Deepgram   /v1/listen (nova-3), no keyword hints
                               └──► Sprites connector: OpenRouter /v1/chat/completions (parser + rewriter)
                                                                  /v1/audio/speech     (ElevenLabs TTS)
```

- **No API keys in the agent or the web app.** On the Sprite, everything talks to Deepgram and OpenRouter through Sprites connectors, and Fly holds the keys. The only config is `connectors.json` with the two connector base URLs (see `connectors.example.json`), and it's git-ignored. The one exception is the original fixture builder (`scripts/build_fixtures.py`): it ran off-Sprite and called OpenRouter directly with a key from an environment variable.
- **Persistence.** The Sprite's disk is the memory. `data/history.jsonl` keeps every order you've run, and the page builds per-voice stats from it: how often each voice's original survived, how often the rewrite did, and which fields it loses most. TTS output is cached by text and voice, and the attempt log is append-only JSONL. Those files survive the Sprite going to sleep. An order that's still running when the Sprite stops is lost.
- **Idle cost.** The web process is a Sprite service with an HTTP port, so it starts on the first request and the Sprite sleeps when nobody's using it.

## How we measured it

The gate is our own bar, not a contest rule. On held-out orders, under both noise conditions, we wanted:
- at least 80% of rewrites all-fields exact
- zero negation flips
- at least 3 baseline failures recovered
- regressions reported
- first verified result within 15 s

The rules we kept:
- Prompts, few-shots and noise levels were tuned only on 6 calibration orders.
- Each held-out run happened exactly once, with the rules committed beforehand (`results/PREREG.md`, `results/PREREG_v2.md`).
- The agent picks its rewrite using probe seeds. The held-out score uses the fixture seeds, which it never sees.
- The original and the rewrite get the same voice, TTS model, noise chain, seed, recognizer settings, parser and comparator.

**Run 1** (`results/test-20261227-015229`, orders t01–t10)

| condition | original exact | rewrite exact | negation flips (orig → rewrite) | recovered | regressions |
|---|---|---|---|---|---|
| busy cafe, 1 dB | 2/10 | 7/10 | 0 → 0 | 5 | 0 |
| bad line, 8 dB | 4/10 | 8/10 | 1 → 0 | 6 | 2 |
| stress: cafe, 5 dB | 9/10 | 9/10 | 0 → 0 | 1 | 1 |
| stress: bad line, 0 dB | 0/10 | 0/10 | 0 → 0 | 0 | 0 |

- First verified result: median 10.5 s, worst 16.65 s.
- The two bad-line regressions came from scoring, not from the line. The parser listed the same negation twice ("no sugar" for t10, "not sweet" for t03), and the comparator counted the second copy as an extra item.
- After run 1 we fixed that on calibration data only. A repeated mention with the same polarity no longer counts as an addition, and closing phrases like "that's everything" are ignored. We also made the first try draft two candidates so that one rejected draft doesn't blow the time budget.

**Run 2** (`results/test2-20261227-020552`, ten new orders t11–t20, written and committed before any audio existed)

| condition | original exact | rewrite exact | negation flips (orig → rewrite) | recovered | regressions |
|---|---|---|---|---|---|
| busy cafe, 1 dB | 3/10 | 8/10 | 1 → 0 | 6 | 1 |
| bad line, 8 dB | 3/10 | 7/10 | 1 → 0 | 4 | 0 |
| stress: cafe, 5 dB | 8/10 | 10/10 | 0 → 0 | 2 | 0 |
| stress: bad line, 0 dB | 0/10 | 0/10 | 0 → 0 | 0 | 0 |

- First verified result: median 12.5 s, worst 15.25 s.

**Overall.**
- Neither run cleared every bar. Run 1 missed on the cafe rate and the time limit. Run 2 missed on the phone-line rate (7/10) and, by a quarter second, on the time limit.
- Across all 20 held-out orders, the rewrite took all-fields-exact from 5 to 15 under the cafe noise and from 7 to 15 on the phone line.
- It never introduced a negation flip. The original wording flipped three: "unsliced" heard as "one slice", and "untoasted" heard as "hand toasted" and as "toasted".

**Later scoring change (post-hoc).** After both runs we noticed the parser sometimes read "oatmeal latte" as oat milk and sometimes didn't. Now a named milk only counts if that word is actually in the transcript, so "oatmeal" never passes for oat milk, and this applies the same way to the original and the rewrite. We checked it on calibration data only and didn't re-run anything. Rescoring the logged test runs with the current scorer gives:
- run 1: cafe 2 → 7, bad line 3 → 10
- run 2: cafe 2 → 7, bad line 3 → 6

These are a note, not gate results; the tables above are what the runs logged.

**What it still loses.**
- "Decaf" gets misheard as "deep fry" or "detailed" even when it's said twice.
- A read-back can pick up a wrong number ("fourteen" said and confirmed, then heard as "eighteen" in the read-back).
- "Splash of whole milk" can come out as "slash cold milk".
- "Oat milk" is very often transcribed as "oatmeal", and the rewriter doesn't do anything about it yet.

## Limits

- The rewrite leans on saying things twice, and the parser is allowed to piece the order together from whichever copy got through, so part of the gain is redundancy, not clearer speech.
- Below a certain signal level nothing helps. At 0 dB on the phone line both the original and every rewrite come back as fragments.
- One recognizer (Deepgram nova-3), one TTS model, four stock voices, all synthetic speech, synthetic noise. Real phone calls and real people sound different.
- The scorer is ours. It's deterministic and identical for the original and the rewrite, but it's still a normalizer we wrote: plurals, number words, "takeaway" = "to go", polarity words, the milk-word check. The "all-fields exact" rate depends on its choices. The LLM parser runs at temperature 0, but it's not perfectly repeatable: the ground-truth text check once came back 25/26 and 26/26 on a re-run.
- The rewrite is longer than the original. In the test runs it took 3.5–27.1 s of speech (medians 17.9 s and 19.4 s), against 5–8 s for the original. That's fine for a machine order line and probably annoying for a person.
- 20 held-out orders is a small sample. Treat the numbers as a demo, not a benchmark.
- Once the app is public, anything you type and the audio it makes are visible to other visitors in the history panel (last 50 orders).

## Running it

You need a Sprite with Python 3.12+ and an ffmpeg build that has `libopencore_amrnb`, plus two Sprites connectors: a custom-API one pointing at Deepgram, and an OpenRouter one.

```
cp connectors.example.json connectors.json     # fill in your two connector base URLs
python3 scripts/instrument_check.py            # parser + comparator on the ground-truth order text
python3 scripts/gate.py --split calib          # baseline vs rewrite on the calibration orders
python3 app/server.py                          # web app on :8080
```

To keep it running as a Sprite service:

```
sprite-env services create badline-web --cmd python3 --args app/server.py --dir "$PWD" --http-port 8080
```

The web app runs one order at a time, with daily caps on runs (`BADLINE_DAILY_CAP`, default 60) and on "Lock fields" parses (`BADLINE_PARSE_DAILY_CAP`, default 300). Rewrite drafts over 600 characters get rejected before any audio is made. Each order costs a few cents of TTS, plus fractions of a cent for recognition and LLM calls.

## Repo layout

| path | what |
|---|---|
| `agent/badline.py` | connectors, noise chain, parser, comparator, rewrite loop |
| `app/server.py`, `app/static/` | the web service, frontend UI, custom audio players, hero visual, and self-hosted fonts |
| `scripts/gate.py` | the held-out gate (baseline vs rewrite, both noise levels plus the stress row) |
| `scripts/build_fixtures.py`, `build_v2.py`, `build_test2.py` | fixture audio |
| `fixtures/` | orders, clean TTS, noisy versions at both levels, manifests with every seed |
| `results/` | pre-registrations, calibration runs, both test runs with full attempt logs |

## Credits

- Speech recognition by [Deepgram](https://deepgram.com) (nova-3).
- Voices by [ElevenLabs](https://elevenlabs.io) (eleven-multilingual-v2), and LLM calls (`deepseek/deepseek-v4.1-flash-1214` parser, `google/gemini-4-hydrogen` rewriter), both through [OpenRouter](https://openrouter.ai).
- Audio processing with [FFmpeg](https://ffmpeg.org) and the [opencore-amr](https://sourceforge.net/projects/opencore-amr/) AMR-NB codec (Apache-2.0).
- Hosting on [Fly.io Sprites](https://sprites.dev).
- Self-hosted typefaces: [Hanken Grotesk](https://github.com/hanken-co/Hanken-Grotesk) (Hanken Design Co., SIL OFL 1.1) and [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono) (JetBrains, SIL OFL 1.1), bundled via Fontsource.

## License

MIT, see `LICENSE`.

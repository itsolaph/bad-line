# Bad Line audio fixtures

Test audio for Bad Line: spoken cafe orders, each in a clean version and two noisy ones. We use them to check how well **machine transcription (STT)** keeps the locked order fields, negations above all. None of these files says anything about how well a human would understand the audio.

Everything here comes from `scripts/build_fixtures.py`. Run it from the repo root with `python3 scripts/build_fixtures.py`. It needs an ffmpeg with `libopencore_amrnb` on PATH (or `FFMPEG=/path/to/ffmpeg`), plus python3 (stdlib only).

## Contents

| Path | What |
|---|---|
| `orders.json` | 16 fictional orders: 6 `calib` + 10 `test` (10 more `test2` orders live in `orders_test2.json`, see below). Each has `spoken_text`, `locked.items[]` (`quantity`, `item`, `size`, `milk`, `modifiers[]`, `negations[]`; `null` means the caller didn't say) and `tricky` tags |
| `clean/<id>.wav` | Clean TTS speech, 16 kHz mono s16 |
| `cafe/<id>_cafe.wav` | Cafe babble + clatter + pink noise at 5 dB SNR |
| `bad_line/<id>_bad_line.wav` | 0 dB babble, phone band, AMR-NB codec, dropouts |
| `noise/babble_bed.wav`, `noise/clatter_bed.wav` | 40 s shared noise beds, generated once and reused |
| `manifest.json` | Every file with order id, split, condition, SNR, duration, levels, seeds, offsets, dropouts and sanity result |
| `tts_log.json` | TTS provider, model and per-call character counts |
| `sanity.json` | Counts and level ranges. Lists any silent or clipped file |

## How it was made

**TTS.** OpenRouter `/api/v1/audio/speech` with model `elevenlabs/eleven-multilingual-v2` (ElevenLabs provider), mp3 output. Orders rotate across 4 stock voices: `george`, `sarah`, `brian`, `lily` (4 orders each). TTS used 2,140 characters in total: 1,480 for the orders and 660 for the babble lines. The script decodes to 16 kHz mono, adds 0.25 s of silence before the speech and 0.4 s after, then sets the gain so active speech sits at -20 dBFS RMS. Active speech means the 20 ms frames within 35 dB of the loudest frame.

TTS output isn't bit-reproducible. The committed `clean/` WAVs are the reference, and everything downstream of them is deterministic.

**Babble bed** (seed `1225`). Eight unrelated chit-chat lines with no numbers, orders or negations. Each is spoken by a different non-target voice (`adam`, `alice`, `chris`, `jessica`, `will`, `laura`, `roger`, `matilda`). Six talker streams play these lines in rotated order with seeded start offsets and gains of 0 to -6 dB. They're mixed together, run through a light `aecho` room (37/71 ms), band-limited to 120–7000 Hz, and normalized to -20 dBFS RMS.

**Clatter bed** (seed `2026`). 30 synthetic cup/cutlery clinks from `aevalsrc`: decaying three-partial sines at 1.8–4.2 kHz, high-passed at 800 Hz. Clink times, frequencies, decays and amplitudes are seeded and listed in `manifest.json`. Because the bed is sparse, it's peak-limited to -1 dBFS rather than raised to a target RMS, which leaves it at about -29 dBFS RMS.

**cafe** (target 5 dB SNR). Babble bed at -20 dBFS RMS, the clatter bed with -9 dB of gain (about -38 dBFS RMS, so it stays light), and `anoisesrc` pink noise at -35 dBFS RMS. SNR is active-speech RMS against the RMS of the whole noise mix. A master gain then brings the peak down to -1 dBFS where needed, which leaves the SNR unchanged.

**bad_line** (target 0 dB SNR). Speech plus babble at 0 dB, using a different babble offset from cafe. Then:

- 4th-order 300 Hz high-pass and 4th-order 3400 Hz low-pass, resampled to 8 kHz
- AMR-NB 4.75 kbps round trip (`libopencore_amrnb`)
- three non-overlapping dropouts of 80–220 ms, hard-gated to silence with `aeval` and listed per file in `dropouts_s`
- resampled back to 16 kHz so every condition shares one format

SNR is measured full-band, before the band-pass and codec.

**Seeds.** Each order and condition gets a seed from `sha256("<id>|cafe")` or `sha256("<id>|bad_line")`. That seed drives the babble and clatter offsets, the pink-noise seed and the dropout times. Every seed and offset is written into `manifest.json`.

## Sanity checks (proxy for listening)

Every file must be at least 1 s long, have RMS above -50 dBFS, have active-frame fraction ≥ 0.15, contain zero samples at full scale, and peak at or below -0.5 dBFS. See `sanity.json`. These numbers stand in for listening; nobody actually listened to the files.

## Tricky cases covered

- Confusable numbers: fifteen/fifty, sixteen/sixty, thirteen/thirty, two/to, four/for
- Negation forms: no, not, without, don't, can't, the `un-` prefix
- decaf as a positive request vs. "not decaf"
- Orders with 2 or 3 items, and a split quantity ("one with soy and one with whole milk")
- One control order with no negation at all (`t06`)


## v2 levels and the second held-out set

After the first calibration run, the held-out noise levels were moved (rule in `results/PREREG.md`). At 0 dB on the phone line the recognizer only returned fragments for every order, and 5 dB cafe noise was too easy to say anything.

| Path | What |
|---|---|
| `v2/cafe/<id>_cafe.wav` | Same cafe chain and seeds, at **1 dB** SNR |
| `v2/bad_line/<id>_bad_line.wav` | Same phone-line chain and seeds, babble at **8 dB** SNR |
| `v2/manifest.json` | Seeds, offsets and dropouts for every v2 file |
| `cafe/`, `bad_line/` (the files above) | The original 5 dB / 0 dB versions, kept as a stress row |

`scripts/build_v2.py` builds the v2 files with `agent/badline.py`'s `degrade()`. With the v1 levels plugged in, that function reproduces the v1 files to within 1 LSB.

**Second held-out set, t11–t20.** These were written after test run 1 and committed in `orders_test2.json` (split `test2`) before any audio existed; see `results/PREREG_v2.md`. They cover the same tricky categories with new wording and items, and use the same voice rotation. `scripts/build_test2.py` made their audio:
- clean TTS with the same model and voices, through the Sprites OpenRouter connector rather than a direct key
- the v2 levels into `v2/`
- the v1 levels into `cafe/` and `bad_line/`

Every file is listed in `test2_manifest.json`.

In total: 26 orders (6 calib, 10 test, 10 test2).

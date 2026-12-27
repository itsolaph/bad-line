# Commit hash map

On 27 Dec 2026 the history was rewritten once, before anything was published. The only change was replacing two server-specific paths, a local ffmpeg path and a local env-file path, in the first commit's fixture builder and fixtures README (and the later diff that removed them), plus fixing "16.6 s" to "16.65 s" in one commit message. File contents, authors, dates and commit order are otherwise unchanged. Older notes and pre-registrations that cite the left-hand hashes refer to the commits on the right.

| old | new | commit |
|---|---|---|
| `5ec73e7` | `311faf6` | Add Bad Line audio fixtures: 16 orders, clean + cafe + bad_line |
| `ac84768` | `5689866` | Add agent core, day-1 gate runner and calib results |
| `b6bb20c` | `be93907` | Pre-register held-out levels (bad_line 8 dB, cafe 1 dB) before touching test |
| `56a84bd` | `c7917ff` | Rebuild held-out noisy fixtures at pre-registered levels (fixtures/v2), add stress row to gate |
| `b7fc333` | `14a3709` | Test gate result (single run, 8/1 dB + 0/5 dB stress): NO-GO on cafe 7/10 and max first-result 16.65 s |
| `affc48e` | `4edf717` | Comparator: repeats are not insertions, ignore closing phrases; try 1 drafts 2 candidates in parallel |
| `04155f1` | `45ce03e` | Pre-register second held-out set t11-t20 (labels + rules) before any TTS |
| `4a961d7` | `ca438a2` | Audio for held-out set t11-t20 (clean TTS, v2 8/1 dB, v1 0/5 dB stress) |
| `dd5a3b4` | `08db293` | Test run 2 (t11-t20, single run): cafe 8/10, bad_line 7/10, 0 flips, worst first result 15.25 s |
| `f4e640b` | `b8b86c0` | Web service + minimal live-log page, README, connector example; scrub server paths from fixture builder |
| `2a664e6` | `e3b2484` | Give audio players room in log tables |
| `22b1a69` | `e7dcca6` | Verifier fixes: milk-word grounding, script length cap, server caps and error hygiene, mobile layout, README/fixtures docs, LICENSE |

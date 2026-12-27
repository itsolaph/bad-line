"""Day-1 gate: baseline vs agent rewrite on held-out noise.

  python3 scripts/gate.py --split calib      # tuning set, look at it as much as you like
  python3 scripts/gate.py --split test       # held-out set, run once with frozen prompts

Every attempt goes to data/gate/<run_id>/attempts.jsonl, the summary to summary.json.
"""
import argparse, concurrent.futures as cf, json, os, statistics, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent"))
import badline as B

ap = argparse.ArgumentParser()
ap.add_argument("--split", default="calib")
ap.add_argument("--only", default="")
ap.add_argument("--tag", default="")
args = ap.parse_args()

run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + args.split + (("-" + args.tag) if args.tag else "")
outdir = os.path.join(B.DATA, "gate", run_id)
os.makedirs(outdir, exist_ok=True)
log = os.path.join(outdir, "attempts.jsonl")
orders = [o for o in B.load_orders() if (o["split"] == args.split or args.split == "all")]
if args.only:
    orders = [o for o in orders if o["id"] in args.only.split(",")]
B.log_event(log, run_id=run_id, stage="config", extract_model=B.EXTRACT_MODEL, rewrite_model=B.REWRITE_MODEL,
            tts_model=B.TTS_MODEL, stt=B.STT_QUERY, max_rewrites=B.MAX_REWRITES, probe_seeds=B.PROBE_SEEDS,
            orders=[o["id"] for o in orders])

pool = cf.ThreadPoolExecutor(16)
ALL_CONDS = ("clean",) + B.CONDITIONS + ("cafe_stress", "bad_line_stress")
rows = []
for o in orders:
    oid = o["id"]
    clean = os.path.join(B.FIX, "clean", oid + ".wav")
    # baseline: the committed fixture files. cafe/bad_line = v2 pre-registered levels; *_stress = v1 levels
    base_files = {"clean": clean, "cafe": os.path.join(B.FIX, "v2", "cafe", oid + "_cafe.wav"),
                  "bad_line": os.path.join(B.FIX, "v2", "bad_line", oid + "_bad_line.wav"),
                  "cafe_stress": os.path.join(B.FIX, "cafe", oid + "_cafe.wav"),
                  "bad_line_stress": os.path.join(B.FIX, "bad_line", oid + "_bad_line.wav")}
    base_f = {c: pool.submit(B.listen, p, o["locked"]) for c, p in base_files.items()}
    agent = B.run_agent(o, clean, run_id, log, pool)
    base = {c: f.result() for c, f in base_f.items()}
    for c, r in base.items():
        B.log_event(log, run_id=run_id, order_id=oid, stage="heldout", who="original", condition=c, **r)
    rew = {}
    if agent["chosen"]:
        wav = os.path.join(B.DATA, agent["chosen"]["audio"])

        def ho(c):
            if c == "clean":
                return B.listen(wav, o["locked"])
            cond = c.replace("_stress", "")
            snr = B.STRESS_SNR[cond] if c.endswith("_stress") else None
            out = os.path.join(B.DATA, "audio", "%s_%s_heldout_%s.wav" % (run_id, oid, c))
            meta = B.degrade(wav, cond, B.heldout_seed(oid, cond), out, ref_duration=agent["ref_duration_s"], snr=snr)
            r = B.listen(out, o["locked"])
            r.update(audio=os.path.relpath(out, B.DATA), noise=meta)
            return r
        futs = {c: pool.submit(ho, c) for c in ALL_CONDS}
        rew = {c: f.result() for c, f in futs.items()}
        for c, r in rew.items():
            B.log_event(log, run_id=run_id, order_id=oid, stage="heldout", who="rewrite", condition=c,
                        script=agent["chosen"]["script"], **r)
    row = dict(id=oid, first_result_s=agent["first_result_s"], total_s=agent["total_s"], accepted=agent["accepted"],
               n_attempts=len(agent["attempts"]), chosen_attempt=agent["chosen"] and agent["chosen"]["attempt"],
               script=agent["chosen"] and agent["chosen"]["script"], original=o["spoken_text"],
               original_probe_exact=sum(r["exact"] for r in agent["original_probe"]))
    for c in ALL_CONDS:
        b = base[c]
        row["base_" + c] = dict(exact=b["exact"], flips=b["neg_flips"], omitted=b["neg_omitted"],
                                transcript=b["transcript"], diffs=B.diff_text(b["diffs"]))
        if c in rew:
            r = rew[c]
            row["rew_" + c] = dict(exact=r["exact"], flips=r["neg_flips"], omitted=r["neg_omitted"],
                                   transcript=r["transcript"], diffs=B.diff_text(r["diffs"]))
        else:
            row["rew_" + c] = None
    rows.append(row)
    print(oid, "first %.1fs total %.1fs" % (row["first_result_s"] or -1, row["total_s"]),
          " ".join("%s:%s->%s" % (c, int(row["base_" + c]["exact"]), int(bool(row["rew_" + c] and row["rew_" + c]["exact"])))
                   for c in ALL_CONDS), flush=True)

# ------------------------------------------------------------------ summary
summ = dict(run_id=run_id, split=args.split, n=len(rows), conditions={},
            levels=dict(cafe=B.CAFE_SNR, bad_line=B.BADLINE_SNR, cafe_stress=B.STRESS_SNR["cafe"],
                        bad_line_stress=B.STRESS_SNR["bad_line"]))
for c in ALL_CONDS:
    be = [r["base_" + c]["exact"] for r in rows]
    re_ = [bool(r["rew_" + c] and r["rew_" + c]["exact"]) for r in rows]
    summ["conditions"][c] = dict(
        baseline_exact=sum(be), rewrite_exact=sum(re_),
        baseline_neg_flips=sum(r["base_" + c]["flips"] for r in rows),
        rewrite_neg_flips=sum((r["rew_" + c] or {}).get("flips", 0) for r in rows),
        baseline_neg_omitted=sum(r["base_" + c]["omitted"] for r in rows),
        rewrite_neg_omitted=sum((r["rew_" + c] or {}).get("omitted", 0) for r in rows),
        recovered=[r["id"] for r, b, w in zip(rows, be, re_) if not b and w],
        regressions=[r["id"] for r, b, w in zip(rows, be, re_) if b and not w])
fr = [r["first_result_s"] for r in rows if r["first_result_s"] is not None]
summ["latency_first_result_s"] = dict(median=statistics.median(fr) if fr else None, max=max(fr) if fr else None,
                                      all=fr)
summ["no_valid_rewrite"] = [r["id"] for r in rows if not r["script"]]
n = len(rows)
noisy = [summ["conditions"][c] for c in B.CONDITIONS]
summ["gate"] = dict(
    rewrite_exact_ge_80pct_each_condition=all(x["rewrite_exact"] >= 0.8 * n for x in noisy),
    zero_negation_flips=all(x["rewrite_neg_flips"] == 0 for x in noisy),
    recovered_ge_3=sum(len(x["recovered"]) for x in noisy) >= 3,
    first_result_le_15s=bool(fr) and max(fr) <= 15.0,
    first_result_median_le_15s=bool(fr) and statistics.median(fr) <= 15.0)
summ["usage"] = B.usage_snapshot()
json.dump(dict(summary=summ, rows=rows), open(os.path.join(outdir, "summary.json"), "w"), indent=1)
print(json.dumps(summ, indent=1))
pool.shutdown()

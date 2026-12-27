"""Build audio for the second held-out set (t11-t20): clean TTS + v2 levels + v1 stress levels.
Same TTS model and voices as the original fixtures (through the Sprites OpenRouter connector), same
decode/normalize step, same noise chain and seed rule."""
import json, os, sys, tempfile, concurrent.futures as cf
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent"))
import badline as B

orders = [o for o in B.load_orders() if o["split"] == "test2"]
assert len(orders) == 10
man = []


def build(o):
    oid = o["id"]
    clean = os.path.join(B.FIX, "clean", oid + ".wav")
    mp3, cached = B.tts(o["spoken_text"], o["voice"])
    with tempfile.TemporaryDirectory(dir=os.path.join(B.DATA, "tmp")) as td:
        B.decode_norm(mp3, clean, td)
    out = [dict(file=os.path.relpath(clean, B.FIX), order_id=oid, condition="clean", voice=o["voice"],
                tts_model=B.TTS_MODEL, **{k: v for k, v in B.stats(clean).items() if not k.startswith("_")})]
    for c in B.CONDITIONS:
        for level, path, snr in (("v2", os.path.join(B.FIX, "v2", c, "%s_%s.wav" % (oid, c)), None),
                                 ("v1_stress", os.path.join(B.FIX, c, "%s_%s.wav" % (oid, c)), B.STRESS_SNR[c])):
            meta = B.degrade(clean, c, B.heldout_seed(oid, c), path, snr=snr)
            s = B.stats(path)
            meta.update(file=os.path.relpath(path, B.FIX), order_id=oid, level=level, peak_dbfs=s["peak_dbfs"],
                        clipped_samples=s["clipped_samples"])
            out.append(meta)
    return out


with cf.ThreadPoolExecutor(5) as ex:
    for rows in ex.map(build, orders):
        man += rows
json.dump({"note": "t11-t20 audio; see results/PREREG_v2.md", "files": man},
          open(os.path.join(B.FIX, "test2_manifest.json"), "w"), indent=1)
print(len(man), "files; max peak", max(m.get("peak_dbfs", -99) for m in man),
      "clips", sum(m.get("clipped_samples", 0) for m in man), B.usage_snapshot())

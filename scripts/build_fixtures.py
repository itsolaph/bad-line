#!/usr/bin/env python3
"""Build Bad Line audio fixtures: orders.json, clean TTS speech, cafe + bad_line noisy variants,
manifest.json, sanity.json. Deterministic given the cached TTS audio (seeds derived from ids).
Run: python3 scripts/build_fixtures.py   (from repo root). Needs OPENROUTER_API_KEY in the environment
only when TTS cache is missing."""
import array, hashlib, json, math, os, random, re, shutil, subprocess, sys, time, urllib.request, urllib.error, wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "fixtures")
CACHE = os.path.join(ROOT, ".cache", "tts")
TMP = os.path.join(ROOT, ".cache", "tmp")
FF = os.environ.get("FFMPEG") or shutil.which("ffmpeg") or "ffmpeg"
SR = 16000
TTS_PROVIDER = "OpenRouter /api/v1/audio/speech (provider: ElevenLabs)"
TTS_MODEL = "elevenlabs/eleven-multilingual-v2"
CHAR_CAP = 6000
TARGET_ACTIVE_DBFS = -20.0
CAFE_SNR = 5.0
BADLINE_SNR = 0.0
BED_SECONDS = 40.0
BABBLE_SEED = 1225
CLATTER_SEED = 2026

for d in (FIX, CACHE, TMP, os.path.join(FIX, "clean"), os.path.join(FIX, "cafe"),
          os.path.join(FIX, "bad_line"), os.path.join(FIX, "noise")):
    os.makedirs(d, exist_ok=True)


def it(q, item, size=None, milk=None, modifiers=None, negations=None):
    return {"quantity": q, "item": item, "size": size, "milk": milk,
            "modifiers": modifiers or [], "negations": negations or []}


ORDERS = [
    # ---------------- calibration ----------------
    dict(id="c01", split="calib", voice="george",
         spoken_text="Hi, can I get two large oat milk lattes, extra hot, with no sugar please?",
         items=[it(2, "latte", "large", "oat", ["extra hot"], ["no sugar"])],
         tricky=["negation:no", "number:two/to"]),
    dict(id="c02", split="calib", voice="sarah",
         spoken_text="Hey, yeah, just one small drip coffee. Not decaf, black, no room at the top.",
         items=[it(1, "drip coffee", "small", "none", ["black"], ["not decaf", "no room"])],
         tricky=["negation:not", "negation:no", "flip:decaf"]),
    dict(id="c03", split="calib", voice="brian",
         spoken_text="Hi, I'd like fifteen butter croissants for pickup at nine, and please don't warm them up.",
         items=[it(15, "butter croissant", None, None, ["pickup at nine"], ["don't warm them up"])],
         tricky=["number:fifteen/fifty", "negation:contraction"]),
    dict(id="c04", split="calib", voice="lily",
         spoken_text="Can I have a medium chai latte with almond milk, and a blueberry muffin without butter, thanks.",
         items=[it(1, "chai latte", "medium", "almond"),
                it(1, "blueberry muffin", None, None, [], ["without butter"])],
         tricky=["multi_item:2", "negation:without"]),
    dict(id="c05", split="calib", voice="george",
         spoken_text="Okay, one regular mocha with whole milk, two pumps of mint, no whipped cream. And that's for here, not to go.",
         items=[it(1, "mocha", "regular", "whole", ["two pumps of mint", "for here"], ["no whipped cream", "not to go"])],
         tricky=["number:two/to", "homophone:for/four", "negation:not"]),
    dict(id="c06", split="calib", voice="sarah",
         spoken_text="Hi there, three large iced green teas, unsweetened, and with no lemon, please.",
         items=[it(3, "iced green tea", "large", None, ["unsweetened"], ["no lemon"])],
         tricky=["negation:un-prefix", "negation:no"]),
    # ---------------- held-out test ----------------
    dict(id="t01", split="test", voice="brian",
         spoken_text="Hi, I need fifty mini cinnamon rolls for Saturday morning, with no icing on any of them.",
         items=[it(50, "mini cinnamon roll", None, None, ["for Saturday morning"], ["no icing"])],
         tricky=["number:fifty/fifteen", "negation:no"]),
    dict(id="t02", split="test", voice="lily",
         spoken_text="Can I get two flat whites, one with soy and one with whole milk, and no sweetener in either.",
         items=[it(1, "flat white", None, "soy", [], ["no sweetener"]),
                it(1, "flat white", None, "whole", [], ["no sweetener"])],
         tricky=["multi_item:2", "split_quantity", "negation:no"]),
    dict(id="t03", split="test", voice="george",
         spoken_text="One large cold brew with a splash of oat milk. Not sweetened, and I don't want any ice.",
         items=[it(1, "cold brew", "large", "oat", ["splash of milk"], ["not sweetened", "no ice"])],
         tricky=["negation:not", "negation:contraction"]),
    dict(id="t04", split="test", voice="sarah",
         spoken_text="Okay so, a small hot chocolate with no marshmallows, two cheese scones, heated up, and a medium americano, but not decaf.",
         items=[it(1, "hot chocolate", "small", None, [], ["no marshmallows"]),
                it(2, "cheese scone", None, None, ["heated up"], []),
                it(1, "americano", "medium", None, [], ["not decaf"])],
         tricky=["multi_item:3", "negation:no", "negation:not", "flip:decaf"]),
    dict(id="t05", split="test", voice="brian",
         spoken_text="It's for pickup. Four medium cappuccinos with skim milk, but please, no cinnamon and no cocoa on top.",
         items=[it(4, "cappuccino", "medium", "skim", ["for pickup"], ["no cinnamon", "no cocoa"])],
         tricky=["homophone:four/for", "negation:no"]),
    dict(id="t06", split="test", voice="lily",
         spoken_text="Can I get two lattes to go? Medium, vanilla, oat milk, and an extra shot in both of them.",
         items=[it(2, "latte", "medium", "oat", ["vanilla", "extra shot", "to go"], [])],
         tricky=["number:two/to", "control:no_negation"]),
    dict(id="t07", split="test", voice="george",
         spoken_text="A large matcha latte with coconut milk, please. I can't have dairy, so no whipped cream, and not too sweet.",
         items=[it(1, "matcha latte", "large", "coconut", [], ["no dairy", "no whipped cream", "not too sweet"])],
         tricky=["negation:can't/can", "negation:no", "negation:not"]),
    dict(id="t08", split="test", voice="sarah",
         spoken_text="Hey, could I grab sixteen glazed donuts, and a dozen plain bagels, unsliced, without cream cheese.",
         items=[it(16, "glazed donut"),
                it(12, "plain bagel", None, None, [], ["unsliced", "without cream cheese"])],
         tricky=["number:sixteen/sixty", "multi_item:2", "negation:un-prefix", "negation:without"]),
    dict(id="t09", split="test", voice="brian",
         spoken_text="Just one double espresso, decaf, with no sugar. Nothing else, thanks.",
         items=[it(1, "espresso", "double", None, ["decaf"], ["no sugar"])],
         tricky=["flip:decaf_positive", "negation:no"]),
    dict(id="t10", split="test", voice="lily",
         spoken_text="Hi, I'm ordering for the team. Thirteen small English breakfast teas with milk, and no sugar in any of them.",
         items=[it(13, "English breakfast tea", "small", "regular", [], ["no sugar"])],
         tricky=["number:thirteen/thirty", "homophone:for/four", "negation:no"]),
]

# Unrelated chatter for the babble bed (no orders, numbers or negations), each by a non-target voice.
BABBLE = [
    ("adam", "So I told her the train was running late again, and she just laughed about it."),
    ("alice", "Honestly the weather this week has been all over the place, sunny and then pouring rain."),
    ("chris", "Did you see the new paintings they put up by the window? I kind of like the blue one."),
    ("jessica", "My cousin is moving across town next month, so we're helping her pack on the weekend."),
    ("will", "The meeting went long, and then everybody wanted to talk about the holiday schedule."),
    ("laura", "I've been reading this mystery novel, and the ending keeps surprising me."),
    ("roger", "We should try that little park by the river sometime, it gets really pretty at sunset."),
    ("matilda", "Anyway, the dog finally learned to sit, which took forever, but we're very proud."),
]


def seed_of(*parts):
    return int(hashlib.sha256("|".join(parts).encode()).hexdigest()[:8], 16)


def ff(*args):
    cmd = [FF, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"] + [str(a) for a in args]
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg failed: %s\n%s" % (" ".join(cmd)[:600], r.stderr[-1500:]))
    return r


def max_volume_db(path):
    cmd = [FF, "-nostdin", "-hide_banner", "-i", path, "-af", "volumedetect", "-f", "null", "-"]
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    m = re.search(r"max_volume:\s*(-?[\d.]+|-inf) dB", r.stderr)
    return float(m.group(1)) if m and m.group(1) != "-inf" else -200.0


def read_wav(path):
    with wave.open(path, "rb") as w:
        assert w.getsampwidth() == 2 and w.getnchannels() == 1, path
        sr = w.getframerate()
        a = array.array("h")
        a.frombytes(w.readframes(w.getnframes()))
    if sys.byteorder != "little":
        a.byteswap()
    return a, sr


def db(x):
    return 20 * math.log10(x) if x > 0 else -200.0


def stats(path):
    a, sr = read_wav(path)
    n = len(a)
    fl = int(0.02 * sr)
    frames = []
    tot = 0.0
    peak = 0
    clips = 0
    for i in range(0, n - fl + 1, fl):
        s = 0.0
        for v in a[i:i + fl]:
            s += v * v
            av = abs(v)
            if av > peak:
                peak = av
            if av >= 32767:
                clips += 1
        tot += s
        frames.append(s / fl)
    rms_all = math.sqrt(tot / max(1, len(frames) * fl)) / 32768
    mx = max(frames) if frames else 0
    thr = max(mx * 10 ** (-35 / 10), (10 ** (-60 / 20) * 32768) ** 2)
    act = [f for f in frames if f >= thr]
    active_rms = math.sqrt(sum(act) / len(act)) / 32768 if act else 0.0
    return dict(duration_s=round(n / sr, 3), sample_rate=sr, rms_dbfs=round(db(rms_all), 2),
                active_rms_dbfs=round(db(active_rms), 2), active_fraction=round(len(act) / max(1, len(frames)), 3),
                peak_dbfs=round(db(peak / 32768), 2), clipped_samples=clips,
                _rms=rms_all, _active=active_rms)


def env_key(name):
    v = os.environ.get(name)
    if not v:
        raise SystemExit("missing env var " + name)
    return v


TTS_LOG = {"provider": TTS_PROVIDER, "model": TTS_MODEL, "calls": [], "chars_billed_this_run": 0}


def tts(text, voice, tag):
    h = hashlib.sha1(("%s|%s|%s" % (TTS_MODEL, voice, text)).encode()).hexdigest()[:12]
    out = os.path.join(CACHE, "%s_%s_%s.mp3" % (tag, voice, h))
    if os.path.exists(out) and os.path.getsize(out) > 1000:
        TTS_LOG["calls"].append(dict(tag=tag, voice=voice, chars=len(text), cached=True))
        return out
    key = env_key("OPENROUTER_API_KEY")
    body = json.dumps({"model": TTS_MODEL, "input": text, "voice": voice, "response_format": "mp3"}).encode()
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request("https://openrouter.ai/api/v1/audio/speech", data=body,
                                         headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
            r = urllib.request.urlopen(req, timeout=120)
            ct = r.headers.get("Content-Type", "")
            data = r.read()
            if not ct.startswith("audio") or len(data) < 1000:
                raise RuntimeError("bad response %s %d %r" % (ct, len(data), data[:200]))
            with open(out, "wb") as f:
                f.write(data)
            TTS_LOG["calls"].append(dict(tag=tag, voice=voice, chars=len(text), cached=False,
                                         generation_id=r.headers.get("X-Generation-Id")))
            TTS_LOG["chars_billed_this_run"] += len(text)
            return out
        except urllib.error.HTTPError as e:
            last = "HTTP %s %s" % (e.code, e.read()[:300])
        except Exception as e:
            last = repr(e)[:300]
        time.sleep(3 * (attempt + 1))
    raise RuntimeError("TTS failed for %s: %s" % (tag, last))


def decode_norm(mp3, out_wav, pre=0.25, post=0.4):
    """mp3 -> 16 kHz mono s16 with silence padding, then gain so active speech RMS = TARGET_ACTIVE_DBFS."""
    tmp = os.path.join(TMP, "dec.wav")
    ff("-i", mp3, "-af", "aresample=%d,adelay=%d:all=1,apad=pad_dur=%s" % (SR, int(pre * 1000), post),
       "-ac", 1, "-ar", SR, "-c:a", "pcm_s16le", tmp)
    s = stats(tmp)
    g = TARGET_ACTIVE_DBFS - s["active_rms_dbfs"]
    g = min(g, -1.0 - s["peak_dbfs"])  # never clip
    ff("-i", tmp, "-af", "volume=%.3fdB" % g, "-c:a", "pcm_s16le", out_wav)
    return out_wav


def norm_rms(src, dst, target_dbfs):
    s = stats(src)
    g = target_dbfs - s["rms_dbfs"]
    g = min(g, -1.0 - s["peak_dbfs"])  # sparse beds (clatter) are peak-limited, never clipped
    ff("-i", src, "-af", "volume=%.3fdB" % g, "-c:a", "pcm_s16le", dst)


# ---------------------------------------------------------------- 0. orders.json
orders_out = []
for o in ORDERS:
    orders_out.append({"id": o["id"], "split": o["split"], "voice": o["voice"], "spoken_text": o["spoken_text"],
                       "locked": {"items": o["items"]}, "tricky": o["tricky"]})
with open(os.path.join(FIX, "orders.json"), "w") as f:
    json.dump({"schema": "locked.items[] each has quantity, item, size, milk, modifiers[], negations[]; "
                         "null = not specified by the caller",
               "orders": orders_out}, f, indent=2)

total_chars = sum(len(o["spoken_text"]) for o in ORDERS) + sum(len(t) for _, t in BABBLE)
print("planned TTS chars:", total_chars)
if total_chars > CHAR_CAP:
    raise SystemExit("char cap exceeded")

# ---------------------------------------------------------------- 1. clean speech
clean_paths = {}
for o in ORDERS:
    mp3 = tts(o["spoken_text"], o["voice"], o["id"])
    clean_paths[o["id"]] = decode_norm(mp3, os.path.join(FIX, "clean", "%s.wav" % o["id"]))
print("clean done")

# ---------------------------------------------------------------- 2. babble bed (8 talkers' chatter -> 6 overlapping streams)
bab_wavs = []
for i, (v, t) in enumerate(BABBLE):
    mp3 = tts(t, v, "babble%02d" % i)
    bab_wavs.append(decode_norm(mp3, os.path.join(TMP, "bab%02d.wav" % i), pre=0.05, post=0.35))
rng = random.Random(BABBLE_SEED)
stream_files = []
for k in range(6):
    order = bab_wavs[k:] + bab_wavs[:k]
    lst = os.path.join(TMP, "st%d.txt" % k)
    with open(lst, "w") as f:
        for p in order:
            f.write("file '%s'\n" % p)
    sp = os.path.join(TMP, "st%d.wav" % k)
    ff("-f", "concat", "-safe", 0, "-i", lst, "-c:a", "pcm_s16le", sp)
    stream_files.append(sp)
offsets = [round(rng.uniform(0, 12), 3) for _ in range(6)]
gains = [round(-rng.uniform(0, 6), 2) for _ in range(6)]
inputs = []
fc = []
for k, sp in enumerate(stream_files):
    inputs += ["-stream_loop", 2, "-i", sp]
    fc.append("[%d]atrim=start=%s:duration=%s,asetpts=PTS-STARTPTS,volume=%sdB[s%d]" % (k, offsets[k], BED_SECONDS, gains[k], k))
fc.append("".join("[s%d]" % k for k in range(6)) +
          "amix=inputs=6:normalize=0:duration=longest,aecho=0.8:0.6:37|71:0.22|0.12,highpass=f=120,lowpass=f=7000[out]")
bed_raw = os.path.join(TMP, "babble_raw.wav")
ff(*inputs, "-filter_complex", ";".join(fc), "-map", "[out]", "-ac", 1, "-ar", SR, "-c:a", "pcm_s16le", bed_raw)
BABBLE_BED = os.path.join(FIX, "noise", "babble_bed.wav")
norm_rms(bed_raw, BABBLE_BED, -20.0)
babble_meta = dict(seed=BABBLE_SEED, streams=6, stream_offsets_s=offsets, stream_gains_db=gains)
print("babble done", babble_meta)

# ---------------------------------------------------------------- 3. clatter bed (synthetic cup/cutlery clinks, aevalsrc)
rng = random.Random(CLATTER_SEED)
terms = []
events = []
for _ in range(30):
    T = round(rng.uniform(0.2, BED_SECONDS - 0.5), 3)
    fq = round(rng.uniform(1800, 4200), 1)
    dk = round(rng.uniform(18, 45), 1)
    a = round(rng.uniform(0.15, 0.5), 3)
    events.append(dict(t=T, f=fq, decay=dk, amp=a))
    terms.append("if(between(t,{T},{E}),{a}*(sin(2*PI*{f}*(t-{T}))+0.6*sin(2*PI*{f2}*(t-{T}))+0.3*sin(2*PI*{f3}*(t-{T})))*exp(-{d}*(t-{T})),0)"
                 .format(T=T, E=round(T + 0.35, 3), a=a, f=fq, f2=round(fq * 1.47, 1), f3=round(fq * 2.31, 1), d=dk))
clat_raw = os.path.join(TMP, "clatter_raw.wav")
ff("-f", "lavfi", "-i", "aevalsrc=exprs='%s':s=%d:d=%s" % ("+".join(terms), SR, BED_SECONDS),
   "-af", "highpass=f=800", "-ac", 1, "-c:a", "pcm_s16le", clat_raw)
CLATTER_BED = os.path.join(FIX, "noise", "clatter_bed.wav")
norm_rms(clat_raw, CLATTER_BED, -20.0)
print("clatter done")

# pink noise calibration: RMS of anoisesrc pink at amplitude 1
pk = os.path.join(TMP, "pinkcal.wav")
ff("-f", "lavfi", "-i", "anoisesrc=color=pink:seed=1:amplitude=1:sample_rate=%d:duration=10" % SR, "-c:a", "pcm_s16le", pk)
PINK_RMS_DB_AT_1 = stats(pk)["rms_dbfs"]

CAFE_REL = dict(babble_db=0.0, clatter_db=-9.0, pink_db=-15.0)  # relative to babble bed level (-20 dBFS)


def pink_amp(target_dbfs):
    return 10 ** ((target_dbfs - PINK_RMS_DB_AT_1) / 20)


def finalize(tmp_f32, out_wav, extra_af=None, peak_target=-1.0):
    mv = max_volume_db(tmp_f32)
    g = min(0.0, peak_target - mv)
    af = (extra_af + "," if extra_af else "") + "volume=%.3fdB" % g
    ff("-i", tmp_f32, "-af", af, "-ac", 1, "-ar", SR, "-c:a", "pcm_s16le", out_wav)
    return g


manifest = []
sanity_fail = []


def add(path, o, cond, extra):
    s = stats(path)
    e = dict(file=os.path.relpath(path, FIX), order_id=o["id"], split=o["split"], condition=cond, voice=o["voice"],
             tts_provider=TTS_PROVIDER, tts_model=TTS_MODEL)
    e.update({k: v for k, v in s.items() if not k.startswith("_")})
    e.update(extra)
    problems = []
    if s["duration_s"] < 1.0:
        problems.append("too short")
    if s["rms_dbfs"] < -50 or s["active_fraction"] < 0.15:
        problems.append("silent/too quiet")
    if s["clipped_samples"] > 0 or s["peak_dbfs"] > -0.5:
        problems.append("clipped")
    e["sanity"] = "ok" if not problems else ";".join(problems)
    if problems:
        sanity_fail.append((e["file"], problems))
    manifest.append(e)


bed_len = BED_SECONDS
for o in ORDERS:
    cp = clean_paths[o["id"]]
    cs = stats(cp)
    D = cs["duration_s"]
    S_act = cs["_active"]
    add(cp, o, "clean", dict(snr_db=None))

    # ---- cafe: babble + clatter + pink at 5 dB SNR (active speech level vs total noise RMS)
    sd = seed_of(o["id"], "cafe")
    r = random.Random(sd)
    o_b = round(r.uniform(0, bed_len - D - 0.1), 3)
    o_c = round(r.uniform(0, bed_len - D - 0.1), 3)
    pink_seed = sd % 2147483647
    noise = os.path.join(TMP, "n_%s_cafe.wav" % o["id"])
    ff("-i", BABBLE_BED, "-i", CLATTER_BED, "-f", "lavfi", "-i",
       "anoisesrc=color=pink:seed=%d:amplitude=%.6f:sample_rate=%d:duration=%s" % (pink_seed, pink_amp(-20 + CAFE_REL["pink_db"]), SR, D),
       "-filter_complex",
       "[0]atrim=start=%s:duration=%s,asetpts=PTS-STARTPTS[b];"
       "[1]atrim=start=%s:duration=%s,asetpts=PTS-STARTPTS,volume=%sdB[c];"
       "[b][c][2]amix=inputs=3:normalize=0:duration=first[n]" % (o_b, D, o_c, D, CAFE_REL["clatter_db"]),
       "-map", "[n]", "-c:a", "pcm_s16le", noise)
    N = stats(noise)["_rms"]
    g = db(S_act) - db(N) - CAFE_SNR
    mix = os.path.join(TMP, "m_%s_cafe.wav" % o["id"])
    ff("-i", cp, "-i", noise, "-filter_complex",
       "[1]volume=%.3fdB[n];[0][n]amix=inputs=2:normalize=0:duration=first[o]" % g,
       "-map", "[o]", "-c:a", "pcm_f32le", mix)
    out = os.path.join(FIX, "cafe", "%s_cafe.wav" % o["id"])
    mg = finalize(mix, out)
    add(out, o, "cafe", dict(snr_db=CAFE_SNR, snr_definition="active speech RMS vs total noise RMS, before master gain",
                             seed=sd, babble_offset_s=o_b, clatter_offset_s=o_c, pink_seed=pink_seed,
                             noise_gain_db=round(g, 3), master_gain_db=round(mg, 3)))

    # ---- bad_line: 0 dB babble, 300-3400 Hz band, 8 kHz, AMR-NB 4.75 kbps round trip, deterministic dropouts
    sd = seed_of(o["id"], "bad_line")
    r = random.Random(sd)
    o_b2 = round(r.uniform(0, bed_len - D - 0.1), 3)
    seg = os.path.join(TMP, "n_%s_bl.wav" % o["id"])
    ff("-i", BABBLE_BED, "-af", "atrim=start=%s:duration=%s,asetpts=PTS-STARTPTS" % (o_b2, D), "-c:a", "pcm_s16le", seg)
    N2 = stats(seg)["_rms"]
    g2 = db(S_act) - db(N2) - BADLINE_SNR
    mix2 = os.path.join(TMP, "m_%s_bl.wav" % o["id"])
    ff("-i", cp, "-i", seg, "-filter_complex",
       "[1]volume=%.3fdB[n];[0][n]amix=inputs=2:normalize=0:duration=first[o]" % g2,
       "-map", "[o]", "-c:a", "pcm_f32le", mix2)
    pre_g = min(0.0, -3.0 - max_volume_db(mix2))
    amr = os.path.join(TMP, "c_%s.amr" % o["id"])
    ff("-i", mix2, "-af",
       "volume=%.3fdB,highpass=f=300:poles=2,highpass=f=300:poles=2,lowpass=f=3400:poles=2,lowpass=f=3400:poles=2,aresample=8000" % pre_g,
       "-ac", 1, "-ar", 8000, "-c:a", "libopencore_amrnb", "-b:a", "4.75k", amr)
    # dropouts: 3 non-overlapping gaps of 80-220 ms inside the padded speech region
    drops = []
    tries = 0
    while len(drops) < 3 and tries < 200:
        tries += 1
        dur = round(r.uniform(0.08, 0.22), 3)
        st = round(r.uniform(0.3, max(0.4, D - 0.6 - dur)), 3)
        if all(st + dur + 0.25 < a or st > b + 0.25 for a, b in drops):
            drops.append((st, round(st + dur, 3)))
    drops.sort()
    gate = "*".join("(1-between(t,%s,%s))" % (a, b) for a, b in drops)
    dec = os.path.join(TMP, "d_%s_bl.wav" % o["id"])
    ff("-i", amr, "-af", "aeval=exprs='val(0)*%s'" % gate, "-ac", 1, "-c:a", "pcm_f32le", dec)
    out2 = os.path.join(FIX, "bad_line", "%s_bad_line.wav" % o["id"])
    mg2 = finalize(dec, out2, extra_af="aresample=%d" % SR)
    add(out2, o, "bad_line", dict(snr_db=BADLINE_SNR, snr_definition="active speech RMS vs babble RMS, full-band, before band-pass/codec",
                                  seed=sd, babble_offset_s=o_b2, noise_gain_db=round(g2, 3), pre_codec_gain_db=round(pre_g, 3),
                                  band_hz=[300, 3400], codec="AMR-NB 4.75 kbps @ 8 kHz (libopencore_amrnb), stored as 16 kHz PCM",
                                  dropouts_s=[list(x) for x in drops], master_gain_db=round(mg2, 3)))
    print(o["id"], "done")

for name, p in (("babble_bed", BABBLE_BED), ("clatter_bed", CLATTER_BED)):
    s = stats(p)
    if s["clipped_samples"] > 0 or s["peak_dbfs"] > -0.5 or s["rms_dbfs"] < -50:
        sanity_fail.append((os.path.relpath(p, FIX), ["bed level/clip"]))
    manifest.append(dict(file=os.path.relpath(p, FIX), order_id=None, split=None, condition="noise_bed:" + name,
                         snr_db=None, **{k: v for k, v in s.items() if not k.startswith("_")},
                         **(babble_meta if name == "babble_bed" else dict(seed=CLATTER_SEED, events=events))))

with open(os.path.join(FIX, "manifest.json"), "w") as f:
    json.dump({"tts_provider": TTS_PROVIDER, "tts_model": TTS_MODEL, "sample_rate": SR, "pcm": "s16le mono",
               "clean_target_active_dbfs": TARGET_ACTIVE_DBFS, "cafe_relative_levels_db": CAFE_REL,
               "pink_rms_dbfs_at_amplitude_1": PINK_RMS_DB_AT_1, "files": manifest}, f, indent=2)

TTS_LOG["chars_total_all_texts"] = total_chars
TTS_LOG["note"] = "all texts synthesized once (first run billed %d chars); reruns use .cache/tts" % total_chars
with open(os.path.join(FIX, "tts_log.json"), "w") as f:
    json.dump(TTS_LOG, f, indent=2)

counts = {}
for e in manifest:
    counts[e["condition"]] = counts.get(e["condition"], 0) + 1
summary = dict(counts=counts, tts_chars_total=total_chars, tts_chars_billed_this_run=TTS_LOG["chars_billed_this_run"],
               sanity_failures=sanity_fail,
               duration_range={c: [min(e["duration_s"] for e in manifest if e["condition"] == c),
                                   max(e["duration_s"] for e in manifest if e["condition"] == c)] for c in counts},
               rms_range={c: [min(e["rms_dbfs"] for e in manifest if e["condition"] == c),
                              max(e["rms_dbfs"] for e in manifest if e["condition"] == c)] for c in counts},
               peak_max={c: max(e["peak_dbfs"] for e in manifest if e["condition"] == c) for c in counts})
with open(os.path.join(FIX, "sanity.json"), "w") as f:
    json.dump(summary, f, indent=2)
print(json.dumps(summary, indent=1))


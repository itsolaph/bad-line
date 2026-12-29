(function () {
  "use strict";

  const $ = (s) => document.querySelector(s);
  const esc = (s) =>
    String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  const COND = {
    cafe: { label: "Busy cafe", desc: "1 dB SNR babble, cup clatter, pink noise" },
    bad_line: { label: "Bad phone line", desc: "8 dB SNR, 300 to 3400 Hz, AMR-NB 4.75 kbps, dropouts" },
  };

  const ICON_OK =
    '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M3 8.5l3.2 3.2L13 4.8" stroke="currentColor" stroke-width="2" stroke-linecap="square"/></svg>';
  const ICON_BAD =
    '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" stroke-width="2" stroke-linecap="square"/></svg>';
  const ICON_PLAY =
    '<svg width="11" height="11" viewBox="0 0 12 12" fill="currentColor" aria-hidden="true"><polygon points="2,1 11,6 2,11"/></svg>';
  const ICON_PAUSE =
    '<svg width="11" height="11" viewBox="0 0 12 12" fill="currentColor" aria-hidden="true"><rect x="2" y="1" width="3" height="10"/><rect x="7" y="1" width="3" height="10"/></svg>';

  let examples = [];
  let historyRows = [];
  let showAllHistory = false;
  let selectedHistoryId = null;
  let lastParsedText = "";
  let currentLocked = null;
  let isRunning = false;
  let activeAudio = null;
  let activeResetFn = null;

  function fmtTime(sec) {
    if (!Number.isFinite(sec) || sec < 0) return "0:00";
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60);
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  function stopCurrentAudio(exceptAudio) {
    if (activeAudio && activeAudio !== exceptAudio) {
      activeAudio.pause();
      if (activeResetFn) activeResetFn();
      activeAudio = null;
      activeResetFn = null;
    }
  }

  function setError(msg) {
    const el = $("#form-error");
    if (!msg) {
      el.hidden = true;
      el.textContent = "";
      return;
    }
    el.textContent = msg;
    el.hidden = false;
  }

  function updateCharCount() {
    const val = $("#text").value;
    $("#char-count").textContent = `${val.length} / 280`;
    const trimmed = val.trim();
    const stale = trimmed.length > 0 && trimmed !== lastParsedText;
    $("#stale-bar").hidden = !stale;
    if (stale) {
      $("#lock-status").textContent = "Will refresh on run";
    } else if (currentLocked) {
      $("#lock-status").textContent = "Locked";
    }
  }

  function setProgress(stepStates, liveMode) {
    const bar = $("#progress-track");
    if (bar) bar.setAttribute("data-live", liveMode ? "true" : "false");
    document.querySelectorAll(".prog-step").forEach((el) => {
      const key = el.getAttribute("data-step");
      el.setAttribute("data-state", stepStates[key] || "idle");
    });
  }

  function renderLockedChips(locked) {
    const list = $("#locked-chips");
    if (!locked || !Array.isArray(locked.items) || !locked.items.length) {
      list.innerHTML = '<li class="empty-note">No details locked yet. Press Run to lock and test automatically.</li>';
      return;
    }
    list.innerHTML = locked.items
      .map((it) => {
        const parts = [`${it.quantity}×`];
        if (it.size) parts.push(it.size);
        parts.push(it.item);
        const chips = [];
        if (it.milk) chips.push(`<span class="chip">${esc(it.milk)} milk</span>`);
        for (const m of it.modifiers || []) chips.push(`<span class="chip">${esc(m)}</span>`);
        for (const n of it.negations || []) chips.push(`<span class="chip chip-neg">${esc(n)}</span>`);
        return `<li class="locked-item"><span class="locked-main">${esc(parts.join(" "))}</span>${chips.join("")}</li>`;
      })
      .join("");
  }

  function applyExample(ex) {
    if (!ex) return;
    setError("");
    $("#text").value = ex.text;
    $("#voice").value = ex.voice;
    currentLocked = ex.locked;
    lastParsedText = ex.text.trim();
    $("#locked").value = JSON.stringify(ex.locked, null, 2);
    renderLockedChips(ex.locked);
    $("#lock-status").textContent = "Locked";
    updateCharCount();

    const idx = examples.findIndex((e) => e.id === ex.id);
    if (idx >= 0) $("#ex").value = String(idx);
    document.querySelectorAll(".sample-btn").forEach((btn) => {
      btn.setAttribute("aria-pressed", btn.getAttribute("data-sample") === ex.id ? "true" : "false");
    });
  }

  function diffLine(d) {
    const e = esc(d.expected);
    const g = esc(d.got);
    switch (d.kind) {
      case "mismatch":
        return `${esc(d.field)}: wanted <strong>${e}</strong>, got <strong>${g || "nothing"}</strong>`;
      case "negation_flip":
        return `<span class="flip-tag">Flipped:</span> “${e}” came through as “${g}”`;
      case "negation_omitted":
        return `Negation lost: “${e}”`;
      case "modifier_missing":
        return `Modifier lost: “${e}”`;
      case "value_changed":
        return `“${e}” became “${g}”`;
      case "item_missing":
        return `Item lost: ${e}`;
      default:
        return `Added, never ordered: “${g}”`;
    }
  }

  function renderDiffs(ds) {
    if (!ds || !ds.length) return "";
    return `<ul class="diff-list">${ds.map((d) => `<li>${diffLine(d)}</li>`).join("")}</ul>`;
  }

  function renderAudioMarkup(relPath, label) {
    if (!relPath) return "";
    return `
      <div class="audio-player" data-src="/data/${esc(relPath)}">
        <button type="button" class="audio-play-btn" aria-label="Play ${esc(label || "audio")}">${ICON_PLAY}<span>Play</span></button>
        <div class="audio-track" role="slider" tabindex="0" aria-label="Seek ${esc(label || "audio")}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">
          <div class="audio-rail"><div class="audio-fill"></div></div>
        </div>
        <span class="audio-time">0:00 / --:--</span>
        <audio preload="metadata" src="/data/${esc(relPath)}"></audio>
      </div>`;
  }

  function wireAudioPlayers(root) {
    root.querySelectorAll(".audio-player").forEach((wrap) => {
      if (wrap.dataset.wired === "1") return;
      wrap.dataset.wired = "1";
      const audio = wrap.querySelector("audio");
      const btn = wrap.querySelector(".audio-play-btn");
      const track = wrap.querySelector(".audio-track");
      const fill = wrap.querySelector(".audio-fill");
      const timeEl = wrap.querySelector(".audio-time");

      const updateUi = () => {
        const dur = audio.duration;
        const cur = audio.currentTime || 0;
        const pct = Number.isFinite(dur) && dur > 0 ? Math.min(1, cur / dur) : 0;
        fill.style.transform = `scaleX(${pct})`;
        track.setAttribute("aria-valuenow", String(Math.round(pct * 100)));
        timeEl.textContent = `${fmtTime(cur)} / ${Number.isFinite(dur) ? fmtTime(dur) : "--:--"}`;
      };

      const setPlayingState = (playing) => {
        btn.innerHTML = playing ? `${ICON_PAUSE}<span>Pause</span>` : `${ICON_PLAY}<span>Play</span>`;
      };

      audio.addEventListener("loadedmetadata", updateUi);
      audio.addEventListener("timeupdate", updateUi);
      audio.addEventListener("ended", () => {
        setPlayingState(false);
        updateUi();
        if (activeAudio === audio) {
          activeAudio = null;
          activeResetFn = null;
        }
      });

      btn.onclick = () => {
        if (audio.paused) {
          stopCurrentAudio(audio);
          audio.play().catch(() => {});
          setPlayingState(true);
          activeAudio = audio;
          activeResetFn = () => setPlayingState(false);
        } else {
          audio.pause();
          setPlayingState(false);
          if (activeAudio === audio) {
            activeAudio = null;
            activeResetFn = null;
          }
        }
      };

      track.onclick = (e) => {
        if (!Number.isFinite(audio.duration) || audio.duration <= 0) return;
        const rect = track.getBoundingClientRect();
        const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
        audio.currentTime = ratio * audio.duration;
        updateUi();
      };

      track.onkeydown = (e) => {
        if (!Number.isFinite(audio.duration) || audio.duration <= 0) return;
        if (e.key === "ArrowRight") {
          audio.currentTime = Math.min(audio.duration, audio.currentTime + 2);
          updateUi();
        } else if (e.key === "ArrowLeft") {
          audio.currentTime = Math.max(0, audio.currentTime - 2);
          updateUi();
        }
      };

      if (audio.readyState >= 1) updateUi();
    });
  }

  function wireHeroSpotlightAudio(record) {
    const origSrc = record?.check?.original?.cafe?.audio;
    const rewSrc = record?.check?.rewrite?.cafe?.audio;
    const pairs = [
      { btn: $("#hero-play-orig"), src: origSrc, idle: "Play original" },
      { btn: $("#hero-play-rew"), src: rewSrc, idle: "Play rewrite" },
    ];
    pairs.forEach(({ btn, src, idle }) => {
      if (!btn || !src) return;
      btn.disabled = false;
      const audio = new Audio(`/data/${src}`);
      audio.preload = "metadata";
      const reset = () => {
        btn.setAttribute("aria-pressed", "false");
        btn.innerHTML = `${ICON_PLAY}<span>${idle}</span>`;
      };
      audio.addEventListener("ended", () => {
        reset();
        if (activeAudio === audio) {
          activeAudio = null;
          activeResetFn = null;
        }
      });
      btn.onclick = () => {
        if (audio.paused) {
          stopCurrentAudio(audio);
          audio.currentTime = 0;
          audio.play().catch(() => {});
          btn.setAttribute("aria-pressed", "true");
          btn.innerHTML = `${ICON_PAUSE}<span>Playing…</span>`;
          activeAudio = audio;
          activeResetFn = reset;
        } else {
          audio.pause();
          reset();
          if (activeAudio === audio) {
            activeAudio = null;
            activeResetFn = null;
          }
        }
      };
    });
  }

  function plainVerdict(origCount, rewCount) {
    if (rewCount === 2 && origCount === 0) return "Rewrite survived both noisy lines. Original missed both.";
    if (rewCount === 2 && origCount === 1) return "Rewrite survived both noisy lines. Original survived one.";
    if (rewCount === 2 && origCount === 2) return "Both original and rewrite survived both noisy lines.";
    if (rewCount > origCount) return `Rewrite survived ${rewCount} of 2 lines. Original survived ${origCount}.`;
    return `Original survived ${origCount} of 2 lines. Rewrite survived ${rewCount}.`;
  }

  function renderComparison(record, contextLabel) {
    stopCurrentAudio(null);
    const c = record.check || { original: {}, rewrite: {} };
    const origCount = Object.keys(COND).filter((k) => c.original?.[k]?.exact).length;
    const rewCount = Object.keys(COND).filter((k) => c.rewrite?.[k]?.exact).length;
    const timingParts = [];
    if (record.voice) timingParts.push(`Voice: ${record.voice}`);
    if (record.first_result_s != null) timingParts.push(`First verified rewrite: ${Number(record.first_result_s).toFixed(1)}s`);
    if (record.attempts != null) timingParts.push(`${record.attempts} ${record.attempts === 1 ? "try" : "tries"}`);

    const noiseHtml = Object.keys(COND)
      .map((k) => {
        const meta = COND[k];
        const o = c.original?.[k];
        const r = c.rewrite?.[k];
        const oCls = o ? (o.exact ? "is-ok" : "is-bad") : "";
        const rCls = r ? (r.exact ? "is-ok" : "is-bad") : "";
        const oBadge = o
          ? `<span class="status-badge ${o.exact ? "status-ok" : "status-bad"}">${o.exact ? ICON_OK + " Exact" : ICON_BAD + " Wrong"}</span>`
          : "";
        const rBadge = r
          ? `<span class="status-badge ${r.exact ? "status-ok" : "status-bad"}">${r.exact ? ICON_OK + " Exact" : ICON_BAD + " Wrong"}</span>`
          : '<span class="step-hint">No rewrite</span>';
        return `
          <div class="noise-row">
            <h4 class="noise-name">${esc(meta.label)}<span class="noise-desc">${esc(meta.desc)}</span></h4>
            <div class="compare-pair">
              <div class="compare-col ${oCls}">
                <div class="col-top"><span class="col-who">Original wording</span>${oBadge}</div>
                <p class="transcript">${esc(o?.transcript) || "(nothing transcribed)"}</p>
                ${o?.exact ? '<p class="exact-caption">All locked order fields matched.</p>' : renderDiffs(o?.diffs)}
                ${renderAudioMarkup(o?.audio, `original ${meta.label}`)}
              </div>
              <div class="compare-col ${rCls}">
                <div class="col-top"><span class="col-who">Bad Line rewrite</span>${rBadge}</div>
                <p class="transcript">${esc(r?.transcript) || "(no rewrite transcript)"}</p>
                ${r?.exact ? '<p class="exact-caption">All locked order fields matched.</p>' : renderDiffs(r?.diffs)}
                ${renderAudioMarkup(r?.audio, `rewrite ${meta.label}`)}
              </div>
            </div>
          </div>`;
      })
      .join("");

    const rewriteHtml = record.script
      ? `
        <div class="rewrite-box">
          <div class="rewrite-head">
            <p class="rewrite-title">Winning noise-hardened script</p>
            <button type="button" class="pill-btn pill-btn-soft" id="copy-rewrite">Copy script</button>
          </div>
          <p class="rewrite-text">${esc(record.script)}</p>
        </div>`
      : "";

    const currentFormText = ($("#text")?.value || "").trim();
    const orderLineHtml =
      record.text && record.text.trim() !== currentFormText
        ? `<p class="stage-order-line"><strong>Order:</strong> ${esc(record.text)}</p>`
        : "";

    const summaryEl = $("#stage-summary");
    summaryEl.innerHTML = `
      <div class="stage-top">
        <p class="stage-context">${esc(contextLabel)}</p>
        <h3 class="verdict-heading">${esc(plainVerdict(origCount, rewCount))}</h3>
        <p class="verdict-sub">${esc(timingParts.join(", "))}</p>
        ${orderLineHtml}
      </div>
      <div class="noise-list">${noiseHtml}</div>`;

    const scriptEl = $("#stage-script");
    if (scriptEl) scriptEl.innerHTML = rewriteHtml;

    wireAudioPlayers(summaryEl);

    const copyBtn = $("#copy-rewrite");
    if (copyBtn && record.script) {
      copyBtn.onclick = async () => {
        try {
          await navigator.clipboard.writeText(record.script);
          copyBtn.textContent = "Copied";
          setTimeout(() => {
            copyBtn.textContent = "Copy script";
          }, 1800);
        } catch {
          copyBtn.textContent = "Select text to copy";
        }
      };
    }
  }

  function renderProbeTable(ps) {
    if (!ps || !ps.length) return "";
    return (
      '<div class="table-wrap"><table class="data-table"><thead><tr><th>Noise</th><th>Result</th><th>Deepgram heard</th><th>Audio</th></tr></thead><tbody>' +
      ps
        .map((p) => {
          const name = COND[p.condition]?.label || p.condition;
          const badge = p.exact
            ? `<span class="status-badge status-ok">${ICON_OK} Exact</span>`
            : `<span class="status-badge status-bad">${ICON_BAD} Wrong</span>`;
          return `<tr>
            <td>${esc(name)}<div class="ev-time">Probe ${p.probe + 1}</div></td>
            <td>${badge}</td>
            <td class="mono-cell">${esc(p.transcript) || "(nothing)"}${renderDiffs(p.diffs)}</td>
            <td>${renderAudioMarkup(p.audio, `${name} probe ${p.probe + 1}`)}</td>
          </tr>`;
        })
        .join("") +
      "</tbody></table></div>"
    );
  }

  function renderTraceEvent(ev) {
    const t = ev.t != null ? `<span class="ev-time">+${ev.t.toFixed(1)}s</span>` : "";
    switch (ev.stage) {
      case "tts_original":
        return `<div class="ev"><div class="ev-head"><span>Speaking original order</span>${t}</div><div class="ev-time">Voice: ${esc(ev.voice)}</div></div>`;
      case "original_audio":
        return `<div class="ev"><div class="ev-head"><span>Original clean audio</span>${t}</div>${renderAudioMarkup(ev.audio, "original clean")}</div>`;
      case "original_probe":
        return `<div class="ev"><div class="ev-head"><span>Original wording under probe noise (${ev.probes_exact}/${ev.probes.length} exact)</span>${t}</div>${renderProbeTable(ev.probes)}</div>`;
      case "rewrite_rejected":
        return `<div class="ev"><div class="ev-head"><span>Try ${ev.attempt}${ev.candidate != null ? " draft " + "ABC"[ev.candidate] : ""} rejected before audio</span>${t}</div><div class="ev-script">${esc(ev.script)}</div><ul class="diff-list">${ev.guard.map((g) => `<li>${esc(g)}</li>`).join("")}</ul></div>`;
      case "attempt":
        return `<div class="ev"><div class="ev-head"><span>Try ${ev.attempt} (${ev.probes_exact}/${ev.probes_total} probes exact, ${ev.duration_s.toFixed(1)}s speech)</span>${t}</div><div class="ev-script">${esc(ev.script)}</div>${renderAudioMarkup(ev.audio, `try ${ev.attempt} clean`)}${renderProbeTable(ev.probes)}</div>`;
      case "done":
        return `<div class="ev"><div class="ev-head"><span>${ev.accepted ? "Accepted rewrite" : "Retry cap reached, keeping best try"}</span>${t}</div><div class="ev-time">Chosen try ${ev.chosen ?? "none"}, first verified result at ${ev.first_result_s ?? "?"}s</div></div>`;
      case "final_check":
        return `<div class="ev"><div class="ev-head"><span>Final check complete on fresh unseen noise</span>${t}</div><div class="ev-time">Summary updated at the top of the comparison panel.</div></div>`;
      case "error":
        return `<div class="ev"><div class="ev-head is-error-head"><span>Run failed</span>${t}</div><p class="transcript">${esc(ev.error)}</p></div>`;
      default:
        return "";
    }
  }

  async function api(path, body) {
    const r = await fetch(
      path,
      body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}
    );
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || `Request failed (${r.status})`);
    return j;
  }

  function selectHistoryRow(row, shouldScroll) {
    selectedHistoryId = row.id;
    const dt = new Date(row.ts * 1000).toISOString().slice(0, 16).replace("T", " ") + " UTC";
    setProgress({ lock: "done", orig: "done", rewrite: "done", final: "done" }, false);
    renderComparison(row, `Completed run from ${dt}. Press Play to hear both lines.`);
    renderHistoryList();
    if (shouldScroll) {
      $("#stage").scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  function renderHistoryList() {
    if (!historyRows.length) {
      $("#hist").innerHTML = '<p class="empty-note">No completed runs yet.</p>';
      return;
    }
    const countExact = (obj) => Object.values(obj || {}).filter((v) => v && v.exact).length;
    const shown = showAllHistory ? historyRows : historyRows.slice(0, 4);
    const moreBtn =
      historyRows.length > 4
        ? `<div class="hist-more-wrap"><button type="button" class="pill-btn pill-btn-soft" id="hist-toggle">${
            showAllHistory ? "Show fewer runs" : `Show all ${historyRows.length} runs`
          }</button></div>`
        : "";
    $("#hist").innerHTML =
      '<div class="hist-list">' +
      shown
        .map((x, idx) => {
          const dt = new Date(x.ts * 1000).toISOString().slice(0, 16).replace("T", " ") + " UTC";
          const o = countExact(x.check?.original);
          const r = countExact(x.check?.rewrite);
          const cur = x.id === selectedHistoryId ? ' aria-current="true"' : "";
          return `
            <button type="button" class="hist-btn" data-hist-idx="${idx}"${cur}>
              <span>
                <span class="hist-order">${esc(x.text)}</span>
                <span class="hist-meta">
                  <span>Voice: ${esc(x.voice)}</span>
                  <span>${esc(dt)}</span>
                  <span>${x.attempts} ${x.attempts === 1 ? "try" : "tries"}</span>
                </span>
              </span>
              <span class="hist-scores">
                <span class="score-orig">Original ${o}/2</span>
                <span class="score-rew">Rewrite ${r}/2</span>
                <span class="score-action">${x.id === selectedHistoryId ? "Loaded" : "Listen"}</span>
              </span>
            </button>`;
        })
        .join("") +
      "</div>" +
      moreBtn;

    $("#hist")
      .querySelectorAll(".hist-btn")
      .forEach((btn) => {
        btn.onclick = () => {
          const row = historyRows[Number(btn.getAttribute("data-hist-idx"))];
          if (row) selectHistoryRow(row, true);
        };
      });

    const toggleBtn = $("#hist-toggle");
    if (toggleBtn) {
      toggleBtn.onclick = () => {
        showAllHistory = !showAllHistory;
        renderHistoryList();
      };
    }
  }

  async function loadSide(autoShowLatest) {
    const [h, s] = await Promise.all([api("/api/history"), api("/api/stats")]);
    historyRows = Array.isArray(h) ? h : [];

    const flipRow =
      historyRows.find((r) =>
        Object.values(r.check?.original || {}).some((c) => c && c.neg_flips > 0)
      ) || historyRows[0];

    if (flipRow) wireHeroSpotlightAudio(flipRow);

    if (autoShowLatest && flipRow && !isRunning) {
      selectHistoryRow(flipRow, false);
    } else {
      renderHistoryList();
    }

    const v = Object.entries(s.voices || {});
    $("#stats").innerHTML = v.length
      ? '<div class="table-wrap"><table class="data-table"><thead><tr><th>Voice</th><th>Runs</th><th>Original</th><th>Rewrite</th><th>Flips</th><th>Loses most</th></tr></thead><tbody>' +
        v
          .map(([k, x]) => {
            const top = Object.entries(x.original_failed_fields || {})
              .sort((a, b) => b[1] - a[1])
              .slice(0, 2)
              .map((e) => `${e[0]} ×${e[1]}`)
              .join(", ");
            return `<tr>
              <td><strong>${esc(k)}</strong></td>
              <td class="mono-cell">${x.runs}</td>
              <td class="mono-cell">${x.original_exact}/${x.checks}</td>
              <td class="mono-cell"><strong>${x.rewrite_exact}/${x.checks}</strong></td>
              <td class="mono-cell">${x.original_flips} to ${x.rewrite_flips}</td>
              <td>${esc(top) || "none"}</td>
            </tr>`;
          })
          .join("") +
        "</tbody></table></div>"
      : '<p class="empty-note">Builds up as orders run.</p>';
  }

  async function ensureLocked() {
    const text = $("#text").value.trim();
    if (!text) throw new Error("Type a cafe order first, or pick one of the samples above.");

    if (text === lastParsedText && $("#locked").value.trim()) {
      try {
        const parsed = JSON.parse($("#locked").value);
        currentLocked = parsed;
        renderLockedChips(parsed);
        return parsed;
      } catch {
        throw new Error("The custom JSON in Edit locked fields has a syntax error. Fix it or click Refresh now.");
      }
    }

    $("#lock-status").textContent = "Locking details…";
    const j = await api("/api/parse", { text });
    currentLocked = j.locked;
    lastParsedText = text;
    $("#locked").value = JSON.stringify(j.locked, null, 2);
    renderLockedChips(j.locked);
    $("#lock-status").textContent = "Locked";
    updateCharCount();
    return j.locked;
  }

  async function handleRun() {
    if (isRunning) return;
    setError("");
    stopCurrentAudio(null);
    isRunning = true;
    selectedHistoryId = null;
    $("#run").disabled = true;
    $("#parse").disabled = true;
    $("#run-label").textContent = "Locking order details…";
    setProgress({ lock: "active", orig: "idle", rewrite: "idle", final: "idle" }, true);

    try {
      const locked = await ensureLocked();
      const text = $("#text").value.trim();
      const voice = $("#voice").value;

      setProgress({ lock: "done", orig: "active", rewrite: "idle", final: "idle" }, true);
      $("#run-label").textContent = "Running on Fly Sprite…";
      $("#log").innerHTML = "";
      $("#trace-drawer").open = true;
      $("#stage-summary").innerHTML = `
        <div class="stage-top">
          <p class="stage-context">Live run in progress on Fly Sprite</p>
          <h3 class="verdict-heading">Testing original order in noise…</h3>
          <p class="verdict-sub">Voice: ${esc(voice)}. Usually finishes in 10 to 18 seconds.</p>
        </div>`;

      const { job } = await api("/api/run", { text, voice, locked });
      let next = 0;
      let done = false;
      let attemptsCount = 0;
      let firstResultS = null;
      let finalRecord = null;

      while (!done) {
        await new Promise((r) => setTimeout(r, 700));
        const j = await api(`/api/job/${job}?since=${next}`);
        next = j.next;
        done = j.done;
        for (const ev of j.events) {
          const html = renderTraceEvent(ev);
          if (html) {
            $("#log").insertAdjacentHTML("beforeend", html);
            wireAudioPlayers($("#log"));
          }

          if (ev.stage === "original_probe") {
            setProgress({ lock: "done", orig: "done", rewrite: "active", final: "idle" }, true);
            $("#run-label").textContent = "Rewriting for noise…";
            const heading = $("#stage-summary .verdict-heading");
            if (heading) heading.textContent = "Original probed. Rewriting and testing candidates…";
          } else if (ev.stage === "attempt") {
            attemptsCount = Math.max(attemptsCount, ev.attempt || 0);
            setProgress({ lock: "done", orig: "done", rewrite: "active", final: "idle" }, true);
          } else if (ev.stage === "done") {
            firstResultS = ev.first_result_s;
            setProgress({ lock: "done", orig: "done", rewrite: "done", final: "active" }, true);
            $("#run-label").textContent = "Checking on fresh unseen noise…";
            const heading = $("#stage-summary .verdict-heading");
            if (heading) heading.textContent = "Running final check on fresh noise seeds…";
          } else if (ev.stage === "final_check") {
            setProgress({ lock: "done", orig: "done", rewrite: "done", final: "done" }, false);
            finalRecord = {
              id: job,
              text,
              voice,
              script: ev.script,
              accepted: ev.accepted,
              attempts: attemptsCount || 1,
              first_result_s: firstResultS,
              check: ev.check,
            };
            renderComparison(finalRecord, "Just completed on Fly Sprite. Press Play to hear both lines.");
          } else if (ev.stage === "error") {
            setProgress({ lock: "done", orig: "error", rewrite: "idle", final: "idle" }, true);
            setError(ev.error || "Run failed on the server. Try again in a moment.");
          }
        }
      }
      await loadSide(!finalRecord);
    } catch (e) {
      setError(e.message || "Could not run that order right now.");
      setProgress({ lock: "error", orig: "idle", rewrite: "idle", final: "idle" }, true);
    } finally {
      isRunning = false;
      $("#run").disabled = false;
      $("#parse").disabled = false;
      $("#run-label").textContent = "Test and fix order";
    }
  }

  async function init() {
    $("#text").addEventListener("input", updateCharCount);
    $("#locked").addEventListener("input", () => {
      try {
        const parsed = JSON.parse($("#locked").value);
        currentLocked = parsed;
        renderLockedChips(parsed);
        setError("");
      } catch {
        // Ignore while user is mid-edit inside advanced JSON box
      }
    });

    $("#parse").onclick = async () => {
      setError("");
      $("#parse").disabled = true;
      try {
        lastParsedText = "";
        await ensureLocked();
      } catch (e) {
        setError(e.message);
      } finally {
        $("#parse").disabled = false;
      }
    };

    $("#run").onclick = handleRun;

    try {
      examples = await api("/api/examples");
      $("#ex").innerHTML =
        '<option value="">Type your own order</option>' +
        examples
          .map((e, i) => `<option value="${i}">${esc(e.id)}: ${esc(e.text.slice(0, 54))}${e.text.length > 54 ? "…" : ""}</option>`)
          .join("");

      $("#ex").onchange = () => {
        const val = $("#ex").value;
        if (val === "") {
          document.querySelectorAll(".sample-btn").forEach((b) => b.setAttribute("aria-pressed", "false"));
          return;
        }
        applyExample(examples[Number(val)]);
      };

      document.querySelectorAll(".sample-btn").forEach((btn) => {
        btn.onclick = () => {
          const id = btn.getAttribute("data-sample");
          const ex = examples.find((e) => e.id === id);
          if (ex) applyExample(ex);
        };
      });

      const defaultEx = examples.find((e) => e.id === "t08") || examples[0];
      if (defaultEx) applyExample(defaultEx);
    } catch {
      setError("Could not load sample orders. You can still type your own order.");
    }

    try {
      await loadSide(true);
    } catch {
      $("#stage-summary").innerHTML = '<p class="empty-note">Pick a sample on the left and press Run to test live.</p>';
      $("#hist").innerHTML = '<p class="empty-note">Could not load past runs.</p>';
      $("#stats").innerHTML = '<p class="empty-note">Could not load voice stats.</p>';
    }
  }

  init();
})();

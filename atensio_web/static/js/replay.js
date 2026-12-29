/* ============================================================================
 * Atensio - Replay eye tracking
 * ----------------------------------------------------------------------------
 * Memutar ulang rekaman gaze satu sesi dari CSV (format_versi 2):
 *   - kiri : panggung stimulus + titik pandangan (+ jejak) sesuai waktu
 *   - kanan: grafik time series posisi x, posisi y, dan pita AOI per sampel
 * Keduanya sinkron lewat satu jam (video stimulus bila dimuat, selain itu
 * jam internal). Hanya MEMBACA data; tidak mengubah CSV atau riwayat.
 * Dipakai pemeriksa/dokter untuk mengecek kelayakan data sebelum diolah.
 * ========================================================================== */
(function () {
  "use strict";

  var TRAIL_SEC = 0.5;      // panjang jejak titik pandangan
  var HOLD_SEC = 0.2;       // sampel terakhir dianggap "masih berlaku" selama ini
  var GAP_SEC = 0.25;       // jeda antar sampel di atas ini = garis grafik diputus

  var R = {
    data: null, t: 0, playing: false, speed: 1, raf: 0, lastTs: 0,
    videoUrl: null, videoReady: false, videoMirror: false, onBack: null, fix: null,
    chartBase: null, chartGeom: null, dragging: false
  };

  function $(id) { return document.getElementById(id); }
  function num(s) { return s === "" || s == null ? NaN : +s; }
  function cssVar(name, fb) {
    var v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fb;
  }
  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function fmtSec(s) { return (Math.round(s * 10) / 10).toFixed(1); }

  // ---------------------------------------------------------------- parsing
  function parseBox(s) {
    var p = String(s || "").split(";").map(Number);
    return p.length === 4 && p.every(isFinite) ? { x: p[0], y: p[1], w: p[2], h: p[3] } : null;
  }

  function parseCsv(text) {
    var meta = {}, rows = [], header = null;
    String(text).split(/\r?\n/).forEach(function (line) {
      if (!line.trim()) return;
      if (line.charAt(0) === "#") {
        var body = line.replace(/^#\s?/, "");
        var i = body.indexOf(",");
        if (i > 0) meta[body.slice(0, i).trim()] = body.slice(i + 1).trim();
        return;
      }
      var cells = line.split(",");
      if (!header) { header = cells.map(function (c) { return c.trim(); }); return; }
      var o = {};
      header.forEach(function (h, k) { o[h] = cells[k] !== undefined ? cells[k].trim() : ""; });
      rows.push(o);
    });
    if (!header || header.indexOf("stage_x") < 0 || header.indexOf("fase") < 0) {
      throw new Error("Format CSV tidak dikenali. Gunakan CSV hasil export Atensio.");
    }
    var stim = rows.filter(function (r) { return r.fase === "stimulus"; });
    if (!stim.length) throw new Error("CSV tidak berisi sampel fase stimulus.");

    var t0 = num(stim[0].t_ms);
    var samples = stim.map(function (r, k) {
      var vt = num(r.video_time_s);
      var t = isFinite(vt) ? vt : (num(r.t_ms) - t0) / 1000;
      var x = num(r.stage_x), y = num(r.stage_y);
      var ok = r.valid === "1" && isFinite(x) && isFinite(y);
      return { t: isFinite(t) ? t : 0, k: k, valid: ok, x: ok ? x : null, y: ok ? y : null,
               aoi: ok ? (r.aoi || "outside") : "missing" };
    });
    samples.sort(function (a, b) { return a.t - b.t || a.k - b.k; });

    var W = num(meta.panggung_lebar), H = num(meta.panggung_tinggi);
    if (!(W > 0) || !(H > 0)) {   // CSV lama tanpa ukuran panggung: perkirakan dari data
      W = 1280; H = 720;
    }
    var social = parseBox(meta.aoi_sosial_xywh) || { x: 0, y: 0, w: Math.round(W / 2), h: H };
    var geometric = parseBox(meta.aoi_geometris_xywh) || { x: social.w, y: 0, w: W - social.w, h: H };

    var st = { total: samples.length, valid: 0, social: 0, geometric: 0, outside: 0 };
    samples.forEach(function (s) {
      if (!s.valid) return;
      st.valid++;
      if (s.aoi === "social") st.social++;
      else if (s.aoi === "geometric") st.geometric++;
      else st.outside++;
    });

    // Awal stimulus di jam t_ms (untuk sinkron video webcam). CSV lama: sampel stimulus pertama.
    var stimStart = num(meta.stimulus_mulai_ms);
    return {
      meta: meta, samples: samples, W: W, H: H, social: social, geometric: geometric,
      stimStartMs: isFinite(stimStart) ? stimStart : t0,
      duration: Math.max(samples[samples.length - 1].t, 0.1), stats: st
    };
  }

  // ---------------------------------------------------------------- lookup
  // Indeks sampel terakhir dengan t <= time (binary search), -1 bila belum ada.
  function indexAt(time) {
    var s = R.data.samples, lo = 0, hi = s.length - 1, ans = -1;
    while (lo <= hi) {
      var mid = (lo + hi) >> 1;
      if (s[mid].t <= time) { ans = mid; lo = mid + 1; } else hi = mid - 1;
    }
    return ans;
  }
  function gazeAt(time) {
    var i = indexAt(time);
    if (i < 0) return null;
    var s = R.data.samples[i];
    if (time - s.t > HOLD_SEC || !s.valid) return null;
    return s;
  }
  function trailAt(time) {
    var out = [], s = R.data.samples, i = indexAt(time);
    for (var j = i; j >= 0 && s[j].t > time - TRAIL_SEC; j--) if (s[j].valid) out.push(s[j]);
    return out.reverse();
  }

  function colors() {
    return {
      social: cssVar("--sage-deep", "#8fa58a"),
      geometric: cssVar("--accent", "#7d9bc0"),
      outside: cssVar("--warm", "#d7a579"),
      missing: cssVar("--border-strong", "#d8e1e9"),
      fg: cssVar("--fg", "#37434f"),
      muted: cssVar("--fg-muted", "#6c7a87"),
      faint: cssVar("--fg-faint", "#9aa7b3"),
      panel: cssVar("--surface-2", "#f1f4f7"),
      border: cssVar("--border", "#e7edf2"),
      crit: cssVar("--crit", "#cf8585")
    };
  }

  function fitCanvas(canvas, cssW, cssH) {
    var dpr = window.devicePixelRatio || 1;
    canvas.style.width = cssW + "px";
    canvas.style.height = cssH + "px";
    var w = Math.round(cssW * dpr), h = Math.round(cssH * dpr);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    var ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return ctx;
  }

  // ---------------------------------------------------------------- stage
  function drawStage() {
    var d = R.data, wrap = $("rpStage"), canvas = $("rpStageCanvas");
    var cw = wrap.clientWidth, ch = Math.round(cw * d.H / d.W);
    wrap.style.height = ch + "px";
    var ctx = fitCanvas(canvas, cw, ch), k = cw / d.W, c = colors();
    ctx.clearRect(0, 0, cw, ch);

    var hasVideo = R.videoReady;
    if (!hasVideo) {
      // Tanpa video stimulus: tampilkan dua AOI sebagai bidang berwarna.
      ctx.fillStyle = "#fffaf0";
      ctx.fillRect(0, 0, cw, ch);
      [["social", "Sosial"], ["geometric", "Geometris"]].forEach(function (a) {
        var b = d[a[0]];
        ctx.globalAlpha = 0.16;
        ctx.fillStyle = c[a[0]];
        ctx.fillRect(b.x * k, b.y * k, b.w * k, b.h * k);
        ctx.globalAlpha = 0.6;
        ctx.fillStyle = c.muted;
        ctx.font = "600 " + Math.max(12, Math.round(cw / 34)) + "px Poppins, system-ui, sans-serif";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText("AOI " + a[1], (b.x + b.w / 2) * k, (b.y + b.h / 2) * k);
      });
      ctx.globalAlpha = 1;
    }
    if ($("rpAoi").checked) {
      ctx.setLineDash([7, 6]);
      ctx.strokeStyle = "rgba(55,67,79,.45)";
      ctx.lineWidth = 1.5;
      [d.social, d.geometric].forEach(function (b) { ctx.strokeRect(b.x * k + 0.75, b.y * k + 0.75, b.w * k - 1.5, b.h * k - 1.5); });
      ctx.setLineDash([]);
    }

    if ($("rpTrail").checked) {
      var tr = trailAt(R.t);
      if (tr.length > 1) {
        ctx.strokeStyle = "rgba(55,67,79,.35)";
        ctx.lineWidth = 2;
        ctx.beginPath();
        tr.forEach(function (s, i) { if (i) ctx.lineTo(s.x * k, s.y * k); else ctx.moveTo(s.x * k, s.y * k); });
        ctx.stroke();
      }
      tr.forEach(function (s) {
        ctx.globalAlpha = Math.max(0.12, 0.7 * (1 - (R.t - s.t) / TRAIL_SEC));
        ctx.fillStyle = c[s.aoi] || c.outside;
        ctx.beginPath(); ctx.arc(s.x * k, s.y * k, 4, 0, 2 * Math.PI); ctx.fill();
      });
      ctx.globalAlpha = 1;
    }

    if (showFix()) {
      // Fiksasi I-DT dari layanan scoring: yang sedang berlangsung (cincin tebal +
      // label) dan yang baru lewat (cincin tipis, memudar dalam 1,5 dtk).
      R.fix.forEach(function (f, i) {
        var active = R.t >= f.t0 && R.t <= f.t1;
        var recent = !active && R.t > f.t1 && R.t - f.t1 < 1.5;
        if (!active && !recent) return;
        var rad = 12 + Math.min(30, f.dur * 40);
        ctx.globalAlpha = active ? 0.95 : Math.max(0.1, 0.5 * (1 - (R.t - f.t1) / 1.5));
        ctx.strokeStyle = c[f.aoi] || c.outside;
        ctx.lineWidth = active ? 4 : 2;
        ctx.beginPath(); ctx.arc(f.x * k, f.y * k, rad, 0, 2 * Math.PI); ctx.stroke();
        if (active) {
          var txt = "fiksasi #" + (i + 1) + " · " + Math.round(f.dur * 1000) + " ms";
          ctx.font = "600 12px Poppins, system-ui, sans-serif";
          ctx.textAlign = "left"; ctx.textBaseline = "middle";
          var tw = ctx.measureText(txt).width + 12, lx = Math.min(f.x * k + rad + 6, cw - tw - 4), ly = Math.max(14, f.y * k - rad);
          ctx.fillStyle = "rgba(255,255,255,.92)"; ctx.fillRect(lx, ly - 10, tw, 20);
          ctx.fillStyle = c.fg; ctx.fillText(txt, lx + 6, ly);
        }
      });
      ctx.globalAlpha = 1;
    }

    var g = gazeAt(R.t);
    if (g) {
      ctx.fillStyle = c[g.aoi] || c.outside;
      ctx.strokeStyle = "#fff";
      ctx.lineWidth = 2.5;
      ctx.beginPath(); ctx.arc(g.x * k, g.y * k, 10, 0, 2 * Math.PI); ctx.fill(); ctx.stroke();
    } else if (R.t > 0 || R.playing) {
      var label = "data gaze tidak ada (wajah/prediksi hilang)";
      ctx.font = "600 13px Poppins, system-ui, sans-serif";
      var w = ctx.measureText(label).width + 20;
      ctx.fillStyle = "rgba(0,0,0,.6)";
      ctx.fillRect(cw / 2 - w / 2, 12, w, 26);
      ctx.fillStyle = "#f2c38b";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(label, cw / 2, 25);
    }
  }

  // ---------------------------------------------------------------- chart
  // Bagian statis (garis, pita AOI, sumbu) digambar sekali ke kanvas cadangan;
  // tiap frame cukup menyalin lalu menggambar garis posisi waktu.
  function buildChart() {
    var d = R.data, wrap = $("rpChartWrap"), c = colors();
    var cw = wrap.clientWidth, ch = wrap.clientHeight || 340;
    var dpr = window.devicePixelRatio || 1;
    var base = document.createElement("canvas");
    base.width = Math.round(cw * dpr); base.height = Math.round(ch * dpr);
    var ctx = base.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    var L = 52, Rm = 12, T = 22, B = 28, gap = 26, band = 16;
    var plotW = cw - L - Rm;
    var panelH = Math.max(60, (ch - T - B - gap * 2 - band) / 2);
    var px = { top: T, h: panelH };
    var py = { top: T + panelH + gap, h: panelH };
    var pb = { top: py.top + panelH + gap, h: band };
    var geom = { L: L, plotW: plotW, px: px, py: py, pb: pb, cw: cw, ch: ch };
    function tx(t) { return L + (t / d.duration) * plotW; }

    ctx.font = "500 11px Poppins, system-ui, sans-serif";
    ctx.textBaseline = "middle";

    // Panel x: nilai besar di atas; batas AOI sebagai garis putus-putus.
    function panel(p, title, maxV, invert, boundary) {
      function vy(v) { var f = Math.min(Math.max(v / maxV, 0), 1); return invert ? p.top + f * p.h : p.top + (1 - f) * p.h; }
      ctx.fillStyle = c.panel;
      ctx.fillRect(L, p.top, plotW, p.h);
      if (boundary != null) {
        var by = vy(boundary);
        ctx.globalAlpha = 0.12;
        ctx.fillStyle = c.geometric; ctx.fillRect(L, p.top, plotW, by - p.top);
        ctx.fillStyle = c.social; ctx.fillRect(L, by, plotW, p.top + p.h - by);
        ctx.globalAlpha = 1;
        ctx.setLineDash([5, 4]);
        ctx.strokeStyle = c.muted; ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(L, by); ctx.lineTo(L + plotW, by); ctx.stroke();
        ctx.setLineDash([]);
      }
      ctx.fillStyle = c.fg; ctx.textAlign = "left";
      ctx.font = "600 12px Poppins, system-ui, sans-serif";
      ctx.fillText(title, L, p.top - 10);
      ctx.font = "500 11px Poppins, system-ui, sans-serif";
      ctx.fillStyle = c.faint; ctx.textAlign = "right";
      ctx.fillText(invert ? "0" : String(Math.round(maxV)), L - 6, p.top + 6);
      ctx.fillText(invert ? String(Math.round(maxV)) : "0", L - 6, p.top + p.h - 6);

      // Garis data; diputus saat sampel tidak valid atau ada jeda panjang.
      ctx.strokeStyle = c.fg; ctx.lineWidth = 1.2; ctx.globalAlpha = 0.85;
      ctx.beginPath();
      var pen = false, prevT = null;
      d.samples.forEach(function (s) {
        if (!s.valid || (prevT != null && s.t - prevT > GAP_SEC)) pen = false;
        if (s.valid) {
          var X = tx(s.t), Y = vy(p === px ? s.x : s.y);
          if (pen) ctx.lineTo(X, Y); else ctx.moveTo(X, Y);
          pen = true;
        }
        prevT = s.t;
      });
      ctx.stroke();
      ctx.globalAlpha = 1;
      if (showFix()) {   // fiksasi: segmen tebal di posisi pusatnya
        ctx.lineWidth = 4; ctx.lineCap = "butt"; ctx.globalAlpha = 0.8;
        R.fix.forEach(function (f) {
          var Y = vy(p === px ? f.x : f.y);
          ctx.strokeStyle = c[f.aoi] || c.outside;
          ctx.beginPath(); ctx.moveTo(tx(f.t0), Y); ctx.lineTo(Math.max(tx(f.t1), tx(f.t0) + 2), Y); ctx.stroke();
        });
        ctx.globalAlpha = 1;
      }
      if (boundary != null) {   // label sisi AOI di atas garis data supaya tetap terbaca
        ctx.textAlign = "right";
        [["geometris", p.top + 11], ["sosial", p.top + p.h - 11]].forEach(function (lb) {
          var w = ctx.measureText(lb[0]).width + 10;
          ctx.globalAlpha = 0.9; ctx.fillStyle = c.panel;
          ctx.fillRect(L + plotW - w - 2, lb[1] - 8, w, 16);
          ctx.globalAlpha = 1; ctx.fillStyle = c.muted;
          ctx.fillText(lb[0], L + plotW - 7, lb[1]);
        });
      }
      return vy;
    }
    geom.vx = panel(px, "Posisi horizontal (x, px panggung)", d.W, false, d.social.x + d.social.w);
    geom.vy = panel(py, "Posisi vertikal (y, px panggung; atas = 0)", d.H, true, null);

    // Pita AOI per sampel.
    ctx.fillStyle = c.fg; ctx.textAlign = "left";
    ctx.font = "600 12px Poppins, system-ui, sans-serif";
    ctx.fillText("AOI per sampel", L, pb.top - 9);
    ctx.fillStyle = c.missing;
    ctx.fillRect(L, pb.top, plotW, pb.h);
    d.samples.forEach(function (s, i) {
      var next = d.samples[i + 1];
      var t1 = next && next.t - s.t <= GAP_SEC ? next.t : s.t + 1 / 30;
      ctx.fillStyle = c[s.aoi] || c.missing;
      ctx.fillRect(tx(s.t), pb.top, Math.max(1, tx(t1) - tx(s.t)), pb.h);
    });

    // Sumbu waktu.
    var step = d.duration > 120 ? 20 : d.duration > 40 ? 10 : 5;
    ctx.font = "500 11px Poppins, system-ui, sans-serif";
    ctx.fillStyle = c.faint; ctx.textAlign = "center"; ctx.textBaseline = "top";
    for (var s = 0; s <= d.duration + 0.001; s += step) {
      var X = tx(s);
      ctx.strokeStyle = c.border; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(X, px.top); ctx.lineTo(X, pb.top + pb.h + 3); ctx.stroke();
      ctx.fillText(s + " s", X, pb.top + pb.h + 7);
    }
    R.chartBase = base;
    R.chartGeom = geom;
  }

  function drawChart() {
    var canvas = $("rpChart"), g = R.chartGeom, d = R.data, c = colors();
    if (!R.chartBase) return;
    var ctx = fitCanvas(canvas, g.cw, g.ch);
    ctx.clearRect(0, 0, g.cw, g.ch);
    ctx.drawImage(R.chartBase, 0, 0, g.cw, g.ch);
    var X = g.L + (R.t / d.duration) * g.plotW;
    ctx.strokeStyle = c.crit; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(X, g.px.top - 2); ctx.lineTo(X, g.pb.top + g.pb.h + 2); ctx.stroke();
    var s = gazeAt(R.t);
    if (s) {
      ctx.fillStyle = c.crit; ctx.strokeStyle = "#fff"; ctx.lineWidth = 1.5;
      [[g.vx(s.x)], [g.vy(s.y)]].forEach(function (p) {
        ctx.beginPath(); ctx.arc(X, p[0], 4.5, 0, 2 * Math.PI); ctx.fill(); ctx.stroke();
      });
    }
  }

  function showFix() {
    var cb = $("rpFix");
    return !!(R.fix && R.fix.length && (!cb || cb.checked));
  }
  function fixAt(time) {
    if (!R.fix) return null;
    for (var i = 0; i < R.fix.length; i++) if (time >= R.fix[i].t0 && time <= R.fix[i].t1) return R.fix[i];
    return null;
  }

  // ---------------------------------------------------------------- UI
  var AOI_NAME = { social: "Sosial", geometric: "Geometris", outside: "Di luar AOI", missing: "Data hilang" };

  // ---------- Video webcam anak (peneliti), sinkron dengan R.t ----------
  // Detik ke-v video = t_ms (offsetMs + v*1000); detik replay R.t = t_ms (stimStartMs + R.t*1000).
  var cam = { el: null, ready: false, offsetMs: 0 };
  function loadWebcam(url, offsetMs) {
    var v = $("rpCam");
    if (!v || !url) return;
    cam.el = v; cam.offsetMs = +offsetMs || 0; cam.ready = false;
    v.onloadedmetadata = function () { cam.ready = true; syncCam(true); };
    v.onerror = function () { cam.ready = false; showError("Video webcam tidak bisa diputar di browser ini."); };
    v.src = url;
  }
  function syncCam(force) {
    if (!cam.ready || !R.data) return;
    var v = cam.el, tgt = (R.data.stimStartMs + R.t * 1000 - cam.offsetMs) / 1000;
    var dur = isFinite(v.duration) ? v.duration : Infinity;
    var inside = tgt >= 0 && tgt < dur;
    if (force || !inside || Math.abs(v.currentTime - tgt) > 0.3) {
      try { v.currentTime = Math.min(Math.max(tgt, 0), isFinite(dur) ? dur : tgt); } catch (e) {}
    }
    v.playbackRate = R.speed;
    if (R.playing && inside && v.paused) { var pr = v.play(); if (pr && pr.catch) pr.catch(function () {}); }
    else if ((!R.playing || !inside) && !v.paused) v.pause();
  }

  function render() {
    if (!R.data) return;
    drawStage();
    drawChart();
    syncCam(false);
    $("rpSeek").value = R.t;
    $("rpTime").textContent = fmtSec(R.t) + " / " + fmtSec(R.data.duration) + " s";
    var g = gazeAt(R.t);
    var f = showFix() ? fixAt(R.t) : null;
    $("rpReadout").textContent = "Detik " + fmtSec(R.t) + " · " +
      (g ? "AOI " + AOI_NAME[g.aoi] + " · x " + Math.round(g.x) + ", y " + Math.round(g.y)
         : "tidak ada data gaze pada saat ini") +
      (f ? " · dalam fiksasi " + Math.round(f.dur * 1000) + " ms (" + AOI_NAME[f.aoi] + ")" : "");
  }

  function setPlaying(on) {
    R.playing = on;
    $("rpPlay").textContent = on ? "⏸ Jeda" : "▶ Putar";
    var v = $("rpVideo");
    if (R.videoReady) {
      v.playbackRate = R.speed;
      if (on) { try { v.currentTime = R.t; v.play(); } catch (e) {} } else { try { v.pause(); } catch (e) {} }
    }
    cancelAnimationFrame(R.raf);
    if (on) { R.lastTs = performance.now(); R.raf = requestAnimationFrame(loop); }
    render();
  }
  function loop(ts) {
    if (!R.playing) return;
    var v = $("rpVideo");
    if (R.videoReady && !v.paused) R.t = v.currentTime;
    else R.t += ((ts - R.lastTs) / 1000) * R.speed;
    R.lastTs = ts;
    if (R.t >= R.data.duration) { R.t = R.data.duration; setPlaying(false); return; }
    render();
    R.raf = requestAnimationFrame(loop);
  }
  function seek(t) {
    R.t = Math.min(Math.max(t, 0), R.data.duration);
    if (R.videoReady) { try { $("rpVideo").currentTime = R.t; } catch (e) {} }
    R.lastTs = performance.now();
    render();
    syncCam(true);
  }

  function pill(label, value, sub) {
    return '<div class="meta-pill"><div class="meta-pill__label">' + label + '</div>' +
      '<div class="meta-pill__value">' + value + '</div>' + (sub ? '<div class="meta-pill__sub">' + sub + '</div>' : '') + '</div>';
  }
  function pct(n, d) { return d > 0 ? Math.round(100 * n / d) + "%" : "—"; }

  function renderInfo() {
    var d = R.data, m = d.meta, st = d.stats, inAoi = st.social + st.geometric;
    var bits = [m.kode_subjek || "(tanpa kode)"];
    if (m.usia_tahun) bits.push(m.usia_tahun + " tahun");
    if (m.jenis_kelamin) bits.push(m.jenis_kelamin);
    if (m.tanggal) { var dt = new Date(m.tanggal); if (!isNaN(dt)) bits.push(dt.toLocaleString("id-ID", { dateStyle: "medium", timeStyle: "short" })); }
    $("rpSubject").innerHTML = '<strong>' + escapeHtml(bits[0]) + '</strong>' +
      (bits.length > 1 ? ' · ' + escapeHtml(bits.slice(1).join(" · ")) : "") +
      (R.label ? ' <span class="replay-source">' + escapeHtml(R.label) + '</span>' : "");

    $("rpStats").innerHTML =
      pill("Durasi stimulus", fmtSec(d.duration) + " s") +
      pill("Sampel valid", pct(st.valid, st.total), st.valid.toLocaleString("id-ID") + " dari " + st.total.toLocaleString("id-ID")) +
      pill("Ke AOI sosial", pct(st.social, inAoi), "dari sampel di dalam AOI") +
      pill("Ke AOI geometris", pct(st.geometric, inAoi), "dari sampel di dalam AOI") +
      pill("Di luar AOI", pct(st.outside, st.valid), "dari sampel valid");

    var notes = [];
    if (/SIMULASI/i.test(m.sumber_gaze || "")) notes.push(["crit", "Sumber gaze SIMULASI: titik acak, bukan data mata asli."]);
    if (m.overlay_uji_terlihat_saat_tes === "ya") notes.push(["warn", "Titik pandangan/garis AOI terlihat oleh anak saat tes (mode developer)."]);
    if (m.validasi_error_px) notes.push(["info", "Error validasi awal " + m.validasi_error_px + " px" +
      (m.validasi_akhir_error_px ? ", validasi akhir " + m.validasi_akhir_error_px + " px" : "") +
      (m.validasi_akhir_pergeseran_px ? ", pergeseran " + m.validasi_akhir_pergeseran_px + " px" : "") + "."]);
    if (m.kepala_bergeser_persen_stimulus) notes.push(["info", "Kepala bergeser dari posisi kalibrasi pada " + m.kepala_bergeser_persen_stimulus + "% sampel stimulus."]);
    if (m.fiksasi_status) notes.push(["info", "Fiksasi sebelum stimulus: " + m.fiksasi_status + "."]);
    $("rpQuality").innerHTML = notes.map(function (n) {
      return '<div class="replay-note replay-note--' + n[0] + '">' + escapeHtml(n[1]) + '</div>';
    }).join("");
    $("rpVideoHint").hidden = R.videoReady;
  }

  function relayout() {
    if (!R.data || !$("page-replay").classList.contains("active")) return;
    buildChart();
    render();
  }

  // ---------------------------------------------------------------- public
  function load(csvText, opts) {
    opts = opts || {};
    var data;
    try { data = parseCsv(csvText); }
    catch (e) { showError(e.message); return false; }
    setPlaying(false);
    R.data = data;
    R.t = 0;
    R.label = opts.label || "";
    R.onBack = opts.onBack || null;
    // Fiksasi (ms, waktu relatif onset stimulus, sama dengan sumbu replay).
    R.fix = (opts.fixations || []).filter(function (f) { return isFinite(f.start_ms) && isFinite(f.end_ms); })
      .map(function (f) {
        var aoi = f.aoi === "social" || f.aoi === "geometric" ? f.aoi : "outside";
        return { t0: f.start_ms / 1000, t1: f.end_ms / 1000, dur: (f.end_ms - f.start_ms) / 1000, x: +f.x, y: +f.y, aoi: aoi };
      });
    $("rpBack").hidden = !R.onBack;
    $("rpBack").textContent = "← " + (opts.backLabel || "Kembali");
    $("rpEmpty").hidden = true;
    $("rpError").hidden = true;
    $("rpBody").hidden = false;
    $("rpSeek").max = data.duration;
    renderInfo();
    // Tunggu halaman tampil supaya ukuran kontainer sudah benar.
    requestAnimationFrame(function () { buildChart(); render(); });
    return true;
  }
  function showError(msg) {
    $("rpError").textContent = msg;
    $("rpError").hidden = false;
  }
  function pause() { if (R.playing) setPlaying(false); }

  // Video stimulus dari server (dipakai sesi ini, termasuk bila dicerminkan).
  function loadVideoUrl(url, mirror) {
    if (!url) return;
    attachVideo(url, !!mirror);
  }
  function loadVideoFile(file) {
    if (R.videoUrl) URL.revokeObjectURL(R.videoUrl);
    R.videoUrl = URL.createObjectURL(file);
    attachVideo(R.videoUrl, R.videoMirror);   // file lokal: ikut cermin sesi
  }
  function attachVideo(src, mirror) {
    var v = $("rpVideo");
    R.videoReady = false;
    R.videoMirror = mirror;
    v.classList.toggle("is-mirrored", mirror);
    v.hidden = false;
    v.src = src;
    v.onloadedmetadata = function () {
      R.videoReady = true;
      try { v.currentTime = R.t; } catch (e) {}
      if (R.data) { renderInfo(); render(); }
    };
    v.onerror = function () { R.videoReady = false; v.hidden = true; showError("Video tidak bisa diputar di browser ini."); };
  }

  function init() {
    $("rpPlay").addEventListener("click", function () {
      if (!R.data) return;
      if (!R.playing && R.t >= R.data.duration) seek(0);
      setPlaying(!R.playing);
    });
    $("rpSeek").addEventListener("input", function () { if (R.data) seek(+this.value); });
    $("rpSpeed").addEventListener("change", function () {
      R.speed = +this.value || 1;
      if (R.videoReady) $("rpVideo").playbackRate = R.speed;
    });
    $("rpTrail").addEventListener("change", render);
    if ($("rpFix")) $("rpFix").addEventListener("change", function () { buildChart(); render(); });
    $("rpAoi").addEventListener("change", render);
    $("rpBack").addEventListener("click", function () { pause(); if (R.onBack) R.onBack(); });

    $("rpFile").addEventListener("change", function () {
      var f = this.files && this.files[0];
      if (!f) return;
      var reader = new FileReader();
      reader.onload = function () { load(reader.result, { label: f.name }); };
      reader.readAsText(f);
      this.value = "";
    });
    $("rpVideoFile").addEventListener("change", function () {
      var f = this.files && this.files[0];
      if (f) loadVideoFile(f);
      this.value = "";
    });

    // Klik / geser di grafik = lompat ke detik itu.
    var chart = $("rpChart");
    function chartSeek(e) {
      var g = R.chartGeom;
      if (!R.data || !g) return;
      var r = chart.getBoundingClientRect();
      seek(((e.clientX - r.left - g.L) / g.plotW) * R.data.duration);
    }
    chart.addEventListener("pointerdown", function (e) { R.dragging = true; chart.setPointerCapture(e.pointerId); chartSeek(e); });
    chart.addEventListener("pointermove", function (e) { if (R.dragging) chartSeek(e); });
    chart.addEventListener("pointerup", function () { R.dragging = false; });

    document.addEventListener("keydown", function (e) {
      if (!R.data || !$("page-replay").classList.contains("active")) return;
      var tag = (e.target && e.target.tagName) || "";
      if (/INPUT|SELECT|TEXTAREA|BUTTON/.test(tag)) return;
      if (e.code === "Space") { e.preventDefault(); $("rpPlay").click(); }
      else if (e.code === "ArrowRight") { e.preventDefault(); seek(R.t + 1); }
      else if (e.code === "ArrowLeft") { e.preventDefault(); seek(R.t - 1); }
    });

    if (window.ResizeObserver) {
      var ro = new ResizeObserver(function () { relayout(); });
      ro.observe($("rpChartWrap"));
      ro.observe($("rpStage"));
    } else {
      window.addEventListener("resize", relayout);
    }
    // Ganti tema: warna grafik ikut berubah.
    new MutationObserver(relayout).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  }

  window.AtensioReplay = { load: load, loadVideoUrl: loadVideoUrl, loadWebcam: loadWebcam, pause: pause, relayout: relayout, parseCsv: parseCsv, showError: showError };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();

(function () {
  "use strict";

  // ---------- State ----------
  var session = null;        // sesi screening yang sedang berjalan
  var gazeData = [];         // sampel gaze mentah (termasuk sampel tanpa wajah, valid=0)
  var currentStep = 1;       // tahap screening yang sedang tampil (1-4)
  var calState = { done: 0, attempt: 1, running: false, phase: "idle", cancelValidation: null };
  // Koreksi offset untuk stage_x/stage_y/AOI (gaze_x/gaze_y tetap mentah).
  // valCorrection = hasil validasi awal; gazeCorrection = yang sedang dipakai
  // (diganti hasil fiksasi bila fiksasi sebelum stimulus sah).
  var valCorrection = { x: 0, y: 0, source: "tidak ada" };
  var gazeCorrection = { x: 0, y: 0, source: "tidak ada" };
  var headRef = null;        // pose kepala acuan dari sampel kalibrasi {cx, cy, iod} px kamera
  var testState = { running: false, paused: false, start: 0, pausedAccum: 0, pauseStart: 0, videoDummySec: 50, tick: null, lastGaze: null, phase: "idle" };
  // Konfigurasi dari server (atensio_web/templates/screening/index.html).
  var CFG = window.ATENSIO_CONFIG || {};
  var URLS = CFG.urls || {};
  // Status sesi di server: dibuat saat formulir tahap 1 dikirim.
  var server = { attemptsUsed: 0, uploaded: false, uploading: false, stopped: false };
  var CLICKS_PER_POINT = 5;  // konvensi WebGazer: ~5 klik per titik kalibrasi
  var gazer = (window.Atensio && window.Atensio.gazer) || null;

  // Preferensi WebGazer (dibaca dari localStorage, diatur di Pengaturan).
  var wgPrefs = {
    showVideo: readPref("atensio_wg_showvideo", true)
  };
  // Mode developer (uji coba alat oleh peneliti): default MATI, karena anak
  // cenderung mengikuti titik pandangan yang bergerak. Lihat "MODE DEVELOPER".
  var devMode = !!CFG.devAllowed && readPref("atensio_devmode", false);
  function readPref(key, def) {
    try { var v = localStorage.getItem(key); return v === null ? def : v === "1"; }
    catch (e) { return def; }
  }
  function writePref(key, val) {
    try { localStorage.setItem(key, val ? "1" : "0"); } catch (e) {}
  }

  // ---------- Helpers ----------
  function $(id) { return document.getElementById(id); }
  function qsa(sel, el) { return Array.prototype.slice.call((el || document).querySelectorAll(sel)); }
  function rnd(x) { return x != null && x !== "" && isFinite(x) ? Math.round(x) : ""; }

  var toastTimer;
  function toast(msg) {
    var t = $("toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.classList.remove("show"); }, 2600);
  }

  function fmtDate(ts) {
    var d = new Date(ts);
    var dd = String(d.getDate()).padStart(2, "0");
    var mm = String(d.getMonth() + 1).padStart(2, "0");
    var hh = String(d.getHours()).padStart(2, "0");
    var mi = String(d.getMinutes()).padStart(2, "0");
    return dd + "/" + mm + "/" + d.getFullYear() + " " + hh + ":" + mi;
  }

  // ---------- Navigasi ----------
  // Halaman lain (riwayat, replay, hasil, pengaturan) adalah halaman server (FastAPI).
  function showPage(name) {
    if (name === "screening") return;
    if (URLS[name]) window.location.href = URLS[name];
  }

  // ---------- Server (FastAPI) ----------
  var LOGIN_MSG = "Login berakhir. Buka tab baru, login lagi, lalu kembali ke tab ini dan tekan Coba lagi " +
    "(jangan muat ulang tab ini supaya data tidak hilang)";
  function netError() {
    // fetch() hanya gagal begini bila server tidak terjangkau (internet putus, server mati).
    var err = new Error("Tidak bisa terhubung ke server (cek koneksi internet)");
    err.status = 0;
    return err;
  }
  // Token CSRF baru dari sesi login saat ini (mis. setelah login ulang di tab lain).
  function refreshCsrf() {
    return fetch(URLS.csrf || "/csrf", { headers: { "Accept": "application/json" }, credentials: "same-origin" })
      .catch(function () { throw netError(); })
      .then(function (res) {
        if (res.status === 401) { var e = new Error(LOGIN_MSG); e.status = 401; throw e; }
        if (!res.ok) { var e2 = new Error("Server menjawab " + res.status); e2.status = res.status; throw e2; }
        return res.json().then(function (j) { CFG.csrf = j.csrf; });
      });
  }
  function api(method, url, body, retried) {
    var headers = { "X-CSRF-TOKEN": CFG.csrf, "Accept": "application/json" };
    var opts = { method: method, headers: headers, credentials: "same-origin" };
    if (body instanceof FormData) opts.body = body;
    else if (body !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    return fetch(url, opts).catch(function () { throw netError(); }).then(function (res) {
      // Token CSRF basi (login ulang / sesi berganti): ambil token baru, kirim ulang sekali.
      if ((res.status === 419 || res.status === 401) && !retried) {
        return refreshCsrf().then(function () { return api(method, url, body, true); });
      }
      return res.text().then(function (txt) {
        var json = null;
        try { json = txt ? JSON.parse(txt) : null; } catch (e) {}
        if (!res.ok) {
          var msg = json && (json.message || (json.errors && Object.values(json.errors)[0][0]));
          if (res.status === 419 || res.status === 401) msg = LOGIN_MSG;
          var err = new Error(msg || ("Server menjawab " + res.status));
          err.status = res.status; err.body = json;
          throw err;
        }
        return json;
      });
    });
  }
  // Gagal karena jaringan/server/login (boleh dicoba lagi dengan data yang sama), bukan
  // karena server menolak isinya (409/422 = keputusan final).
  function isRetryable(err) { return !err.status || err.status >= 500 || err.status === 401 || err.status === 419; }
  function randomId() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 12);
  }
  function sessionUrl(key) { return session && session.urls ? session.urls[key] : null; }

  // ======================================================================
  // Sesi pengukuran layar penuh
  // ----------------------------------------------------------------------
  // Kalibrasi, validasi, fiksasi, dan stimulus berjalan di geometri yang SAMA:
  // layar penuh, tanpa scroll, panggung 16:9 terbesar di atas bilah kontrol
  // pemeriksa. Model WebGazer memetakan mata -> koordinat viewport, jadi ukuran
  // viewport dikunci saat titik kalibrasi pertama muncul dan tidak boleh berubah
  // sampai tes selesai. Kalau berubah, pengukuran dihentikan/dijeda.
  // ======================================================================
  var etSession = { active: false, geo: null, interruptions: 0 };

  function currentGeo() {
    return { w: window.innerWidth, h: window.innerHeight, fs: !!document.fullscreenElement };
  }
  function geometryOk() {
    if (!etSession.geo) return true;
    var g = currentGeo();
    return g.w === etSession.geo.w && g.h === etSession.geo.h && g.fs === etSession.geo.fs;
  }
  // Minta layar penuh (harus dari klik pengguna). cb dipanggil setelah transisi
  // selesai, atau langsung bila layar penuh tidak didukung/ditolak.
  function ensureFullscreen(cb) {
    var el = document.documentElement;
    if (document.fullscreenElement || !el.requestFullscreen) { cb(); return; }
    el.requestFullscreen().then(function () { setTimeout(cb, 350); }, function () {
      toast("Layar penuh ditolak browser — jangan ubah ukuran jendela selama sesi.");
      cb();
    });
  }
  function enterSession(cb) {
    etSession.active = true;
    document.body.classList.add("et-session");
    ensureFullscreen(cb || function () {});
  }
  function exitSession() {
    etSession.active = false;
    document.body.classList.remove("et-session", "et-positioning", "et-measuring");
    $("etBlocker").hidden = true;
    if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(function () {});
  }
  // Kursor disembunyikan di panggung selama pengukuran (bukan saat klik kalibrasi).
  function setMeasuring(on) { document.body.classList.toggle("et-measuring", !!on); }
  // Tata letak sesi benar-benar aktif: panggung fixed di layar penuh. Gagal bila
  // css/style.css versi lama masih tersimpan di cache browser.
  function sessionLayoutOk() {
    return getComputedStyle($("calStage")).position === "fixed";
  }

  function showBlocker(msg, title) {
    $("etBlockerTitle").textContent = title || "Sesi pengukuran terputus";
    $("etBlockerMsg").textContent = msg;
    $("etRecal").hidden = true;
    $("etRestore").hidden = false;
    $("etDone").hidden = true;
    $("etBlocker").hidden = false;
  }

  function onGeometryChange() {
    if (server.stopped) return;   // sesi sudah dihentikan (kalibrasi gagal / percobaan habis)
    if (!etSession.active || !etSession.geo) return;
    if (geometryOk()) {
      if (!$("etBlocker").hidden) {
        $("etBlocker").hidden = true;
        if (currentStep === 2 && calState.phase === "aborted") startCalibrationFlow();
      }
      return;
    }
    if (!$("etBlocker").hidden) return;
    interruptMeasurement();
    showBlocker("Ukuran atau posisi layar berubah (mis. keluar dari layar penuh). Model kalibrasi hanya " +
      "berlaku di geometri saat kalibrasi, jadi pengukuran dihentikan.");
  }
  window.addEventListener("resize", onGeometryChange);
  document.addEventListener("fullscreenchange", onGeometryChange);

  // Hentikan pengukuran yang sedang berjalan saat geometri berubah.
  function interruptMeasurement() {
    closePlayground();   // model hanya berlaku di geometri kalibrasi
    if (currentStep === 2 && (calState.phase === "collect" || calState.phase === "validate")) {
      etSession.interruptions++;
      abortCalibration();
      calState.phase = "aborted";
      $("calStatus").textContent = "Kalibrasi dibatalkan karena ukuran layar berubah.";
    }
    if (currentStep !== 3) return;
    if (testState.phase === "fixation") {
      etSession.interruptions++;
      resetTestUI();
      $("testStatus").textContent = "Tes dibatalkan sebelum stimulus karena ukuran layar berubah.";
    } else if ((testState.phase === "stimulus" || testState.phase === "intro") && !testState.paused) {
      etSession.interruptions++;
      pauseTest();
    } else if (testState.phase === "postval") {
      etSession.interruptions++;
      if (testState.cancelPost) { testState.cancelPost(); testState.cancelPost = null; }
      finishPostValidation(null, "terputus (ukuran layar berubah)");
    }
  }

  $("etRestore").addEventListener("click", function () {
    ensureFullscreen(function () {
      if (geometryOk()) { onGeometryChange(); return; }
      $("etBlockerMsg").textContent = "Ukuran layar masih berbeda dari saat kalibrasi (" +
        etSession.geo.w + "×" + etSession.geo.h + " vs " + window.innerWidth + "×" + window.innerHeight +
        "). Kalibrasi harus diulang di ukuran ini.";
      $("etRecal").hidden = false;
    });
  });
  $("etRecal").addEventListener("click", function () {
    $("etBlocker").hidden = true;
    resetTestUI();
    setStep(2);
    startCalibrationFlow();
  });

  // ---------- Screening flow ----------
  function setStep(n) {
    currentStep = n;
    qsa(".step").forEach(function (s) {
      var step = parseInt(s.getAttribute("data-step"), 10);
      s.classList.toggle("current", step === n);
      s.classList.toggle("done", step < n);
    });
    qsa(".step__line").forEach(function (line, i) {
      line.classList.toggle("filled", i < n - 1);
    });
    for (var i = 1; i <= 4; i++) {
      $("view-" + i).hidden = (i !== n);
    }
    updateDevUI();
  }

  function startNewScreening() {
    abortCalibration();
    resetTestUI();
    devState.valMap = null;
    clearDevCanvas($("calStage"));
    exitSession();
    etSession.geo = null;
    etSession.interruptions = 0;
    session = null;
    server = { attemptsUsed: 0, uploaded: false, uploading: false, stopped: false };
    pendingCal = null;
    $("calRetrySave").hidden = true;
    $("calResult").hidden = true;
    $("next2").disabled = true;
    lockSubjectFields(false);
    gazeData = [];
    calState = { done: 0, attempt: 1, running: false, phase: "idle", cancelValidation: null };
    valCorrection = { x: 0, y: 0, source: "tidak ada" };
    gazeCorrection = { x: 0, y: 0, source: "tidak ada" };
    headRef = null;
    $("patientForm").reset();
    updateSubjectMode();
    $("subjectBadge").hidden = true;
    // reset kalibrasi UI
    $("calOverlay").hidden = false;
    $("calMeta").hidden = true;
    $("calStatus").textContent = "";
    $("next2").disabled = true;
    $("recal").hidden = true;
    $("startCal").disabled = false;
    $("startCal").textContent = "Mulai kalibrasi";
    // Jeda WebGazer bila sedang jalan; jangan end() supaya kamera tidak perlu izin ulang.
    if (gazer && gazer.isStarted()) { gazer.offGaze(); gazer.pause(); }
    setStep(1);
  }

  // Tahap 1: subjek baru (kode otomatis) atau subjek lama (anak datang lagi = sesi baru).
  function subjectMode() {
    var r = document.querySelector('input[name="subject_mode"]:checked');
    return r ? r.value : "baru";
  }
  function updateSubjectMode() {
    var lama = subjectMode() === "lama";
    $("fieldCode").hidden = !lama;
    $("pcode").required = lama;
    $("fieldSex").hidden = lama;
    $("psex").required = !lama;
    updateAgeGroup();
  }
  function ageGroupOf(age) {
    var groups = CFG.ageGroups || {};
    for (var k in groups) if (age >= groups[k].min && age <= groups[k].max) return { key: k, label: groups[k].label };
    return null;
  }
  function updateAgeGroup() {
    var age = parseInt($("page").value, 10);
    var g = isFinite(age) ? ageGroupOf(age) : null;
    $("ageGroupHint").textContent = !isFinite(age) ? "Kelompok usia ditentukan otomatis."
      : g ? "Kelompok usia: " + g.label
      : "Di luar rentang studi (" + CFG.ageMin + "–" + CFG.ageMax + " tahun).";
    $("ageGroupHint").classList.toggle("field__hint--warn", isFinite(age) && !g);
  }
  qsa('input[name="subject_mode"]').forEach(function (r) { r.addEventListener("change", updateSubjectMode); });
  $("page").addEventListener("input", updateAgeGroup);
  // Cari subjek lama (kode ATS-xxxx).
  var codeSearchTimer = null;
  $("pcode").addEventListener("input", function () {
    clearTimeout(codeSearchTimer);
    var q = this.value.trim();
    if (q.length < 2) { $("subjectInfo").textContent = ""; return; }
    codeSearchTimer = setTimeout(function () {
      api("GET", URLS.subjectSearch + "?q=" + encodeURIComponent(q)).then(function (res) {
        var list = (res && res.data) || [];
        $("codeList").innerHTML = list.map(function (s) {
          return '<option value="' + escapeHtml(s.code) + '">' + escapeHtml(s.sex_label + ", " + s.sessions + " sesi") + "</option>";
        }).join("");
        var exact = list.filter(function (s) { return s.code.toUpperCase() === q.toUpperCase(); })[0];
        $("subjectInfo").textContent = exact
          ? exact.sex_label + " · " + exact.sessions + " sesi terekam" + (exact.last_age != null ? " · usia terakhir " + exact.last_age + " th" : "")
          : (list.length ? "" : "Kode tidak ditemukan.");
      }).catch(function () {});
    }, 250);
  });

  function payloadFromForm() {
    return {
      subject_mode: subjectMode(),
      subject_code: $("pcode").value.trim().toUpperCase(),
      sex: $("psex").value,
      age_years: parseInt($("page").value, 10),
      note: $("pnote").value.trim(),
      video_consent: $("pvideo").checked
    };
  }
  function adoptServerSession(res, prev) {
    session = {
      uuid: res.session.uuid,
      pid: res.subject.code,
      sessionNo: res.session.session_no,
      ageYears: res.session.age_years,
      ageGroup: res.session.age_group,
      ageGroupLabel: res.session.age_group_label,
      sex: res.subject.sex_label,
      note: res.session.note || "",
      site: res.session.site || "",
      operator: res.session.operator || "",
      ts: Date.parse(res.session.started_at) || Date.now(),
      urls: res.urls,
      socialSide: res.session.social_side === "kanan" ? "kanan" : "kiri",
      mainVideo: res.session.main_video || null,
      videoConsent: !!res.session.video_consent
    };
    setupStimulus();
    server.attemptsUsed = res.calibration.attempts_used;
    // Kembali ke formulir setelah kalibrasi (mis. koreksi catatan): sesi yang SAMA, jadi
    // riwayat percobaan (header CSV kalibrasi_riwayat) dan validasi yang masih dipakai ikut.
    if (prev && prev.uuid === session.uuid) {
      session.calHistory = prev.calHistory;
      session.isNewSubject = prev.isNewSubject;
      if (calState.phase === "done") session.validation = prev.validation;
    }
    $("subjectBadge").hidden = false;
    $("subjectBadge").textContent = session.pid + " · sesi ke-" + session.sessionNo + " · " + session.ageGroupLabel +
      " · sosial " + session.socialSide + (session.videoConsent ? " · 🎥 direkam" : "");
    $("calAttemptMax").textContent = CFG.calibrationMaxAttempts;
  }

  $("patientForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var prev = session;
    var data = payloadFromForm();
    var btn = $("submit1");
    btn.disabled = true;
    // Sesi sudah ada (formulir dibuka lagi lewat "Kembali"): identitas subjek terkunci,
    // jadi hanya usia/catatan sesi INI yang diubah; kalibrasinya tetap milik anak ini.
    // Anak lain harus lewat "Batal" (sesi dibatalkan, kalibrasi & model direset), supaya
    // anak B tidak pernah dites dengan kode subjek dan kalibrasi anak A.
    var req = prev && !server.uploaded
      ? api("PATCH", prev.urls.update, { age_years: data.age_years, note: data.note, video_consent: data.video_consent })
      : api("POST", URLS.sessionStore, data);
    req.then(function (res) {
      var isNew = !prev && data.subject_mode === "baru";
      adoptServerSession(res, prev);
      if (isNew) toast("Subjek baru: " + session.pid);
      lockSubjectFields(true);
      setStep(2);
    }).catch(function (err) {
      toast(err.message || "Gagal menyimpan data subjek");
      $("formError").textContent = err.message || "Gagal menyimpan data subjek.";
      $("formError").hidden = false;
    }).then(function () { btn.disabled = false; });
  });
  $("patientForm").addEventListener("input", function () { $("formError").hidden = true; });
  // Sesi sudah dibuat di server: identitas subjek (baru/lama, kode, jenis kelamin) dikunci.
  function lockSubjectFields(locked) {
    qsa('input[name="subject_mode"]').forEach(function (r) { r.disabled = locked; });
    $("pcode").disabled = locked;
    $("psex").disabled = locked;
    $("subjectLockNote").hidden = !locked;
    $("subjectLockNote").textContent = locked && session
      ? "Sesi " + session.pid + " (sesi ke-" + session.sessionNo + ") sedang berjalan: hanya usia dan catatan yang bisa " +
        "diubah. Untuk anak lain, klik Batal (sesi ini dibatalkan dan tercatat), lalu isi data anak berikutnya."
      : "";
    $("submit1").textContent = locked ? "Simpan & kembali ke kalibrasi →" : "Lanjut ke kalibrasi →";
  }
  function cancelServerSession(reason) {
    if (!session || server.uploaded || !sessionUrl("cancel")) return Promise.resolve();
    return api("POST", sessionUrl("cancel"), { reason: reason }).catch(function () {});
  }
  $("cancel1").addEventListener("click", function () {
    if (gazer && gazer.isStarted()) { gazer.offGaze(); gazer.pause(); }
    var hadSession = !!session;
    cancelServerSession("dibatalkan operator di tahap 1").then(function () {
      startNewScreening();
      // Ada sesi yang dibatalkan: tetap di formulir kosong untuk anak berikutnya.
      if (hadSession) toast("Sesi dibatalkan. Isi data anak berikutnya.");
      else showPage("history");
    });
  });
  $("back2").addEventListener("click", function () {
    var calibrated = calState.phase === "done";
    abortCalibration();
    exitSession();
    if (gazer && gazer.isStarted()) { gazer.offGaze(); gazer.pause(); }
    if (!calibrated) {
      // Kalibrasi belum selesai: mulai lagi dari overlay "Mulai kalibrasi".
      calState.phase = "idle";
      $("calOverlay").hidden = false;
      $("calMeta").hidden = true;
      $("calStatus").textContent = "";
    }
    setStep(1);
  });
  $("back3").addEventListener("click", function () {
    if (testState.running || testState.phase === "postval") return;
    resetTestUI();
    setStep(2);
    $("calStatus").textContent = "Kalibrasi terakhir masih dipakai. Ulangi kalibrasi bila posisi anak berubah.";
  });

  // ======================================================================
  // Tahap 2: KALIBRASI (WebGazer asli, dengan fallback simulasi)
  // ----------------------------------------------------------------------
  // Alur sesuai praktik WebGazer:
  //  1. begin() -> kamera nyala, model mulai jalan; sesi masuk layar penuh.
  //  2. Tiap subjek/percobaan mulai dari model KOSONG (clearData) dengan
  //     WebGazer aktif (resume), jadi tidak mewarisi data subjek sebelumnya.
  //  3. ATUR POSISI: pratinjau kamera besar di tengah layar sampai posisi anak
  //     pas. Hanya di fase ini anak melihat wajahnya sendiri.
  //  4. 15 titik; tiap titik diklik CLICKS_PER_POINT kali. Tiap klik memanggil
  //     recordScreenPosition(x, y, 'click') di PUSAT titik = 1 sampel latih.
  //     15 x 5 = 75 sampel. Default WebGazer 3.5.3 hanya memakai 50 sampel
  //     klik terakhir, jadi adapter memperbesar window regresi ke 75 supaya
  //     semua titik dipakai. Klik yang tidak masuk model (wajah tidak
  //     terdeteksi) tidak dihitung. Pose kepala rata-rata selama klik menjadi
  //     acuan pemantau posisi kepala.
  //  5. VALIDASI di 5 titik BARU (bukan titik kalibrasi), sampel dari
  //     setGazeListener, 1 dtk pertama tiap titik dibuang.
  //  6. Error <= PASS_THRESHOLD px & semua titik sah -> lolos. Jika tidak, boleh
  //     ulangi ATAU lanjut paksa (WebGazer webcam memang terbatas, tidak dikunci).
  // ======================================================================
  var CAL_POSITIONS = [
    [10,10],[50,10],[90,10],
    [10,30],[50,30],[90,30],
    [10,50],[50,50],[90,50],
    [10,70],[50,70],[90,70],
    [10,90],[50,90],[90,90]
  ];
  // Titik validasi BARU: mengukur akurasi di lokasi yang tidak dihafal model.
  // Dipakai untuk validasi awal (sebelum tes) dan validasi akhir (setelah
  // stimulus) supaya pergeseran selama sesi bisa diukur di titik yang sama.
  var VAL_POSITIONS = [[30,20],[70,20],[50,40],[30,80],[70,80]];
  // Ambang lolos realistis untuk eye-tracking webcam (WebGazer).
  // Protokol menyebut 100px untuk alat presisi; webcam wajar ~120-200px, jadi
  // 180px dipakai sebagai batas "cukup baik untuk AOI setengah-layar".
  var PASS_THRESHOLD = CFG.calibrationThresholdPx || 180;
  var MAX_ATTEMPTS = CFG.calibrationMaxAttempts || 3;
  var VAL_SAMPLE_MS = 2500;   // lama menatap tiap titik saat validasi
  var VAL_SETTLE_MS = 1000;   // awal tiap titik yang dibuang: reaksi + gerak mata + lag Kalman
  var MIN_VAL_SAMPLES = 10;   // sampel minimum supaya error sebuah titik dianggap sah
  // Fiksasi sebelum stimulus: pemeriksa mengonfirmasi anak menatap titik tengah;
  // gaze FIX_SKIP_MS..FIX_COLLECT_MS setelah konfirmasi dipakai untuk offset.
  var FIX_SKIP_MS = 200;
  var FIX_COLLECT_MS = 1200;
  var FIX_TIMEOUT_MS = 10000; // tanpa konfirmasi -> stimulus jalan tanpa koreksi fiksasi
  var FIX_MAX_RMS = 150;      // sebaran maksimum (px) supaya offset fiksasi dipakai
  // Toleransi posisi kepala terhadap pose saat kalibrasi.
  var HEAD_SHIFT_WARN = 0.5;  // geser pusat mata, satuan jarak antar-mata (~3 cm)
  var HEAD_SCALE_WARN = 0.15; // perubahan jarak ke kamera ±15%
  var calBeginPromise = null;

  // WebGazer wajib jalan selama kalibrasi: saat paused, recordScreenPosition()
  // diam-diam tidak merekam apa pun dan loop prediksi berhenti.
  function resumeTracking() {
    if (gazer && gazer.isStarted()) gazer.resume();
  }

  // Di luar fase atur posisi, semua tampilan WebGazer disembunyikan dari anak:
  // video wajahnya sendiri dan titik yang mengikuti mata adalah stimulus tambahan.
  function hideTrackerPreview() {
    if (!gazer) return;
    gazer.showVideo(false);
    gazer.showFaceOverlay(false);
    gazer.showFaceFeedbackBox(false);
    gazer.showPredictionPoints(false);
  }

  // Target kalibrasi & validasi = maskot emoji besar, satu per satu (menarik
  // perhatian anak). Ukuran & animasinya hanya tampilan: titik data latih dan
  // titik acuan validasi selalu PUSAT posisi target (stagePointXY).
  var CAL_MASCOTS = ["🦋","⭐","🐥","🎈","🐠","🌈","🦄","🍭","🐞","🚀","🌸","🐙","🎀","🦊","🍉"];
  var VAL_MASCOTS = ["🐶","🐱","🐼","🐸","🐵"];
  // Setelah maskot pindah ke titik baru: animasi pindah (450 ms) + waktu mata
  // anak menyusul. Klik/Spasi sebelum itu diabaikan, supaya sampel tidak diambil
  // saat mata masih bergerak menuju target.
  var CAL_SETTLE_MS = 800;

  function calInstruction(i, clicks) {
    var where = i != null
      ? " Titik " + (i + 1) + "/" + CAL_POSITIONS.length + ", klik " + (clicks || 0) + "/" + CLICKS_PER_POINT + "."
      : "";
    return (gazer && gazer.isReal()
      ? "Saat anak MENATAP gambar, klik gambarnya (atau tekan Spasi) " + CLICKS_PER_POINT + "x. Pertahankan posisi duduk anak."
      : "Mode simulasi (webgazer.js tidak ter-load). Klik gambarnya (atau Spasi) " + CLICKS_PER_POINT + "x.") + where;
  }

  function clearCalPoints() {
    calState.recordCurrent = null;
    qsa(".cal-mascot", $("calStage")).forEach(function (p) { p.remove(); });
  }
  function clearValPoints(stage) {
    qsa(".val-point", stage).forEach(function (p) { p.remove(); });
  }

  // Koordinat viewport dari pusat sebuah elemen target di panggung.
  function pointViewportXY(pt) {
    var r = pt.getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
  }

  // Koordinat viewport dari posisi persen di dalam panggung. Dipakai sebagai
  // target latih & validasi: tidak terpengaruh animasi pindah/melayang/pop
  // maskot, jadi selalu tepat di pusat posisi target.
  function stagePointXY(stage, pct) {
    var r = stage.getBoundingClientRect();
    return { x: r.left + pct[0] / 100 * r.width, y: r.top + pct[1] / 100 * r.height };
  }

  function describeShift(x, y) {
    return (x > 0 ? "geser kanan " : x < 0 ? "geser kiri " : "horizontal ") + Math.abs(x) + " px, " +
      (y > 0 ? "turun " : y < 0 ? "naik " : "vertikal ") + Math.abs(y) + " px";
  }

  // Satu maskot berpindah ke 15 posisi berurutan. Tiap klik maskot (atau Spasi)
  // = 1 sampel latih recordScreenPosition() di PUSAT posisi target. Klik baru
  // dihitung kalau sampelnya benar-benar masuk model (wajah/mata terdeteksi).
  function buildCalPoints(onAllDone) {
    clearCalPoints();
    calState.done = 0;
    calState.phase = "collect";
    $("calDone").textContent = "0";
    $("calErr").textContent = "—";
    var stage = $("calStage");
    var mascot = document.createElement("button");
    mascot.type = "button";
    mascot.className = "cal-mascot";
    mascot.tabIndex = -1;   // tidak pernah fokus: Spasi tidak boleh ikut "mengeklik" tombol ini
    mascot.addEventListener("mousedown", function (e) { e.preventDefault(); });
    stage.appendChild(mascot);
    var idx = 0, clicks = 0, readyAt = 0;

    function placeAt(i) {
      clicks = 0;
      readyAt = performance.now() + CAL_SETTLE_MS;
      mascot.textContent = CAL_MASCOTS[i % CAL_MASCOTS.length];
      mascot.setAttribute("aria-label", "Titik kalibrasi " + (i + 1));
      mascot.style.left = CAL_POSITIONS[i][0] + "%";
      mascot.style.top = CAL_POSITIONS[i][1] + "%";
      mascot.style.setProperty("--fill", "0");
      mascot.classList.add("is-moving");
      mascot.classList.remove("pop", "wiggle"); void mascot.offsetWidth; mascot.classList.add("pop");
      setTimeout(function () { if (idx === i) mascot.classList.remove("is-moving"); }, CAL_SETTLE_MS);
      $("calStatus").textContent = calInstruction(i, 0);
    }

    function record() {
      if (calState.phase !== "collect" || !mascot.isConnected) return;
      if (performance.now() < readyAt) {
        $("calStatus").textContent = "Tunggu sebentar — gambar baru pindah, mata anak belum sampai. " + calInstruction(idx, clicks);
        return;
      }
      var vp = stagePointXY(stage, CAL_POSITIONS[idx]);
      if (gazer && !gazer.recordClick(vp.x, vp.y)) {
        $("calStatus").textContent = "Klik tidak terekam: wajah/mata anak tidak terdeteksi kamera. " +
          "Pastikan wajah terlihat jelas, lalu klik gambar ini lagi.";
        return;
      }
      clicks++;
      mascot.style.setProperty("--fill", String(clicks / CLICKS_PER_POINT));
      mascot.classList.remove("pop", "wiggle"); void mascot.offsetWidth; mascot.classList.add("wiggle");
      $("calStatus").textContent = calInstruction(idx, clicks);
      if (clicks < CLICKS_PER_POINT) return;
      calState.done++;
      $("calDone").textContent = calState.done;
      idx++;
      if (idx < CAL_POSITIONS.length) { placeAt(idx); return; }
      clearCalPoints();
      onAllDone();
    }

    mascot.addEventListener("click", record);
    calState.recordCurrent = record;   // dipakai tombol Spasi (lihat keydown di bawah)
    placeAt(0);
  }

  // Spasi = klik maskot kalibrasi: pemeriksa bisa terus mengamati mata anak
  // tanpa membidik gambar dengan mouse. Tahan Spasi (repeat) tidak dihitung.
  document.addEventListener("keydown", function (e) {
    if (e.code !== "Space" || currentStep !== 2 || !calState.recordCurrent) return;
    e.preventDefault();
    if (e.repeat || !$("etBlocker").hidden) return;
    if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur();
    calState.recordCurrent();
  });

  // ---------- Pemantau posisi kepala ----------
  // WebGazer hanya melihat isi potongan mata, bukan posisinya, jadi kepala yang
  // bergeser/mendekat setelah kalibrasi membuat prediksi meleset tanpa disadari.
  // Pose dibandingkan ke acuan (rata-rata saat klik kalibrasi): dx/dy = geseran
  // pusat mata dalam satuan jarak antar-mata; scale = jarak antar-mata relatif
  // (>1 lebih dekat ke kamera, <1 lebih jauh).
  var headMon = { lastFaceAt: 0, last: null, timer: null };

  function headPose(data) {
    if (!headRef || !gazer || !data || !data.eyeFeatures) return null;
    var p = gazer.poseOf(data.eyeFeatures);
    if (!p) return null;
    return { dx: (p.cx - headRef.cx) / headRef.iod, dy: (p.cy - headRef.cy) / headRef.iod, scale: p.iod / headRef.iod };
  }
  function headShift(h) { return Math.sqrt(h.dx * h.dx + h.dy * h.dy); }
  function headMoved(h) {
    return !!h && (headShift(h) > HEAD_SHIFT_WARN || Math.abs(h.scale - 1) > HEAD_SCALE_WARN);
  }
  function headWarningText(h) {
    if (!headMoved(h)) return "";
    var parts = [];
    if (Math.abs(h.scale - 1) > HEAD_SCALE_WARN) parts.push(h.scale > 1 ? "terlalu dekat ke layar" : "terlalu jauh dari layar");
    if (headShift(h) > HEAD_SHIFT_WARN) parts.push(Math.abs(h.dy) > Math.abs(h.dx) ? "kepala naik/turun" : "kepala bergeser ke samping");
    return "⚠ Posisi kepala berubah dari saat kalibrasi (" + parts.join(", ") + "). Arahkan anak kembali ke posisi semula.";
  }
  function monitorHead(data) {
    if (data && data.eyeFeatures) {
      headMon.lastFaceAt = performance.now();
      headMon.last = headPose(data);
    }
  }
  function startHeadMonitor() {
    stopHeadMonitor();
    if (!(gazer && gazer.isReal())) return;
    headMon.lastFaceAt = performance.now();
    headMon.last = null;
    headMon.timer = setInterval(function () {
      var el = currentStep === 3 ? $("testNotice") : $("calNotice");
      el.textContent = performance.now() - headMon.lastFaceAt > 700
        ? "⚠ Wajah/mata anak tidak terdeteksi kamera."
        : headWarningText(headMon.last);
    }, 250);
  }
  function stopHeadMonitor() {
    if (headMon.timer) { clearInterval(headMon.timer); headMon.timer = null; }
    $("calNotice").textContent = "";
    $("testNotice").textContent = "";
    clearDevLines();   // data langsung mode developer ikut berhenti bersama arus gaze
  }
  function meanPose(list) {
    if (!list.length) return null;
    var s = { dx: 0, dy: 0, scale: 0 };
    list.forEach(function (h) { s.dx += h.dx; s.dy += h.dy; s.scale += h.scale; });
    return { dx: s.dx / list.length, dy: s.dy / list.length, scale: s.scale / list.length };
  }

  // ---------- Validasi ----------
  // Validasi generik di `stage` pada VAL_POSITIONS. Sampel dari setGazeListener
  // (data yang sama dengan rekaman tes); VAL_SETTLE_MS pertama tiap titik dibuang
  // karena masih berisi waktu reaksi anak, gerak mata dari titik sebelumnya, serta
  // lag & overshoot filter Kalman WebGazer. Mengembalikan fungsi cancel().
  function runValidation(stage, statusEl, label, onDone) {
    var results = [];
    var i = 0;
    var current = null;      // titik yang sedang ditatap: target, onset, sampel
    var lastGazeAt = 0;
    var iv = null;
    var cancelled = false;
    clearValPoints(stage);

    if (gazer) {
      gazer.onGaze(function (data) {
        monitorHead(data);
        devTap(data);
        if (!current || !data || data.x == null) return;
        var now = performance.now();
        lastGazeAt = now;
        if (now - current.onset < VAL_SETTLE_MS) return;
        current.samples.push([data.x, data.y]);
        var h = headPose(data);
        if (h) current.poses.push(h);
      });
    }

    function nextPoint() {
      if (cancelled) return;
      clearValPoints(stage);
      if (i >= VAL_POSITIONS.length) {
        current = null;
        if (gazer) gazer.offGaze();
        onDone(results);
        return;
      }
      var pt = document.createElement("div");
      pt.className = "val-point cal-mascot cal-mascot--validate pop";
      pt.textContent = VAL_MASCOTS[i % VAL_MASCOTS.length];
      pt.style.left = VAL_POSITIONS[i][0] + "%";
      pt.style.top = VAL_POSITIONS[i][1] + "%";
      stage.appendChild(pt);
      current = { target: stagePointXY(stage, VAL_POSITIONS[i]), onset: performance.now(), samples: [], poses: [] };
      iv = setInterval(function () {
        var elapsed = performance.now() - current.onset;
        var remain = Math.ceil((VAL_SAMPLE_MS - elapsed) / 1000);
        statusEl.textContent = label + " (" + (i + 1) + "/" + VAL_POSITIONS.length +
          ") — anak MENATAP gambar, jangan klik. " + (remain > 0 ? remain + " dtk " : "") +
          (performance.now() - lastGazeAt < 300 ? "• gaze terbaca" : "• menunggu gaze…");
        if (elapsed >= VAL_SAMPLE_MS) {
          clearInterval(iv);
          iv = null;
          var st = pointStats(current.target, current.samples);
          st.head = meanPose(current.poses);
          st.samples = current.samples;   // hanya di memori, untuk peta validasi mode developer
          results.push(st);
          i++;
          nextPoint();
        }
      }, 100);
    }
    statusEl.textContent = label + " — minta anak menatap gambar yang muncul…";
    var startTimer = setTimeout(nextPoint, 800);
    return function cancel() {
      cancelled = true;
      clearTimeout(startTimer);
      if (iv) clearInterval(iv);
      current = null;
      if (gazer) gazer.offGaze();
      clearValPoints(stage);
    };
  }

  // Statistik satu titik (px). error = rata-rata jarak tiap sampel ke target
  // (metrik di literatur WebGazer, dipakai untuk ambang); akurasi = jarak pusat
  // sebaran sampel ke target; presisi = RMS jarak sampel ke pusatnya.
  function pointStats(target, samples) {
    var n = samples.length;
    var st = { x: Math.round(target.x), y: Math.round(target.y), n: n, error: null, accuracy: null, precision: null };
    if (n < MIN_VAL_SAMPLES) return st;
    var cx = 0, cy = 0, sumDist = 0, sumSq = 0;
    samples.forEach(function (s) {
      var dx = s[0] - target.x, dy = s[1] - target.y;
      sumDist += Math.sqrt(dx * dx + dy * dy);
      cx += s[0]; cy += s[1];
    });
    cx /= n; cy /= n;
    samples.forEach(function (s) {
      var dx = s[0] - cx, dy = s[1] - cy;
      sumSq += dx * dx + dy * dy;
    });
    var ax = cx - target.x, ay = cy - target.y;
    st.error = sumDist / n;
    st.accuracy = Math.sqrt(ax * ax + ay * ay);
    st.precision = Math.sqrt(sumSq / n);
    st.meanX = cx;
    st.meanY = cy;
    return st;
  }

  // Titik dengan sampel < MIN_VAL_SAMPLES (wajah/mata hilang) tidak sah dan tidak
  // ikut dirata-rata.
  function summarizeValidation(results) {
    var valid = results.filter(function (r) { return r.error != null; });
    function mean(key) {
      return Math.round(valid.reduce(function (a, r) { return a + r[key]; }, 0) / valid.length);
    }
    return {
      points: results, valid: valid.length, total: results.length,
      error: valid.length ? mean("error") : null,
      accuracy: valid.length ? mean("accuracy") : null,
      precision: valid.length ? mean("precision") : null,
      head: meanPose(results.map(function (r) { return r.head; }).filter(Boolean))
    };
  }

  // Pergeseran (drift) = rata-rata jarak pusat gaze validasi akhir ke pusat gaze
  // validasi awal di titik yang sama (hanya titik yang sah di keduanya).
  function driftBetween(pre, post) {
    if (!pre || !post || !pre.points || !post.points) return null;
    var d = [];
    post.points.forEach(function (p, k) {
      var q = pre.points[k];
      if (p.error == null || !q || q.error == null || q.meanX == null) return;
      var dx = p.meanX - q.meanX, dy = p.meanY - q.meanY;
      d.push(Math.sqrt(dx * dx + dy * dy));
    });
    return d.length ? Math.round(d.reduce(function (a, b) { return a + b; }, 0) / d.length) : null;
  }

  // Lolos = semua titik sah DAN error <= PASS_THRESHOLD. Keputusan SELALU dari server
  // (protocol.evaluate_calibration): lolos / ulang (percobaan 1..maks-1) / dihentikan
  // (percobaan ke-maks). Tidak ada keputusan lokal: tanpa catatan kalibrasi di server,
  // rekaman sesi akan ditolak saat diunggah, jadi anak tidak boleh lanjut ke stimulus.
  var pendingCal = null;   // percobaan yang belum terkonfirmasi tersimpan di server

  function finishValidation(results) {
    calState.phase = "done";
    calState.cancelValidation = null;
    setMeasuring(false);
    stopHeadMonitor();
    var v = summarizeValidation(results);
    var valid = results.filter(function (r) { return r.error != null; });
    v.correctionX = 0;
    v.correctionY = 0;
    v.correctionApplied = false;
    var complete = v.total > 0 && v.valid === v.total;
    if (complete && v.error != null && v.error <= PASS_THRESHOLD && gazer && gazer.isReal()) {
      valCorrection = {
        x: valid.reduce(function (sum, r) { return sum + r.x - r.meanX; }, 0) / valid.length,
        y: valid.reduce(function (sum, r) { return sum + r.y - r.meanY; }, 0) / valid.length,
        source: "validasi"
      };
      v.correctionX = Math.round(valCorrection.x);
      v.correctionY = Math.round(valCorrection.y);
      v.correctionApplied = true;
    } else {
      valCorrection = { x: 0, y: 0, source: "tidak ada" };
    }
    gazeCorrection = { x: valCorrection.x, y: valCorrection.y, source: valCorrection.source };
    if (session) session.validation = v;   // ikut tercatat di header CSV
    devState.valMap = results;
    if (devMode) drawValidationMap($("calStage"), results, "validasi");
    updateDevUI();
    $("calErr").textContent = v.error != null ? v.error : "n/a";
    $("next2").disabled = true;
    $("recal").hidden = true;
    $("calStatus").textContent = "Menyimpan hasil percobaan kalibrasi ke server…";

    pendingCal = {
      v: v,
      body: {
        attempt: server.attemptsUsed + 1,
        // id unik percobaan: kiriman ulang tidak dihitung sebagai percobaan baru di server
        client_attempt_id: randomId(),
        error_px: v.error, accuracy_px: v.accuracy, precision_px: v.precision,
        valid_points: v.valid, total_points: v.total,
        simulated: !(gazer && gazer.isReal()),
        distance_cm_est: distanceFromIod(headRef && headRef.iod)
      }
    };
    sendCalibrationAttempt();
  }

  function sendCalibrationAttempt() {
    if (!pendingCal || !session) return;
    var p = pendingCal;
    $("calRetrySave").hidden = true;
    $("calStatus").textContent = "Menyimpan hasil percobaan kalibrasi ke server…";
    api("POST", sessionUrl("calibration"), p.body).then(function (res) {
      if (pendingCal !== p) return;   // sudah diganti percobaan lain
      pendingCal = null;
      showCalibrationDecision(p.v, res);
    }).catch(function (err) {
      if (pendingCal !== p) return;
      var box = $("calResult");
      box.hidden = false;
      if (isRetryable(err)) {
        // Jangan lanjut tanpa catatan server. Data percobaan tetap di halaman; kirim ulang.
        box.className = "cal-result cal-result--ulang";
        box.innerHTML = "<strong>Hasil kalibrasi belum tersimpan</strong>: " + escapeHtml(err.message) +
          ". Anak boleh istirahat sebentar (tetap di posisi). Tekan <em>Coba simpan lagi</em>; hasil percobaan ini tidak hilang.";
        $("calStatus").textContent = "Menunggu koneksi ke server…";
        $("calRetrySave").hidden = false;
        toast("Hasil kalibrasi belum tersimpan: " + err.message);
      } else {
        // Ditolak server (mis. sesi sudah dihentikan/dibatalkan, jatah percobaan habis).
        pendingCal = null;
        box.className = "cal-result cal-result--dihentikan";
        box.innerHTML = "<strong>Percobaan ditolak server</strong>: " + escapeHtml(err.message);
        $("calStatus").textContent = "Sesi tidak bisa dilanjutkan. Mulai sesi baru dari tahap 1.";
        server.stopped = true;
        stopSessionAfterCalibration({ attempt: server.attemptsUsed, threshold_px: PASS_THRESHOLD }, err.message);
      }
    });
  }
  $("calRetrySave").addEventListener("click", sendCalibrationAttempt);

  // Notifikasi kalibrasi: angka + batas, dan apa yang boleh dilakukan berikutnya.
  function showCalibrationDecision(v, d) {
    server.attemptsUsed = d.attempts_used;
    (session.calHistory = session.calHistory || []).push({ attempt: d.attempt, error: v.error, valid: v.valid, total: v.total, pass: d.pass });
    $("calAttempt").textContent = d.attempt;
    var stats = v.error != null
      ? "error " + v.error + " px (batas ≤ " + d.threshold_px + " px; akurasi " + v.accuracy + " px, presisi " + v.precision + " px; " + v.valid + "/" + v.total + " titik sah)"
      : "error tidak terukur (batas ≤ " + d.threshold_px + " px)";
    var box = $("calResult");
    box.hidden = false;
    box.className = "cal-result cal-result--" + d.outcome;
    if (d.pass) {
      var correctionText = v.correctionApplied
        ? " Koreksi bias awal: " + describeShift(v.correctionX, v.correctionY) + " (diperbarui oleh fiksasi sebelum stimulus)."
        : (gazer && gazer.isReal() ? "" : " Mode simulasi: koreksi offset tidak diterapkan.");
      box.innerHTML = "<strong>✓ Kalibrasi lolos</strong> (percobaan " + d.attempt + " dari " + d.max_attempts + "): " + escapeHtml(stats) + "." + escapeHtml(correctionText);
      $("calStatus").textContent = "Kalibrasi lolos. Silakan lanjut ke screening.";
      $("next2").disabled = false;
      toast("Kalibrasi lolos (" + v.error + " px ≤ " + d.threshold_px + " px)");
    } else if (d.can_retry) {
      box.innerHTML = "<strong>Belum lolos</strong> (percobaan " + d.attempt + " dari " + d.max_attempts + "): " + escapeHtml(stats) + ". " +
        escapeHtml(d.reason || "") + " Periksa posisi duduk dan pencahayaan, lalu ulangi kalibrasi. Sisa " + (d.max_attempts - d.attempt) + " percobaan.";
      $("calStatus").textContent = "Kalibrasi belum lolos. Ulangi kalibrasi.";
      $("recal").hidden = false;
      toast("Kalibrasi belum lolos — ulangi (sisa " + (d.max_attempts - d.attempt) + ")");
    } else {
      box.innerHTML = "<strong>Sesi dihentikan</strong>: kalibrasi gagal " + d.attempt + " kali. " + escapeHtml(stats) + ". " + escapeHtml(d.reason || "");
      $("calStatus").textContent = "Kalibrasi gagal " + d.attempt + " kali. Sesi dihentikan dan dicatat.";
      server.stopped = true;
      stopSessionAfterCalibration(d);
    }
  }

  function stopSessionAfterCalibration(d, rejected) {
    abortCalibration();
    if (gazer && gazer.isStarted()) { gazer.offGaze(); gazer.pause(); }
    showBlocker((rejected
      ? "Server menolak percobaan kalibrasi: " + rejected + "."
      : "Kalibrasi gagal " + d.attempt + " kali (batas error ≤ " + d.threshold_px + " px). Sesi dihentikan dan tercatat di riwayat.") +
      " Bila memungkinkan, coba lagi di lain waktu sebagai sesi baru untuk subjek yang sama (" + session.pid + ").",
      "Sesi dihentikan");
    $("etRestore").hidden = true;
    $("etRecal").hidden = true;
    $("etDone").hidden = false;
  }

  // Hentikan percobaan kalibrasi yang sedang berjalan (titik, validasi, pratinjau).
  function abortCalibration() {
    stopDistanceReadout();
    closePlayground();
    if (calState.cancelValidation) { calState.cancelValidation(); calState.cancelValidation = null; }
    clearCalPoints();
    clearValPoints($("calStage"));
    document.body.classList.remove("et-positioning");
    hideTrackerPreview();
    setMeasuring(false);
    stopHeadMonitor();
    $("calBeginPoints").hidden = true;
  }

  function startCalibrationFlow() {
    // Setiap percobaan wajib tercatat di server (jatah percobaan & bahan justifikasi
    // ambang), jadi percobaan baru menunggu percobaan sebelumnya tersimpan.
    if (pendingCal) {
      $("etBlocker").hidden = true;
      $("calRetrySave").hidden = false;
      toast("Simpan dulu hasil percobaan kalibrasi sebelumnya (Coba simpan lagi).");
      return;
    }
    // Kalibrasi HANYA di sesi layar penuh (geometrinya = geometri tes), termasuk
    // "Ulangi kalibrasi" setelah pemeriksa sempat kembali ke formulir.
    if (!etSession.active) enterSession();
    if (!sessionLayoutOk()) {
      exitSession();
      $("calStatus").textContent = "Tampilan sesi layar penuh tidak termuat (kemungkinan css/style.css versi lama " +
        "tersimpan di cache browser). Tekan Ctrl+Shift+R untuk memuat ulang halaman, lalu mulai kalibrasi lagi.";
      toast("Kalibrasi dibatalkan — muat ulang halaman dengan Ctrl+Shift+R");
      return;
    }
    if (server.attemptsUsed >= MAX_ATTEMPTS) {
      showBlocker("Batas " + MAX_ATTEMPTS + " percobaan kalibrasi sudah terpakai, jadi kalibrasi tidak bisa diulang. " +
        "Sesi ini dihentikan; jalankan sesi baru untuk subjek yang sama bila perlu.", "Sesi dihentikan");
      $("etRestore").hidden = true; $("etRecal").hidden = true; $("etDone").hidden = false;
      server.stopped = true;
      cancelServerSession("kalibrasi perlu diulang tetapi batas percobaan habis");
      return;
    }
    // Tiap subjek/percobaan: WebGazer aktif, model dikosongkan, geometri dikunci ulang.
    abortCalibration();
    devState.valMap = null;
    clearDevCanvas($("calStage"));
    resumeTracking();
    if (gazer) gazer.clearData();
    valCorrection = { x: 0, y: 0, source: "tidak ada" };
    gazeCorrection = { x: 0, y: 0, source: "tidak ada" };
    headRef = null;
    etSession.geo = null;
    // Semua sampel kalibrasi harus muat di window regresi. Kalau tidak, sampel
    // awal tertimpa diam-diam dan kalibrasinya tidak valid.
    var needed = CAL_POSITIONS.length * CLICKS_PER_POINT;
    var capacity = gazer && gazer.isReal() ? gazer.sampleCapacity() : needed;
    if (capacity < needed) {
      $("calStatus").textContent = "Kalibrasi tidak bisa dijalankan: window sampel WebGazer " +
        (capacity < 0 ? "tidak terbaca" : "hanya " + capacity) + " (butuh " + needed +
        "). Pastikan assets/webgazer.js versi 3.5.3.";
      toast("Kalibrasi tidak valid — lihat pesan di bawah panggung");
      return;
    }
    // Model baru dikosongkan: screening hanya boleh lanjut setelah validasi ulang.
    $("next2").disabled = true;
    $("recal").hidden = true;
    $("calOverlay").hidden = true;
    $("calMeta").hidden = false;
    $("calAttempt").textContent = server.attemptsUsed + 1;
    $("calResult").hidden = true;
    $("calDone").textContent = "0";
    $("calErr").textContent = "—";
    if (session) session.validation = null;
    startPositioning();
  }

  // Fase atur posisi: pratinjau kamera besar di tengah layar + kotak umpan balik,
  // HANYA sebelum titik kalibrasi.
  function startPositioning() {
    calState.phase = "position";
    updateDevUI();
    document.body.classList.add("et-positioning");
    if (gazer) {
      gazer.showVideo(wgPrefs.showVideo);
      gazer.showFaceOverlay(true);
      gazer.showFaceFeedbackBox(true);
    }
    $("calBeginPoints").hidden = false;
    startDistanceReadout();
    $("calStatus").textContent = (gazer && gazer.isReal()
      ? "ATUR POSISI — kedua mata anak di dalam kotak pratinjau sampai kotaknya HIJAU (merah = di luar kotak), " +
        "jarak 50–70 cm, kamera sejajar mata. Setelah ini laptop/kamera jangan digeser atau dimiringkan, dan " +
        "posisi duduk anak dipertahankan sampai tes selesai."
      : "Mode simulasi (webgazer.js tidak ter-load). Klik \"Mulai titik kalibrasi\".") +
      (document.fullscreenElement ? "" : " Layar penuh TIDAK aktif — jangan ubah ukuran jendela selama sesi.");
  }

  function beginCalibrationPoints() {
    stopDistanceReadout();
    document.body.classList.remove("et-positioning");
    $("calBeginPoints").hidden = true;
    hideTrackerPreview();
    ensureFullscreen(function () {
      etSession.geo = currentGeo();   // geometri kalibrasi = geometri validasi & tes
      $("calStatus").textContent = calInstruction();
      buildCalPoints(onCalibrationPointsDone);
    });
  }
  $("calBeginPoints").addEventListener("click", beginCalibrationPoints);

  function onCalibrationPointsDone() {
    clearCalPoints();
    if (gazer && gazer.isReal()) {
      headRef = gazer.referencePose();
      calState.phase = "validate";
      setMeasuring(true);
      startHeadMonitor();
      calState.cancelValidation = runValidation($("calStage"), $("calStatus"), "VALIDASI", finishValidation);
    } else {
      // Simulasi: beri error acak yang masuk akal.
      var e = 55 + Math.random() * 70;
      finishValidation([{ x: 0, y: 0, n: 30, error: e, accuracy: e * 0.7, precision: e * 0.5, meanX: 0, meanY: 0 }]);
    }
  }

  $("startCal").addEventListener("click", function () {
    $("startCal").disabled = true;
    $("startCal").textContent = "Menyiapkan kamera…";
    enterSession();   // layar penuh harus diminta langsung dari klik ini
    // begin() WebGazer (async). Kamera minta izin di sini.
    var ready = gazer
      ? gazer.init({
          sampleWindow: CAL_POSITIONS.length * CLICKS_PER_POINT,
          showVideo: wgPrefs.showVideo,
          videoW: 360, videoH: 270,   // = ukuran pratinjau di fase atur posisi (CSS)
          // Titik gaze WebGazer tidak pernah ditampilkan (anak akan mengikutinya);
          // pemeriksa memantau posisi lewat kotak umpan balik di fase atur posisi.
          showPredictionPoints: false,
          showFaceOverlay: true,
          showFaceFeedbackBox: true,
          kalman: true
        })
      : Promise.resolve(false);

    calBeginPromise = ready.then(function (real) {
      $("startCal").disabled = false;
      $("startCal").textContent = "Mulai kalibrasi";
      if (real && gazer && !gazer.compatible()) {
        toast("Browser mungkin tidak sepenuhnya didukung WebGazer.");
      }
      startCalibrationFlow();
    }).catch(function (e) {
      exitSession();
      $("startCal").disabled = false;
      $("startCal").textContent = "Mulai kalibrasi";
      toast("Gagal mengakses kamera: " + (e && e.message ? e.message : "izin ditolak"));
    });
  });

  $("recal").addEventListener("click", function () {
    if (server.attemptsUsed >= MAX_ATTEMPTS) {
      toast("Batas " + MAX_ATTEMPTS + " percobaan kalibrasi sudah terpakai.");
      return;
    }
    startCalibrationFlow();   // kalibrasi lama dihapus di dalamnya (clearData)
  });
  $("etDone").addEventListener("click", function () {
    exitSession();
    window.location.href = sessionUrl("result") || URLS.history;
  });

  $("next2").addEventListener("click", function () {
    // (Listener mouse WebGazer sudah dilepas sejak begin(), jadi gaze murni dari mata.)
    closePlayground();
    hideTrackerPreview();
    enterSession(function () {
      setStep(3);
      if (!geometryOk()) {
        showBlocker("Ukuran layar berbeda dari saat kalibrasi. Kembalikan ke layar penuh, atau ulangi kalibrasi.");
      }
    });
  });

  // ======================================================================
  // Tahap 3: TES + PEREKAMAN GAZE (setGazeListener WebGazer asli)
  // ----------------------------------------------------------------------
  // Urutan: FIKSASI (titik tengah, pemeriksa konfirmasi anak menatap) ->
  // STIMULUS (direkam) -> VALIDASI AKHIR (5 titik yang sama dengan validasi awal,
  // untuk mengukur pergeseran). Semua sampel dicatat, termasuk saat wajah
  // tidak terdeteksi (valid=0), lengkap dengan pose kepala per sampel.
  // Pause/Resume memakai webgazer.pause()/resume(); durasi jeda tidak
  // dihitung ke dalam t supaya linimasa tetap akurat.
  // ======================================================================
  function elapsedMs() {
    if (!testState.running) return 0;
    var base = performance.now() - testState.start - testState.pausedAccum;
    if (testState.paused) base -= (performance.now() - testState.pauseStart);
    return base;
  }
  function stimElapsedSec() {
    if (testState.stimStartMs == null) return 0;
    return Math.max(0, (elapsedMs() - testState.stimStartMs) / 1000);
  }

  function resetTestUI() {
    discardVideo();
    if (testState.cancelPost) { testState.cancelPost(); testState.cancelPost = null; }
    if (fixState) { clearTimeout(fixState.timer); fixState = null; }
    testState.running = false;
    testState.paused = false;
    testState.pausedAccum = 0;
    testState.phase = "idle";
    if (testState.tick) { clearInterval(testState.tick); testState.tick = null; }
    if (gazer) gazer.offGaze();
    stopHeadMonitor();
    setMeasuring(false);
    $("testTime").textContent = "0.0";
    $("testSamples").textContent = "0";
    $("testFps").textContent = "—";
    $("testProgress").style.width = "0";
    $("testProgressWrap").hidden = true;
    $("startTest").hidden = false;
    $("startTest").textContent = "▶ Mulai tes";
    $("back3").hidden = false;
    ["fixConfirm", "fixSkip", "pauseTest", "stopTest", "postSkip", "next3"].forEach(function (id) { $(id).hidden = true; });
    $("fixTarget").hidden = true;
    $("videoStage").classList.remove("is-calib");
    $("testStatus").textContent = "";
    $("gazeDot").style.display = "none";
    drawAoiOverlay(false);
    clearDevCanvas($("videoStage"));
    showStimLayer("none");
  }

  // Petakan koordinat viewport -> relatif panggung video (untuk titik overlay).
  function mapToStage(vx, vy) {
    var r = $("videoStage").getBoundingClientRect();
    return { x: vx - r.left, y: vy - r.top };
  }

  // ======================================================================
  // AOI (Area of Interest)
  // ----------------------------------------------------------------------
  // Paradigma sosial-vs-geometris: panggung dibagi dua vertikal. Sisi sosial
  // (kiri/kanan) ditentukan server per sesi supaya seimbang antar anak.
  // Koordinat AOI disimpan RELATIF PANGGUNG (px) + ukuran panggung, supaya
  // backend bisa memetakan gaze (yang juga relatif panggung) ke AOI, lalu
  // menghitung SPI, TFF, fiksasi, dll. Frontend TIDAK menghitung biomarker.
  // ======================================================================
  function socialSide() { return session && session.socialSide === "kanan" ? "kanan" : "kiri"; }

  // Geometri AOI dalam px relatif panggung video saat ini.
  function aoiGeometry() {
    var r = $("videoStage").getBoundingClientRect();
    var w = Math.round(r.width), h = Math.round(r.height);
    var half = Math.round(w / 2);
    var left = { x: 0, y: 0, w: half, h: h }, right = { x: half, y: 0, w: w - half, h: h };
    var kiri = socialSide() === "kiri";
    return { stageW: w, stageH: h, side: socialSide(),
             social: kiri ? left : right, geometric: kiri ? right : left };
  }

  // Tentukan AOI sebuah titik (relatif panggung).
  function classifyAOI(sx, sy, geo) {
    function inBox(b) { return sx >= b.x && sx < b.x + b.w && sy >= b.y && sy < b.y + b.h; }
    if (inBox(geo.social)) return "social";
    if (inBox(geo.geometric)) return "geometric";
    return "outside";
  }

  // Garis pembatas AOI + label: hanya mode uji coba (titik pandangan dinyalakan),
  // karena garis & teks di atas stimulus ikut terlihat anak.
  function drawAoiOverlay(show) {
    var stage = $("videoStage");
    var ov = document.getElementById("aoiOverlay");
    if (!show) { if (ov) ov.remove(); return; }
    if (!ov) {
      ov = document.createElement("div");
      ov.id = "aoiOverlay";
      ov.className = "aoi-overlay";
      stage.appendChild(ov);
    }
    var kiri = socialSide() === "kiri";
    ov.innerHTML =
      '<div class="aoi-divider"></div>' +
      '<span class="aoi-label aoi-label--left">AOI ' + (kiri ? "Sosial" : "Geometris") + '</span>' +
      '<span class="aoi-label aoi-label--right">AOI ' + (kiri ? "Geometris" : "Sosial") + '</span>';
  }

  // ---------- Video stimulus ----------
  // Satu video: intro (penarik perhatian di tengah, tidak dihitung biomarker) lalu
  // split-screen sosial vs geometris. Tanpa file video: placeholder dengan durasi baku.
  var STIM = CFG.stimulus || {};
  function hasSrc(v) { return !!(v && v.getAttribute("src")); }
  function mediaDuration(v) { return hasSrc(v) && isFinite(v.duration) && v.duration > 0 ? v.duration : null; }
  function setVideoSrc(v, url, mirror) {
    v.classList.toggle("is-mirrored", !!(url && mirror));
    if (!url) {
      if (hasSrc(v)) { v.removeAttribute("src"); v.load(); }
      return;
    }
    if (v.getAttribute("src") !== url) { v.src = url; v.load(); }
  }
  function setupStimulus() {
    var main = (session && session.mainVideo) || { url: STIM.mainUrl || null, mirror: false };
    setVideoSrc($("introVideo"), STIM.introUrl || null, false);
    setVideoSrc($("stimVideo"), main.url || null, main.mirror);
    testState.stimFile = main.url ? String(main.url).split("?")[0].split("/").pop() : "";
    testState.stimMirrored = !!(main.url && main.mirror);
  }
  // Lapisan yang tampil di panggung: "intro", "main", atau "none" (placeholder bawaan).
  function showStimLayer(which) {
    var iv = $("introVideo"), mv = $("stimVideo");
    iv.hidden = !(which === "intro" && hasSrc(iv));
    mv.hidden = !(which === "main" && hasSrc(mv));
    if (which !== "intro") { try { iv.pause(); } catch (e) {} }
    if (which !== "main") { try { mv.pause(); } catch (e) {} }
    var ph = $("videoPh"), show = which === "none" || (which === "intro" ? !hasSrc(iv) : !hasSrc(mv));
    ph.hidden = !show;
    $("vpTitle").textContent = which === "intro" ? "Intro (placeholder)" : "Slot video stimulus";
    $("vpSub").textContent = which === "intro"
      ? "File intro.mp4 belum ada — layar tunggu " + introDurationSec() + " detik"
      : hasSrc(mv) ? "Video stimulus siap" : "Placeholder — file utama.mp4 belum ada";
  }
  function activeVideo() {
    if (testState.phase === "intro") return hasSrc($("introVideo")) ? $("introVideo") : null;
    if (testState.phase === "stimulus") return hasSrc($("stimVideo")) ? $("stimVideo") : null;
    return null;
  }
  function introDurationSec() { return mediaDuration($("introVideo")) || STIM.introSec || 10; }
  function testDurationSec() { return mediaDuration($("stimVideo")) || STIM.mainSec || testState.videoDummySec; }
  function introElapsedSec() {
    if (testState.introStartMs == null) return 0;
    var end = testState.stimStartMs != null ? testState.stimStartMs : elapsedMs();
    return Math.max(0, (end - testState.introStartMs) / 1000);
  }
  function videoTimeAt(t, phase) {
    var v = phase === "intro" ? $("introVideo") : $("stimVideo");
    if (mediaDuration(v) != null) return +v.currentTime.toFixed(3);
    var start = phase === "intro" ? testState.introStartMs : testState.stimStartMs;
    return +((t - start) / 1000).toFixed(3);
  }

  // ======================================================================
  // Rekaman video webcam (hanya bila orang tua setuju, dicentang per sesi)
  // ----------------------------------------------------------------------
  // Merekam stream kamera yang sama dengan WebGazer, dari awal fiksasi sampai akhir
  // stimulus. Jeda tes ikut menjeda rekaman, jadi detik video sejajar dengan jam t_ms
  // di CSV: t_ms = startMs + detik_video * 1000. Diunggah SETELAH CSV; gagal di sini
  // tidak memengaruhi data gaze.
  // ======================================================================
  var VCFG = CFG.video || {};
  var rec = null;
  function videoWanted() { return !!(session && session.videoConsent) && typeof window.MediaRecorder === "function"; }
  function stopTracks(stream) { if (stream) stream.getTracks().forEach(function (tr) { tr.stop(); }); }
  function cameraStream() {
    var feed = document.getElementById("webgazerVideoFeed");
    var s = feed && feed.srcObject;
    if (s && s.getVideoTracks && s.getVideoTracks().some(function (tr) { return tr.readyState === "live"; })) {
      return Promise.resolve({ stream: s, own: false });
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return Promise.reject(new Error("kamera tidak tersedia"));
    return navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 640 }, height: { ideal: 480 } }, audio: false })
      .then(function (st) { return { stream: st, own: true }; });
  }
  function pickVideoMime() {
    var c = ["video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm", "video/mp4"];
    for (var i = 0; i < c.length; i++) { try { if (MediaRecorder.isTypeSupported(c[i])) return c[i]; } catch (e) {} }
    return "";
  }
  function discardVideo() {
    if (!rec) return;
    var r = rec;
    rec = null;
    r.discarded = true;
    try { if (r.recorder && r.recorder.state !== "inactive") r.recorder.stop(); } catch (e) {}
    stopTracks(r.ownStream);
  }
  function startVideoRecording() {
    discardVideo();
    if (!videoWanted()) return;
    var r = { chunks: [], startMs: null, stopMs: null, mime: "", ownStream: null, blob: null, error: "",
              discarded: false, uploaded: false };
    r.done = new Promise(function (resolve) { r.resolve = resolve; });
    rec = r;
    cameraStream().then(function (cs) {
      if (r.discarded || !testState.running) { if (cs.own) stopTracks(cs.stream); r.resolve(); return; }
      if (cs.own) r.ownStream = cs.stream;
      var mime = pickVideoMime();
      var opts = { videoBitsPerSecond: (VCFG.kbps || 700) * 1000 };
      if (mime) opts.mimeType = mime;
      var m = new MediaRecorder(new MediaStream(cs.stream.getVideoTracks()), opts);
      r.recorder = m;
      r.mime = m.mimeType || mime || "video/webm";
      m.onstart = function () { r.startMs = elapsedMs(); if (testState.paused) { try { m.pause(); } catch (e) {} } };
      m.ondataavailable = function (e) { if (e.data && e.data.size) r.chunks.push(e.data); };
      m.onerror = function (e) { r.error = (e && e.error && e.error.message) || "galat perekam video"; };
      m.onstop = function () {
        stopTracks(r.ownStream);
        if (!r.discarded && r.chunks.length) r.blob = new Blob(r.chunks, { type: r.mime.split(";")[0] });
        r.resolve();
      };
      m.start(1000);
    }).catch(function (e) {
      r.error = (e && e.message) || String(e);
      r.resolve();
      toast("Video webcam tidak bisa direkam: " + r.error);
    });
  }
  function pauseVideoRecording(on) {
    var m = rec && rec.recorder;
    if (!m) return;
    try { if (on && m.state === "recording") m.pause(); else if (!on && m.state === "paused") m.resume(); } catch (e) {}
  }
  function stopVideoRecording() {
    if (!rec) return;
    if (!rec.recorder) {   // kamera belum siap saat tes berhenti: tidak ada video
      rec.discarded = true;
      return;
    }
    rec.stopMs = elapsedMs();
    try { if (rec.recorder.state !== "inactive") rec.recorder.stop(); } catch (e) {}
  }
  function uploadVideo() {
    var r = rec;
    if (!r) return Promise.resolve({ none: true });
    return r.done.then(function () {
      if (r.uploaded) return { ok: true };
      if (!r.blob) return { failed: r.error || "tidak ada data video" };
      var fd = new FormData();
      var ext = r.blob.type === "video/mp4" ? "mp4" : "webm";
      fd.append("video", r.blob, session.pid + "_sesi" + session.sessionNo + "_webcam." + ext);
      if (r.startMs != null) fd.append("start_offset_ms", String(Math.round(r.startMs)));
      if (r.startMs != null && r.stopMs != null) fd.append("duration_s", ((r.stopMs - r.startMs) / 1000).toFixed(2));
      return api("POST", sessionUrl("video"), fd).then(function () { r.uploaded = true; return { ok: true }; });
    });
  }

  function startTest() {
    if (!geometryOk()) {
      showBlocker("Ukuran layar berbeda dari saat kalibrasi. Kembalikan ke layar penuh, atau ulangi kalibrasi.");
      return;
    }
    resetTestUI();
    gazeData = [];
    // Mulai dari koreksi validasi awal; fiksasi sebelum stimulus bisa menggantinya.
    gazeCorrection = { x: valCorrection.x, y: valCorrection.y, source: valCorrection.source };
    testState.running = true;
    testState.paused = false;
    testState.pausedAccum = 0;
    testState.start = performance.now();
    testState.phase = "fixation";
    // Kunci geometri AOI & posisi panggung untuk rekaman ini.
    testState.aoi = aoiGeometry();
    var rect = $("videoStage").getBoundingClientRect();
    testState.stageRect = { x: rect.left, y: rect.top, w: rect.width, h: rect.height };
    // Dikunci per rekaman & dicatat di CSV: sesi dengan overlay terlihat bisa dieksklusi.
    testState.dotVisible = devMode;
    testState.fixation = null;
    testState.introStartMs = null;
    testState.stimStartMs = null;
    testState.headSamples = 0;
    testState.headWarnSamples = 0;
    testState.validCount = 0;
    testState.fpsCount = 0;
    testState.fpsWindowStart = performance.now();
    if (session) session.validationPost = null;
    $("startTest").hidden = true;
    $("back3").hidden = true;
    $("testProgressWrap").hidden = false;
    $("videoStage").classList.add("is-calib");
    setMeasuring(true);
    startHeadMonitor();

    if (gazer) {
      gazer.resume();
      gazer.onGaze(onTestGaze);
    }
    startVideoRecording();
    // Timer UI (durasi, progress, fps) terpisah dari arus gaze.
    testState.tick = setInterval(testTick, 100);
    runFixation(startIntro);
  }

  function onTestGaze(data, elapsed) {
    if (!testState.running || testState.paused) return;
    var phase = testState.phase;
    if (phase !== "fixation" && phase !== "intro" && phase !== "stimulus") return;
    var now = performance.now();
    var t = Math.round(elapsedMs());
    var ok = !!(data && data.x != null);
    var stim = phase === "stimulus";
    monitorHead(data);
    devTap(data);
    var row = {
      t: t, wg: elapsed != null ? Math.round(elapsed) : "", phase: phase === "fixation" ? "fiksasi" : phase,
      videoTime: phase === "fixation" ? "" : videoTimeAt(t, phase), valid: ok ? 1 : 0,
      x: "", y: "", sx: "", sy: "", aoi: "", hdx: "", hdy: "", hs: ""
    };
    var h = ok ? headPose(data) : null;
    if (h) {
      row.hdx = h.dx.toFixed(3);
      row.hdy = h.dy.toFixed(3);
      row.hs = h.scale.toFixed(3);
      if (stim) {
        testState.headSamples++;
        if (headMoved(h)) testState.headWarnSamples++;
      }
    }
    if (ok) {
      // Koordinat relatif panggung (dengan koreksi offset aktif) + klasifikasi AOI.
      var p = mapToStage(data.x + gazeCorrection.x, data.y + gazeCorrection.y);
      row.x = Math.round(data.x);
      row.y = Math.round(data.y);
      row.sx = Math.round(p.x);
      row.sy = Math.round(p.y);
      row.aoi = classifyAOI(p.x, p.y, testState.aoi);
      testState.lastGaze = data;
      if (fixState && fixState.confirmAt) {
        var dt = now - fixState.confirmAt;
        if (dt >= FIX_SKIP_MS && dt <= FIX_COLLECT_MS) fixState.samples.push([data.x, data.y]);
      }
      if (stim) {
        testState.validCount++;
        testState.fpsCount++;
        if (testState.dotVisible) {
          var gd = $("gazeDot");
          gd.style.left = p.x + "px";
          gd.style.top = p.y + "px";
        }
      }
    }
    gazeData.push(row);
  }

  // ---------- Fiksasi sebelum stimulus ----------
  // Penarik perhatian di tengah panggung. Pemeriksa mengonfirmasi saat anak
  // menatapnya; offset (target - pusat gaze) dipakai sebagai koreksi selama
  // stimulus bila datanya cukup & stabil. Ini mengukur bias SAAT ITU, termasuk
  // akibat posisi duduk yang berubah sejak kalibrasi (drift correction).
  var fixState = null;
  function runFixation(onDone) {
    var tgt = $("fixTarget");
    tgt.hidden = false;
    fixState = { center: pointViewportXY(tgt), confirmAt: null, confirmT: null, samples: [], awaiting: true, timer: null, onDone: onDone };
    $("fixConfirm").hidden = false;
    $("fixSkip").hidden = false;
    $("testStatus").textContent = "FIKSASI — tunggu anak menatap titik tengah, lalu klik \"Anak menatap titik\" (atau tekan Spasi).";
    fixState.timer = setTimeout(function () { endFixation("timeout (tanpa konfirmasi)"); }, FIX_TIMEOUT_MS);
  }
  function confirmFixation() {
    var f = fixState;
    if (!f || !f.awaiting) return;
    f.awaiting = false;
    f.confirmAt = performance.now();
    f.confirmT = Math.round(elapsedMs());
    clearTimeout(f.timer);
    $("fixConfirm").hidden = true;
    $("testStatus").textContent = "FIKSASI — merekam titik tengah…";
    f.timer = setTimeout(function () { endFixation("ok"); }, FIX_COLLECT_MS);
  }
  function endFixation(status) {
    var f = fixState;
    if (!f) return;
    fixState = null;
    clearTimeout(f.timer);
    $("fixTarget").hidden = true;
    $("fixConfirm").hidden = true;
    $("fixSkip").hidden = true;
    var res = { status: status, x: f.center.x, y: f.center.y, n: f.samples.length, accuracy: null,
                precision: null, offsetX: null, offsetY: null, confirmT: f.confirmT, applied: false };
    if (status === "ok") {
      var st = pointStats(f.center, f.samples);
      if (st.error == null) {
        res.status = "kurang data";
      } else {
        res.accuracy = st.accuracy;
        res.precision = st.precision;
        res.offsetX = f.center.x - st.meanX;
        res.offsetY = f.center.y - st.meanY;
        if (st.precision > FIX_MAX_RMS) {
          res.status = "tidak stabil";
        } else if (gazer && gazer.isReal()) {
          gazeCorrection = { x: res.offsetX, y: res.offsetY, source: "fiksasi" };
          res.applied = true;
        }
      }
    }
    testState.fixation = res;
    f.onDone();
  }
  $("fixConfirm").addEventListener("click", confirmFixation);
  $("fixSkip").addEventListener("click", function () { endFixation("dilewati pemeriksa"); });
  document.addEventListener("keydown", function (e) {
    if (e.code !== "Space" || !fixState || !fixState.awaiting) return;
    e.preventDefault();
    confirmFixation();
  });

  function playFromStart(v, onEnded) {
    if (!hasSrc(v)) return;
    v.onended = onEnded || null;
    try { v.currentTime = 0; } catch (e) {}
    var pr = v.play();
    if (pr && pr.catch) pr.catch(function () { toast("Video tidak bisa diputar otomatis — cek file stimulus."); });
  }

  // Intro: penarik perhatian di tengah layar sebelum split-screen. Direkam dengan
  // fase "intro" supaya bisa diperiksa, tapi tidak dihitung biomarker.
  function startIntro() {
    if (!testState.running) return;
    testState.phase = "intro";
    testState.introStartMs = elapsedMs();
    $("videoStage").classList.remove("is-calib");
    showStimLayer("intro");
    playFromStart($("introVideo"), function () { if (testState.phase === "intro" && !testState.paused) startStimulus(); });
    $("pauseTest").hidden = false;
    $("pauseTest").textContent = "⏸ Jeda";
    $("stopTest").hidden = false;
    $("testStatus").textContent = "INTRO — menarik perhatian anak ke tengah layar (" + Math.round(introDurationSec()) +
      " detik, tidak dihitung biomarker).";
  }

  function startStimulus() {
    if (!testState.running || testState.phase === "stimulus") return;
    testState.phase = "stimulus";
    testState.stimStartMs = elapsedMs();
    $("videoStage").classList.remove("is-calib");
    showStimLayer("main");
    drawAoiOverlay(testState.dotVisible);
    if (testState.dotVisible) $("gazeDot").style.display = "block";
    playFromStart($("stimVideo"), function () { if (testState.phase === "stimulus" && !testState.paused) stopTest(); });
    $("pauseTest").hidden = false;
    $("pauseTest").textContent = "⏸ Jeda";
    $("stopTest").hidden = false;
    var fx = testState.fixation;
    $("testStatus").textContent = "MEREKAM stimulus (sosial di " + socialSide() + "). Koreksi offset: " +
      (gazeCorrection.source === "tidak ada" ? "tidak ada"
        : describeShift(Math.round(gazeCorrection.x), Math.round(gazeCorrection.y)) + " (dari " + gazeCorrection.source + ")") +
      (fx && !fx.applied ? " • fiksasi: " + fx.status : "") + ".";
  }

  function testTick() {
    if (!testState.running || testState.paused) return;
    var sec = stimElapsedSec();
    $("testTime").textContent = sec.toFixed(1);
    $("testSamples").textContent = testState.validCount;
    var introDur = introDurationSec(), total = introDur + testDurationSec();
    var done = testState.phase === "intro" ? introElapsedSec() : testState.phase === "stimulus" ? introDur + sec : 0;
    $("testProgress").style.width = Math.min(100, (done / total) * 100) + "%";
    var now = performance.now();
    if (now - testState.fpsWindowStart >= 1000) {
      $("testFps").textContent = Math.round(testState.fpsCount * 1000 / (now - testState.fpsWindowStart));
      testState.fpsCount = 0;
      testState.fpsWindowStart = now;
    }
    if (testState.phase === "intro" && introElapsedSec() >= introDurationSec() + 0.25) startStimulus();
    else if (testState.phase === "stimulus" && sec >= testDurationSec() + 0.25) stopTest();
  }

  function pauseTest() {
    if (!testState.running || testState.paused || (testState.phase !== "stimulus" && testState.phase !== "intro")) return;
    testState.paused = true;
    testState.pauseStart = performance.now();
    if (gazer) gazer.pause();              // webgazer.pause()
    var v = activeVideo();
    if (v) { try { v.pause(); } catch (e) {} }
    pauseVideoRecording(true);
    $("pauseTest").textContent = "▶ Lanjut";
    $("gazeDot").style.display = "none";
    toast("Tes dijeda");
  }

  function resumeTest() {
    if (!testState.running || !testState.paused) return;
    if (!geometryOk()) { toast("Kembalikan layar penuh dulu sebelum melanjutkan."); return; }
    testState.pausedAccum += performance.now() - testState.pauseStart;
    testState.paused = false;
    if (gazer) gazer.resume();             // webgazer.resume()
    var v = activeVideo();
    if (v) { try { v.play(); } catch (e) {} }
    pauseVideoRecording(false);
    $("pauseTest").textContent = "⏸ Jeda";
    if (testState.dotVisible && testState.phase === "stimulus") $("gazeDot").style.display = "block";
    toast("Tes dilanjutkan");
  }

  function stopTest() {
    if (!testState.running) return;
    if (testState.phase === "intro") {
      // Belum ada data stimulus: tidak ada yang bisa diunggah, langsung siap rekam ulang.
      resetTestUI();
      $("testStatus").textContent = "Tes dihentikan saat intro (belum ada data stimulus). Klik Mulai tes untuk merekam ulang.";
      return;
    }
    var wasStimulus = testState.phase === "stimulus";
    stopVideoRecording();   // sebelum running=false: jam t_ms akhir rekaman
    testState.running = false;
    testState.paused = false;
    if (testState.tick) { clearInterval(testState.tick); testState.tick = null; }
    if (fixState) { clearTimeout(fixState.timer); fixState = null; }
    if (gazer) gazer.offGaze();
    showStimLayer("none");
    ["fixConfirm", "fixSkip", "pauseTest", "stopTest"].forEach(function (id) { $(id).hidden = true; });
    $("fixTarget").hidden = true;
    $("gazeDot").style.display = "none";
    drawAoiOverlay(false);
    // Tanpa toast saat lanjut ke validasi akhir: anak sedang diminta menatap titik.
    if (wasStimulus && geometryOk()) {
      startPostValidation();
    } else {
      toast("Perekaman selesai — " + testState.validCount + " sampel valid");
      finishTestUI();
    }
  }

  // ---------- Validasi akhir ----------
  // Titik yang sama dengan validasi awal, di panggung yang sama, segera setelah
  // stimulus: mengukur akurasi di akhir sesi dan pergeseran sejak validasi awal.
  function startPostValidation() {
    testState.phase = "postval";
    $("videoStage").classList.add("is-calib");
    $("postSkip").hidden = false;
    setMeasuring(true);
    startHeadMonitor();
    resumeTracking();   // bisa ter-pause bila tes dihentikan saat dijeda
    testState.cancelPost = runValidation($("videoStage"), $("testStatus"), "VALIDASI AKHIR", function (results) {
      testState.cancelPost = null;
      finishPostValidation(results);
    });
  }
  function finishPostValidation(results, skipped) {
    var post;
    if (results) {
      post = summarizeValidation(results);
      post.drift = driftBetween(session && session.validation, post);
    } else {
      post = { skipped: skipped };
    }
    if (session) session.validationPost = post;
    finishTestUI();
    if (devMode && results) drawValidationMap($("videoStage"), results, "validasi akhir");
  }
  function finishTestUI() {
    testState.phase = "done";
    setMeasuring(false);
    stopHeadMonitor();
    if (gazer) { gazer.offGaze(); gazer.pause(); }  // hentikan arus & prediksi
    $("videoStage").classList.remove("is-calib");
    $("postSkip").hidden = true;
    $("next3").hidden = false;
    $("back3").hidden = false;
    $("startTest").hidden = false;
    $("startTest").textContent = "▶ Rekam ulang";
    var post = session && session.validationPost;
    $("testStatus").textContent = !post ? "Perekaman selesai."
      : post.skipped ? "Validasi akhir " + post.skipped + "."
      : post.error == null ? "Validasi akhir tidak menangkap prediksi."
      : "Validasi akhir: error ~" + post.error + " px (" + post.valid + "/" + post.total +
        " titik sah); pergeseran sejak validasi awal ~" + (post.drift != null ? post.drift + " px" : "—") + ".";
  }
  $("postSkip").addEventListener("click", function () {
    if (testState.cancelPost) { testState.cancelPost(); testState.cancelPost = null; }
    finishPostValidation(null, "dilewati pemeriksa");
  });

  $("startTest").addEventListener("click", startTest);
  $("pauseTest").addEventListener("click", function () {
    if (testState.paused) resumeTest(); else pauseTest();
  });
  $("stopTest").addEventListener("click", stopTest);
  $("next3").addEventListener("click", function () {
    buildResultSummary();
    exitSession();
    setStep(4);
    uploadRecording();
  });

  // Tahap 4: hasil
  function stimulusRows() {
    return gazeData.filter(function (d) { return d.phase === "stimulus"; });
  }
  function fmtValidation(v) {
    return v && v.error != null
      ? v.error + " px (akurasi " + v.accuracy + " px, presisi " + v.precision + " px; " + v.valid + "/" + v.total + " titik sah)"
      : "—";
  }
  function headWarnPercent() {
    return testState.headSamples ? Math.round(100 * testState.headWarnSamples / testState.headSamples) : null;
  }

  function buildResultSummary() {
    var stim = stimulusRows();
    var valid = stim.filter(function (d) { return d.valid; });
    var dur = stim.length ? ((stim[stim.length - 1].t - stim[0].t) / 1000).toFixed(1) : "0.0";
    var fps = valid.length && dur > 0 ? Math.round(valid.length / dur) : 0;
    // Rincian AOI (DESKRIPTIF, bukan biomarker resmi). Biomarker SPI dihitung
    // di backend dari data mentah; ini sekadar pratinjau sebaran sampel.
    var nSoc = 0, nGeo = 0, nOut = 0;
    valid.forEach(function (d) {
      if (d.aoi === "social") nSoc++;
      else if (d.aoi === "geometric") nGeo++;
      else nOut++;
    });
    var nIn = nSoc + nGeo;
    var pct = function (n, d) { return d > 0 ? Math.round(n / d * 100) + "%" : "—"; };
    var post = session.validationPost, fx = testState.fixation, hw = headWarnPercent();
    var rows = [
      ["Kode subjek", session.pid + " (sesi ke-" + session.sessionNo + ")"],
      ["Usia", session.ageYears + " tahun · " + session.ageGroupLabel],
      ["Jenis kelamin", session.sex],
      ["Perkiraan jarak ke kamera", fmtDistance()],
      ["Sumber gaze", gazer && gazer.isReal() ? "WebGazer (kamera)" : "SIMULASI — bukan data mata asli"],
      ["Validasi awal", fmtValidation(session.validation)],
      ["Validasi akhir", !post ? "—" : post.skipped ? post.skipped
        : fmtValidation(post) + "; pergeseran " + (post.drift != null ? post.drift + " px" : "—")],
      ["Fiksasi", !fx ? "—" : fx.status + (fx.accuracy != null ? " (akurasi " + Math.round(fx.accuracy) + " px, presisi " + Math.round(fx.precision) + " px)" : "")],
      ["Koreksi offset", gazeCorrection.source === "tidak ada" ? "tidak ada"
        : describeShift(Math.round(gazeCorrection.x), Math.round(gazeCorrection.y)) + " (dari " + gazeCorrection.source + ")"],
      ["Kepala bergeser", hw == null ? "—" : hw + "% sampel stimulus"],
      ["Durasi stimulus", dur + " detik"],
      ["Sampel gaze valid", valid.length.toLocaleString("id-ID") + " dari " + stim.length.toLocaleString("id-ID") + " (" + pct(valid.length, stim.length) + ")"],
      ["Rata-rata sample rate", fps + " Hz"],
      ["Sampel di AOI sosial", nSoc.toLocaleString("id-ID") + " (" + pct(nSoc, nIn) + ")"],
      ["Sampel di AOI geometris", nGeo.toLocaleString("id-ID") + " (" + pct(nGeo, nIn) + ")"],
      ["Sampel di luar AOI", nOut.toLocaleString("id-ID")]
    ];
    var dl = $("resultSummary");
    dl.innerHTML = "";
    rows.forEach(function (r) {
      var div = document.createElement("div");
      div.className = "summary-row";
      div.innerHTML = "<dt>" + r[0] + "</dt><dd>" + r[1] + "</dd>";
      dl.appendChild(div);
    });
  }

  // Ringkasan + per titik satu validasi (awal/akhir) di header CSV.
  function pushValidation(lines, key, v) {
    lines.push("# " + key + "_titik_sah," + (v ? v.valid + "/" + v.total : ""));
    lines.push("# " + key + "_error_px," + (v ? rnd(v.error) : ""));
    lines.push("# " + key + "_akurasi_px," + (v ? rnd(v.accuracy) : ""));
    lines.push("# " + key + "_presisi_px," + (v ? rnd(v.precision) : ""));
    lines.push("# " + key + "_kepala_dx_dy_skala," + (v && v.head
      ? [v.head.dx.toFixed(3), v.head.dy.toFixed(3), v.head.scale.toFixed(3)].join(";") : ""));
    if (v) v.points.forEach(function (p) {
      lines.push("# " + key + "_titik," + [p.x, p.y, p.n, rnd(p.error), rnd(p.accuracy), rnd(p.precision),
        p.head ? p.head.dx.toFixed(3) : "", p.head ? p.head.dy.toFixed(3) : "", p.head ? p.head.scale.toFixed(3) : ""].join(";"));
    });
  }

  function buildCsv() {
    var lines = [];
    var geo = (testState && testState.aoi) || aoiGeometry();
    var g = etSession.geo, sr = testState.stageRect, fx = testState.fixation, post = session.validationPost;
    var cam = gazer && gazer.isReal() ? gazer.cameraInfo() : null;
    var hw = headWarnPercent();
    lines.push("# Atensio - rekaman gaze mentah");
    lines.push("# format_versi,2");
    lines.push("# kode_subjek," + session.pid);
    lines.push("# sesi_id," + session.uuid);
    lines.push("# sesi_ke," + session.sessionNo);
    lines.push("# usia_tahun," + session.ageYears);
    lines.push("# kelompok_usia," + session.ageGroup);
    lines.push("# jenis_kelamin," + session.sex);
    lines.push("# site," + (session.site || "").replace(/[\r\n,]/g, " "));
    lines.push("# operator," + (session.operator || "").replace(/[\r\n,]/g, " "));
    lines.push("# tanggal," + new Date(session.ts).toISOString());
    lines.push("# catatan," + (session.note || "").replace(/[\r\n,]/g, " "));
    // --- Sumber & kualitas data gaze (untuk kriteria inklusi/eksklusi offline) ---
    lines.push("# sumber_gaze," + (gazer && gazer.isReal() ? "webgazer-3.5.3" : "SIMULASI (titik acak - BUKAN data mata)"));
    lines.push("# overlay_uji_terlihat_saat_tes," + (testState.dotVisible ? "ya" : "tidak"));
    // --- Perangkat & geometri sesi (dikunci saat titik kalibrasi pertama) ---
    lines.push("# layar_penuh," + (g ? (g.fs ? "ya" : "tidak") : ""));
    lines.push("# viewport_px," + (g ? g.w + "x" + g.h : ""));
    lines.push("# layar_px," + screen.width + "x" + screen.height);
    lines.push("# device_pixel_ratio," + window.devicePixelRatio);
    lines.push("# panggung_viewport_xywh," + (sr ? [rnd(sr.x), rnd(sr.y), rnd(sr.w), rnd(sr.h)].join(";") : ""));
    lines.push("# interupsi_geometri," + etSession.interruptions);
    lines.push("# kamera," + (cam ? cam.width + "x" + cam.height + "@" + rnd(cam.frameRate) + "fps" : ""));
    lines.push("# webgazer," + (gazer && gazer.isReal()
      ? "3.5.3;ridge;window=" + gazer.sampleCapacity() + ";kalman=" + (gazer.kalmanOn() ? "ya" : "tidak") : ""));
    lines.push("# kalibrasi," + CAL_POSITIONS.length + " titik x " + CLICKS_PER_POINT + " klik");
    lines.push("# kalibrasi_ambang_px," + PASS_THRESHOLD);
    lines.push("# kalibrasi_maks_percobaan," + MAX_ATTEMPTS);
    lines.push("# kalibrasi_percobaan," + server.attemptsUsed);
    lines.push("# kalibrasi_riwayat_format,percobaan;error_px;titik_sah;titik_total;lolos");
    (session.calHistory || []).forEach(function (h) {
      lines.push("# kalibrasi_riwayat," + [h.attempt, rnd(h.error), h.valid, h.total, h.pass ? 1 : 0].join(";"));
    });
    // --- Perkiraan jarak mata-kamera (kasar; dari jarak antar-mata di gambar kamera) ---
    var dist = distanceInfo();
    lines.push("# jarak_estimasi_cm," + (dist.calib != null ? dist.calib.toFixed(1) : ""));
    lines.push("# jarak_estimasi_stimulus_cm," + (dist.stimulus != null ? dist.stimulus.toFixed(1) : ""));
    lines.push("# jarak_asumsi,hfov_deg=" + CFG.cameraHfovDeg + ";ipd_cm=" + CFG.childIpdCm +
      ";kamera_lebar_px=" + (dist.camW || "") + ";iod_acuan_px=" + (headRef ? headRef.iod.toFixed(1) : ""));
    // --- Posisi kepala (acuan = rata-rata saat klik kalibrasi; px gambar kamera) ---
    lines.push("# kepala_acuan_cx_cy_iod_px," + (headRef
      ? [headRef.cx.toFixed(1), headRef.cy.toFixed(1), headRef.iod.toFixed(1)].join(";") : ""));
    lines.push("# kepala_ambang_geser_iod," + HEAD_SHIFT_WARN);
    lines.push("# kepala_ambang_skala," + HEAD_SCALE_WARN);
    lines.push("# kepala_bergeser_persen_stimulus," + (hw == null ? "" : hw));
    // --- Validasi awal & akhir (5 titik baru, bukan titik kalibrasi) ---
    lines.push("# validasi_buang_awal_ms," + VAL_SETTLE_MS);
    lines.push("# validasi_titik_format,x;y;n;error_px;akurasi_px;presisi_px;kepala_dx;kepala_dy;kepala_skala");
    pushValidation(lines, "validasi", session.validation);
    lines.push("# validasi_akhir_status," + (!post ? "tidak dijalankan" : post.skipped ? post.skipped : "selesai"));
    pushValidation(lines, "validasi_akhir", post && !post.skipped ? post : null);
    lines.push("# validasi_akhir_pergeseran_px," + (post && post.drift != null ? post.drift : ""));
    // --- Fiksasi sebelum stimulus ---
    lines.push("# fiksasi_status," + (fx ? fx.status : "tidak dijalankan"));
    lines.push("# fiksasi_target_xy," + (fx ? rnd(fx.x) + ";" + rnd(fx.y) : ""));
    lines.push("# fiksasi_n," + (fx ? fx.n : ""));
    lines.push("# fiksasi_akurasi_px," + (fx ? rnd(fx.accuracy) : ""));
    lines.push("# fiksasi_presisi_px," + (fx ? rnd(fx.precision) : ""));
    lines.push("# fiksasi_offset_xy_px," + (fx && fx.offsetX != null ? rnd(fx.offsetX) + ";" + rnd(fx.offsetY) : ""));
    lines.push("# fiksasi_konfirmasi_t_ms," + (fx && fx.confirmT != null ? fx.confirmT : ""));
    // --- Koreksi offset yang dipakai untuk stage_x/stage_y/aoi saat stimulus ---
    lines.push("# koreksi_sumber," + gazeCorrection.source);
    lines.push("# koreksi_gaze_x_px," + rnd(gazeCorrection.x));
    lines.push("# koreksi_gaze_y_px," + rnd(gazeCorrection.y));
    lines.push("# koreksi_gaze_diterapkan," + (gazeCorrection.source !== "tidak ada" ? "ya" : "tidak"));
    lines.push("# catatan_koordinat,gaze_x/gaze_y mentah; stage_x/stage_y/aoi memakai koreksi yang aktif saat " +
      "sampel diambil (baris fiksasi: koreksi validasi awal; baris stimulus: koreksi_sumber)");
    // --- Geometri AOI (px, relatif panggung video). Dipakai backend untuk
    //     memetakan gaze -> AOI dan menghitung SPI/TFF/fiksasi/dll. ---
    // --- Stimulus: satu video = intro (fase "intro", tidak dihitung) + split-screen ---
    lines.push("# stimulus_format,intro+split_screen_1_video");
    lines.push("# stimulus_intro_file," + (hasSrc($("introVideo")) ? STIM.introUrl.split("?")[0].split("/").pop() : "placeholder"));
    lines.push("# stimulus_intro_detik," + (testState.introStartMs != null ? introElapsedSec().toFixed(2) : ""));
    lines.push("# stimulus_file," + (testState.stimFile || "placeholder"));
    lines.push("# stimulus_dicerminkan," + (testState.stimMirrored ? 1 : 0));
    lines.push("# stimulus_mulai_ms," + (testState.stimStartMs != null ? Math.round(testState.stimStartMs) : ""));
    lines.push("# video_webcam," + (rec && rec.recorder ? "direkam" : session && session.videoConsent ? "gagal" : "tanpa_persetujuan"));
    lines.push("# video_webcam_mulai_ms," + (rec && rec.startMs != null ? Math.round(rec.startMs) : ""));
    lines.push("# stimulus_durasi_file_detik," + (mediaDuration($("stimVideo")) != null ? mediaDuration($("stimVideo")).toFixed(2) : ""));
    lines.push("# aoi_koordinat,relatif_panggung_video_px");
    lines.push("# panggung_lebar," + geo.stageW);
    lines.push("# panggung_tinggi," + geo.stageH);
    lines.push("# aoi_sosial_sisi," + (geo.side || socialSide()));
    lines.push("# aoi_sosial_xywh," + geo.social.x + ";" + geo.social.y + ";" + geo.social.w + ";" + geo.social.h);
    lines.push("# aoi_geometris_xywh," + geo.geometric.x + ";" + geo.geometric.y + ";" + geo.geometric.w + ";" + geo.geometric.h);
    lines.push("");
    // t_ms = sejak mulai tes tanpa jeda; wg_ms = elapsedTime WebGazer (sejak begin,
    // diambil setelah frame kamera ditangkap); valid=0 -> wajah/prediksi tidak ada.
    // head_dx/head_dy/head_scale = pose kepala relatif acuan kalibrasi.
    lines.push("t_ms,wg_ms,fase,video_time_s,valid,gaze_x,gaze_y,stage_x,stage_y,aoi,head_dx,head_dy,head_scale");
    gazeData.forEach(function (d) {
      lines.push([d.t, d.wg, d.phase, d.videoTime, d.valid, d.x, d.y, d.sx, d.sy, d.aoi, d.hdx, d.hdy, d.hs].join(","));
    });
    return lines.join("\n");
  }

  // Export CSV sebagai file. Jalan normal saat file dibuka langsung di Chrome.
  // Kalau browser menolak unduhan (mis. mode tertentu), jatuh ke modal salin-manual.
  function downloadCsv(csv, filename) {
    try {
      var blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
      var url = URL.createObjectURL(blob);
      var a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
      return true;
    } catch (e) { return false; }
  }

  $("exportCsv").addEventListener("click", function () {
    if (!gazeData.length) { toast("Belum ada data gaze untuk diekspor"); return; }
    var csv = buildCsv();
    var fname = (session.pid || "atensio") + "_" + new Date(session.ts).toISOString().slice(0,10) + ".csv";
    if (downloadCsv(csv, fname)) {
      toast("CSV diunduh: " + fname);
    } else {
      showCsvModal(csv, session.pid);
    }
  });

  function showCsvModal(csv, pid) {
    var existing = $("csvModal");
    if (existing) existing.remove();
    var modal = document.createElement("div");
    modal.id = "csvModal";
    modal.style.cssText = "position:fixed;inset:0;z-index:200;display:grid;place-items:center;background:rgba(0,0,0,.5);padding:20px;";
    modal.innerHTML =
      '<div style="background:var(--surface);border:1px solid var(--border);border-radius:14px;max-width:560px;width:100%;padding:22px;box-shadow:var(--shadow-lg);">' +
        '<h3 style="font-family:var(--font-display);font-size:18px;margin-bottom:6px;">Data CSV</h3>' +
        '<p style="color:var(--fg-muted);font-size:13.5px;margin:0 0 12px;">Salin teks ini dan simpan sebagai <code>' + escapeHtml(pid) + '.csv</code>.</p>' +
        '<textarea readonly style="width:100%;height:200px;font-family:ui-monospace,monospace;font-size:12px;padding:10px;border:1px solid var(--border);border-radius:10px;background:var(--surface-2);color:var(--fg);resize:vertical;"></textarea>' +
        '<div style="display:flex;gap:10px;justify-content:flex-end;margin-top:14px;">' +
          '<button class="btn btn--ghost" id="csvClose">Tutup</button>' +
          '<button class="btn btn--primary" id="csvCopy">Salin</button>' +
        '</div>' +
      '</div>';
    document.body.appendChild(modal);
    modal.querySelector("textarea").value = csv;
    $("csvClose").addEventListener("click", function () { modal.remove(); });
    modal.addEventListener("click", function (e) { if (e.target === modal) modal.remove(); });
    $("csvCopy").addEventListener("click", function () {
      var ta = modal.querySelector("textarea");
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(csv).then(function () { toast("CSV disalin"); })
          .catch(function () { ta.select(); toast("Pilih teks lalu salin manual"); });
      } else {
        ta.select(); toast("Pilih teks lalu salin manual");
      }
    });
  }

  // Unggah CSV ke server: disimpan mentah di database + baris gaze, lalu biomarker
  // dihitung layanan scoring. Setelah berhasil -> halaman replay (sebelum hasil).
  function csvFilename() {
    return (session.pid || "atensio") + "_sesi" + session.sessionNo + "_" + new Date(session.ts).toISOString().slice(0, 10) + ".csv";
  }
  function uploadRecording() {
    if (!session || server.uploading) return;
    if (server.uploaded) { finishUpload(server.replayUrl || session.urls.replay_flow); return; }
    if (!gazeData.length) { toast("Belum ada data gaze"); return; }
    server.uploading = true;
    $("uploadState").className = "upload-state upload-state--busy";
    $("uploadState").textContent = "Menyimpan rekaman ke server…";
    $("saveResult").hidden = true;
    var fd = new FormData();
    var csv = buildCsv();
    fd.append("csv", new Blob([csv], { type: "text/csv" }), csvFilename());
    api("POST", sessionUrl("upload"), fd).then(function (res) {
      server.uploaded = true;
      server.replayUrl = res.replay_url;
      finishUpload(res.replay_url);
    }).catch(function (err) {
      $("uploadState").className = "upload-state upload-state--fail";
      $("uploadState").textContent = "Gagal menyimpan ke server: " + err.message +
        ". Data masih ada di halaman ini; jangan tutup tab. Coba lagi, atau unduh CSV cadangan.";
      $("saveResult").hidden = false;
    }).then(function () { server.uploading = false; });
  }
  // Setelah CSV tersimpan: unggah video webcam (bila ada), lalu buka replay. Video gagal
  // tidak menahan alur: data gaze sudah aman, operator bisa coba lagi atau lanjut tanpa video.
  function finishUpload(replayUrl) {
    function go(msg, ms) {
      $("uploadState").className = "upload-state upload-state--ok";
      $("uploadState").textContent = msg;
      setTimeout(function () { window.location.href = replayUrl; }, ms);
    }
    if (!rec || rec.uploaded) { go("✓ Rekaman tersimpan di database. Membuka replay…", 600); return; }
    server.uploading = true;
    $("saveResult").hidden = true;
    $("skipVideo").hidden = true;
    $("uploadState").className = "upload-state upload-state--busy";
    $("uploadState").textContent = "✓ Data gaze tersimpan. Menyimpan video webcam…";
    uploadVideo().then(function (res) {
      if (res && res.failed) go("✓ Data gaze tersimpan. Video webcam tidak terekam (" + res.failed + "). Membuka replay…", 2500);
      else go("✓ Data gaze dan video webcam tersimpan. Membuka replay…", 600);
    }).catch(function (err) {
      $("uploadState").className = "upload-state upload-state--fail";
      $("uploadState").textContent = "✓ Data gaze tersimpan, tetapi video webcam gagal diunggah: " + err.message +
        ". Jangan tutup tab: coba simpan lagi, atau lanjut tanpa video.";
      $("saveResult").hidden = false;
      $("skipVideo").hidden = false;
      $("skipVideo").onclick = function () { window.location.href = replayUrl; };
    }).then(function () { server.uploading = false; });
  }
  $("saveResult").addEventListener("click", uploadRecording);

  $("restartScreening").addEventListener("click", function () {
    if (gazeData.length && !server.uploaded && !confirm("Rekaman ini belum tersimpan di server. Tetap mulai sesi baru?")) return;
    startNewScreening();
    toast("Sesi baru dimulai");
  });

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  // ======================================================================
  // Perkiraan jarak mata ke kamera (masukan bimbingan: catat bila memungkinkan)
  // ----------------------------------------------------------------------
  // Model kamera lubang jarum: jarak = IPD_anak * f / jarak_antar_mata_px, dengan
  // f = (lebar_gambar / 2) / tan(HFOV / 2). IPD anak dan HFOV webcam adalah ASUMSI
  // (Pengaturan), jadi angka absolutnya kasar (±20% atau lebih). Perubahan relatif
  // selama sesi lebih bisa dipercaya (head_scale per sampel).
  // ======================================================================
  var distState = { timer: null, last: null, lastAt: 0 };
  function distanceFromIod(iod) {
    var cam = gazer && gazer.isReal() ? gazer.cameraInfo() : null;
    if (!iod || !cam || !cam.width || !CFG.cameraHfovDeg || !CFG.childIpdCm) return null;
    var f = (cam.width / 2) / Math.tan(CFG.cameraHfovDeg * Math.PI / 360);
    return CFG.childIpdCm * f / iod;
  }
  function median(arr) {
    if (!arr.length) return null;
    var a = arr.slice().sort(function (x, y) { return x - y; }), m = a.length >> 1;
    return a.length % 2 ? a[m] : (a[m - 1] + a[m]) / 2;
  }
  function distanceInfo() {
    var cam = gazer && gazer.isReal() ? gazer.cameraInfo() : null;
    var calib = distanceFromIod(headRef && headRef.iod);
    var scales = gazeData.filter(function (d) { return d.phase === "stimulus" && d.hs !== "" && d.hs != null; })
      .map(function (d) { return +d.hs; }).filter(function (x) { return x > 0; });
    var ms = median(scales);
    return { calib: calib, stimulus: calib != null && ms ? calib / ms : null, camW: cam ? cam.width : null };
  }
  function fmtDistance() {
    var d = distanceInfo();
    if (d.calib == null) return "tidak terukur";
    return "~" + Math.round(d.calib) + " cm saat kalibrasi" +
      (d.stimulus != null ? ", ~" + Math.round(d.stimulus) + " cm saat stimulus" : "") + " (perkiraan kasar)";
  }
  function startDistanceReadout() {
    stopDistanceReadout();
    if (!(gazer && gazer.isReal())) return;
    // Listener dipanggil tiap frame. Saat atur posisi model masih kosong, jadi data = null
    // (prediksi belum ada); pose diambil dari landmark wajah frame terakhir (livePose).
    gazer.onGaze(function (data) {
      var p = data && data.eyeFeatures ? gazer.poseOf(data.eyeFeatures) : gazer.livePose();
      if (p) { distState.last = distanceFromIod(p.iod); distState.lastAt = performance.now(); }
    });
    distState.timer = setInterval(function () {
      var fresh = performance.now() - distState.lastAt < 700 && distState.last != null;
      var cm = fresh ? Math.round(distState.last) : null;
      $("calNotice").textContent = cm == null ? "Perkiraan jarak: wajah belum terdeteksi."
        : "Perkiraan jarak mata–kamera: ~" + cm + " cm (target 50–70 cm)" +
          (cm < 45 ? " — terlalu dekat." : cm > 75 ? " — terlalu jauh." : ".");
    }, 300);
  }
  function stopDistanceReadout() {
    if (distState.timer) { clearInterval(distState.timer); distState.timer = null; if (gazer) gazer.offGaze(); }
    distState.last = null;
    $("calNotice").textContent = "";
  }

  // ======================================================================
  // MODE DEVELOPER (uji coba alat oleh peneliti, BUKAN pengambilan data anak)
  // ----------------------------------------------------------------------
  // Hanya MENAMPILKAN; tidak mengubah model, sampel latih, koreksi, atau metrik:
  //  - Bilah kontrol: data gaze langsung (koordinat mentah, koreksi, Hz, wajah,
  //    pose kepala, sampel di model) selama validasi, fiksasi, stimulus.
  //  - Peta validasi setelah validasi awal & akhir: target, prediksi tiap
  //    sampel, rata-rata, bias per titik. Titik langsung sengaja TIDAK tampil
  //    SAAT validasi: mata cenderung mengejar titik yang mengikutinya, jadi
  //    error-nya tidak lagi jujur.
  //  - "Uji gaze" setelah validasi: titik pandangan langsung + jejak 1 dtk +
  //    jarak ke kursor & ke 9 titik acuan. Listener mouse WebGazer sudah dilepas
  //    sejak begin(), jadi klik/gerak mouse di sini tidak melatih model.
  //  - Saat stimulus: titik pandangan + garis AOI (dicatat di CSV).
  // ======================================================================
  var DEV_COLORS = ["#7fb3e0", "#f2b45b", "#8fd18f", "#e58fb6", "#b7a3f0"];
  var PLAY_POSITIONS = [[10,10],[50,10],[90,10],[10,50],[50,50],[90,50],[10,90],[50,90],[90,90]];
  var PLAY_TRAIL_MS = 1000;   // panjang jejak titik pandangan
  var PLAY_SMOOTH_MS = 400;   // rata-rata untuk angka jarak (titiknya sendiri tanpa rata-rata)
  var devState = { valMap: null, play: null, hzN: 0, hzT0: 0, hz: null, lineAt: 0 };

  function fmtSigned(n) {
    n = Math.round(n);
    return (n > 0 ? "+" : n < 0 ? "−" : "") + Math.abs(n);
  }

  // Kanvas gambar mode developer di atas panggung (koordinat relatif panggung).
  function devCanvas(stage) {
    var c = stage.querySelector("canvas.dev-canvas");
    if (!c) {
      c = document.createElement("canvas");
      c.className = "dev-canvas";
      stage.appendChild(c);
    }
    var r = stage.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    var w = Math.round(r.width * dpr), h = Math.round(r.height * dpr);
    if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
    var ctx = c.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, r.width, r.height);
    return { ctx: ctx, rect: r };
  }
  function clearDevCanvas(stage) {
    var c = stage && stage.querySelector("canvas.dev-canvas");
    if (c) c.remove();
  }
  function devLabel(ctx, rect, text, x, y, color) {
    ctx.font = "600 12px Poppins, system-ui, sans-serif";
    var w = ctx.measureText(text).width + 14;
    x = Math.min(Math.max(x, w / 2 + 4), rect.width - w / 2 - 4);
    y = Math.min(Math.max(y, 14), rect.height - 14);
    ctx.fillStyle = "rgba(0,0,0,.62)";
    ctx.fillRect(x - w / 2, y - 10, w, 20);
    ctx.fillStyle = color || "#fff";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(text, x, y);
  }
  function devCircle(ctx, x, y, rad, fill, stroke, lineW) {
    ctx.beginPath();
    ctx.arc(x, y, rad, 0, 2 * Math.PI);
    if (fill) { ctx.fillStyle = fill; ctx.fill(); }
    if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = lineW || 2; ctx.stroke(); }
  }

  // ---------- Data langsung di bilah kontrol ----------
  function clearDevLines() {
    $("calDev").textContent = "";
    $("testDev").textContent = "";
    devState.hzN = 0;
    devState.hzT0 = 0;
    devState.hz = null;
  }
  // Dipanggil dari setiap listener gaze (validasi, fiksasi, stimulus, uji gaze).
  function devTap(data) {
    if (!devMode) return;
    var now = performance.now();
    var ok = !!(data && data.x != null);
    if (ok) devState.hzN++;
    if (now - devState.hzT0 >= 1000) {
      devState.hz = devState.hzT0 ? Math.round(devState.hzN * 1000 / (now - devState.hzT0)) : null;
      devState.hzN = 0;
      devState.hzT0 = now;
    }
    if (now - devState.lineAt < 200) return;   // teks cukup diperbarui 5x/dtk
    devState.lineAt = now;
    var parts = ["DEV"];
    if (!(gazer && gazer.isReal())) parts.push("SIMULASI");
    if (ok) {
      parts.push("gaze " + Math.round(data.x) + ", " + Math.round(data.y));
      if (gazeCorrection.source !== "tidak ada") {
        parts.push("koreksi " + fmtSigned(gazeCorrection.x) + ", " + fmtSigned(gazeCorrection.y));
      }
    } else {
      parts.push("wajah ✗ (tidak ada prediksi)");
    }
    parts.push((devState.hz != null ? devState.hz : "…") + " Hz");
    var h = ok ? headPose(data) : null;
    if (h) parts.push("kepala geser " + headShift(h).toFixed(2) + " · skala " + h.scale.toFixed(2));
    if (gazer && gazer.isReal()) parts.push("model " + gazer.sampleCount() + "/" + gazer.sampleCapacity() + " sampel");
    (currentStep === 3 ? $("testDev") : $("calDev")).textContent = parts.join(" · ");
  }

  // ---------- Peta validasi ----------
  // Per titik: lingkaran = target, titik kecil = prediksi tiap sampel (setelah
  // 1 dtk pertama dibuang), ✕ = rata-rata prediksi, garis = bias target -> rata-rata.
  function drawValidationMap(stage, results, title) {
    if (!results || !results.some(function (pt) { return pt.samples; })) return;   // simulasi: tanpa sampel
    var d = devCanvas(stage), ctx = d.ctx, r = d.rect;
    results.forEach(function (pt, i) {
      if (!pt.samples) return;
      var col = DEV_COLORS[i % DEV_COLORS.length];
      var tx = pt.x - r.left, ty = pt.y - r.top;
      ctx.globalAlpha = 0.5;
      pt.samples.forEach(function (s) { devCircle(ctx, s[0] - r.left, s[1] - r.top, 3, col); });
      ctx.globalAlpha = 1;
      if (pt.meanX != null) {
        var mx = pt.meanX - r.left, my = pt.meanY - r.top;
        ctx.strokeStyle = col;
        ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(tx, ty); ctx.lineTo(mx, my); ctx.stroke();
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.moveTo(mx - 8, my - 8); ctx.lineTo(mx + 8, my + 8);
        ctx.moveTo(mx + 8, my - 8); ctx.lineTo(mx - 8, my + 8);
        ctx.stroke();
      }
      devCircle(ctx, tx, ty, 18, null, col, 3);
      devCircle(ctx, tx, ty, 3, col);
      devLabel(ctx, r, (i + 1) + " · " + (pt.error != null ? "error " + Math.round(pt.error) + " px"
        : "tidak sah (" + pt.n + " sampel)"), tx, ty + 34, col);
    });
    (stage === $("videoStage") ? $("testDev") : $("calDev")).textContent =
      "DEV · peta " + title + ": ○ target · titik kecil = prediksi tiap sampel · ✕ = rata-rata · garis = bias";
  }

  // ---------- Uji gaze (titik pandangan bebas setelah validasi) ----------
  function canOpenPlayground() {
    return devMode && currentStep === 2 && calState.phase === "done";
  }
  function updateDevUI() {
    document.body.classList.toggle("dev-mode", devMode);
    $("devWarn").hidden = !devMode;
    $("devPlay").hidden = !canOpenPlayground();
    if (!canOpenPlayground()) closePlayground();
    if (!devMode) { clearDevCanvas($("calStage")); clearDevCanvas($("videoStage")); }
  }
  function onPlayMouse(e) {
    if (devState.play) devState.play.mouse = { x: e.clientX, y: e.clientY };
  }
  function openPlayground() {
    if (devState.play || !canOpenPlayground()) return;
    enterSession(function () {
      if (!canOpenPlayground() || devState.play) return;
      if (!geometryOk()) {
        showBlocker("Ukuran layar berbeda dari saat kalibrasi. Kembalikan ke layar penuh, atau ulangi kalibrasi.");
        return;
      }
      devState.play = { stage: $("calStage"), trail: [], last: null, mouse: null };
      document.addEventListener("mousemove", onPlayMouse);
      resumeTracking();
      startHeadMonitor();
      if (gazer) gazer.onGaze(onPlayGaze);
      $("devPlay").textContent = "✕ Tutup uji gaze";
      $("calStatus").textContent = "UJI GAZE — lihat ke mana saja. ● = titik pandangan, ekor = 1 dtk terakhir. " +
        "Untuk mengukur, tatap ujung kursor atau salah satu titik acuan. Klik di sini tidak melatih model.";
      drawPlayground();
    });
  }
  function closePlayground() {
    var p = devState.play;
    if (!p) return;
    devState.play = null;
    document.removeEventListener("mousemove", onPlayMouse);
    if (gazer) gazer.offGaze();
    stopHeadMonitor();
    clearDevCanvas(p.stage);
    $("devPlay").textContent = "👁 Uji gaze";
    $("calStatus").textContent = "Uji gaze ditutup. Kalibrasi yang sama masih dipakai.";
    if (devMode && devState.valMap) drawValidationMap(p.stage, devState.valMap, "validasi");
  }
  function onPlayGaze(data) {
    var p = devState.play;
    if (!p) return;
    monitorHead(data);
    devTap(data);
    var now = performance.now();
    if (data && data.x != null) {
      // Koreksi yang sama dengan stage_x/stage_y saat stimulus.
      p.last = { x: data.x + gazeCorrection.x, y: data.y + gazeCorrection.y, rawX: data.x, rawY: data.y, t: now };
      p.trail.push(p.last);
    }
    while (p.trail.length && now - p.trail[0].t > PLAY_TRAIL_MS) p.trail.shift();
    drawPlayground();
  }
  function drawPlayground() {
    var p = devState.play;
    if (!p) return;
    var d = devCanvas(p.stage), ctx = d.ctx, r = d.rect, now = performance.now();
    var fresh = !!p.last && now - p.last.t < 700;
    // Angka jarak dari rata-rata PLAY_SMOOTH_MS terakhir: lebih stabil dari satu sampel.
    var sm = null;
    if (fresh) {
      var recent = p.trail.filter(function (s) { return now - s.t <= PLAY_SMOOTH_MS; });
      if (recent.length) {
        sm = { x: 0, y: 0 };
        recent.forEach(function (s) { sm.x += s.x - r.left; sm.y += s.y - r.top; });
        sm.x /= recent.length;
        sm.y /= recent.length;
      }
    }
    // Titik acuan; yang terdekat ke titik pandangan disorot + jaraknya.
    var near = null;
    PLAY_POSITIONS.forEach(function (pct, i) {
      var x = pct[0] / 100 * r.width, y = pct[1] / 100 * r.height;
      var dist = sm ? Math.sqrt((sm.x - x) * (sm.x - x) + (sm.y - y) * (sm.y - y)) : Infinity;
      if (!near || dist < near.dist) near = { i: i, x: x, y: y, dist: dist };
    });
    PLAY_POSITIONS.forEach(function (pct, i) {
      var x = pct[0] / 100 * r.width, y = pct[1] / 100 * r.height;
      var on = sm && near.i === i;
      devCircle(ctx, x, y, 18, on ? "rgba(242,180,91,.18)" : null, on ? "#f2b45b" : "rgba(255,255,255,.35)", 2);
      devCircle(ctx, x, y, 3, on ? "#f2b45b" : "rgba(255,255,255,.55)");
      if (!on) devLabel(ctx, r, String(i + 1), x, y + 32, "rgba(255,255,255,.7)");
    });
    if (sm) devLabel(ctx, r, "titik " + (near.i + 1) + ": " + Math.round(near.dist) + " px", near.x, near.y + 32, "#f2b45b");
    // Kursor: garis dari titik pandangan (rata-rata) ke ujung kursor + jaraknya.
    var m = p.mouse;
    if (m && sm && m.x >= r.left && m.x <= r.right && m.y >= r.top && m.y <= r.bottom) {
      var mx = m.x - r.left, my = m.y - r.top;
      ctx.setLineDash([6, 5]);
      ctx.strokeStyle = "rgba(255,255,255,.6)";
      ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.moveTo(sm.x, sm.y); ctx.lineTo(mx, my); ctx.stroke();
      ctx.setLineDash([]);
      var dm = Math.sqrt((sm.x - mx) * (sm.x - mx) + (sm.y - my) * (sm.y - my));
      devLabel(ctx, r, "kursor: " + Math.round(dm) + " px", mx, my - 22, "#fff");
    }
    // Ekor 1 dtk terakhir (makin pudar makin lama).
    p.trail.forEach(function (s) {
      ctx.globalAlpha = Math.max(0.08, 0.6 * (1 - (now - s.t) / PLAY_TRAIL_MS));
      devCircle(ctx, s.x - r.left, s.y - r.top, 4, "#7fb3e0");
    });
    ctx.globalAlpha = 1;
    if (!p.last) {
      devLabel(ctx, r, "menunggu prediksi gaze…", r.width / 2, r.height / 2 + 40, "#fff");
      return;
    }
    var gx = p.last.x - r.left, gy = p.last.y - r.top;
    // Cincin = prediksi mentah WebGazer (sebelum koreksi offset), bila berbeda.
    if (gazeCorrection.source !== "tidak ada") devCircle(ctx, p.last.rawX - r.left, p.last.rawY - r.top, 9, null, "rgba(255,255,255,.55)", 2);
    devCircle(ctx, gx, gy, 11, fresh ? "#4da3ff" : "rgba(140,150,160,.7)", "#fff", 2.5);
    if (!fresh) devLabel(ctx, r, "wajah tidak terdeteksi", gx, gy - 26, "#f2b45b");
  }
  $("devPlay").addEventListener("click", function () {
    if (devState.play) closePlayground(); else openPlayground();
  });

  updateDevUI();
  if (CFG.devAllowed && devMode) toast("Mode developer aktif");

  // Lepas kamera saat halaman ditutup.
  window.addEventListener("beforeunload", function (e) {
    if (gazeData.length && !server.uploaded && currentStep >= 3) {
      e.preventDefault();
      e.returnValue = "Rekaman belum tersimpan di server.";
      return e.returnValue;
    }
    if (gazer && gazer.isStarted()) { try { gazer.end(); } catch (err) {} }
  });

  // ---------- Init ----------
  updateSubjectMode();
  setStep(1);   // halaman awal = alur screening (tahap 1)
})();

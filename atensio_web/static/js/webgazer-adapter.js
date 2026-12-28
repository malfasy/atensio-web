/* ============================================================================
 * Atensio - WebGazer adapter
 * ----------------------------------------------------------------------------
 * Pembungkus tipis di atas API resmi WebGazer.js (https://webgazer.cs.brown.edu).
 * Tujuannya: semua pemanggilan WebGazer terpusat di satu tempat, sesuai nama
 * fungsi aslinya, supaya app.js tidak perlu tahu detail WebGazer.
 *
 * Semua nama fungsi WebGazer di bawah mengikuti Top-Level API resmi:
 *   begin, pause, resume, end, stopVideo, setGazeListener, clearGazeListener,
 *   recordScreenPosition, removeMouseEventListeners, getRegression,
 *   saveDataAcrossSessions, clearData, showVideo, showFaceOverlay,
 *   showFaceFeedbackBox, showPredictionPoints, applyKalmanFilter, params.*
 *
 * Jika webgazer.js tidak ter-load (mis. offline), adapter otomatis jalan dalam
 * mode SIMULASI supaya UI tetap bisa dipakai untuk demo. Status ini bisa dicek
 * lewat Atensio.gazer.isReal().
 * ========================================================================== */
(function (global) {
  "use strict";

  var started = false;       // begin() sudah dipanggil
  var ready = false;         // webgazer siap memberi prediksi
  var listener = null;       // callback gaze aktif
  var simTimer = null;       // timer untuk mode simulasi
  var opts = {};

  function hasWebGazer() {
    return typeof global.webgazer !== "undefined" && global.webgazer !== null;
  }

  /* ----- Lifecycle ------------------------------------------------------- */

  // Mulai WebGazer. Mengembalikan Promise yang resolve saat kamera siap.
  // options: { showVideo, showFaceOverlay, showFaceFeedbackBox,
  //            showPredictionPoints, kalman, mirrorVideo, sampleWindow }
  function init(options) {
    opts = options || {};
    if (started) return Promise.resolve(isReal());

    if (!hasWebGazer()) {
      // Mode simulasi
      started = true;
      ready = true;
      return Promise.resolve(false);
    }

    var wg = global.webgazer;
    if (opts.sampleWindow > sampleWindow) sampleWindow = opts.sampleWindow;

    // Catatan: regresi 'ridge' adalah DEFAULT WebGazer, jadi tidak perlu
    // dipanggil setRegression() secara manual. Memanggilnya sebelum begin()
    // pada build ini bisa melempar "t is not a function", jadi kita lewati.

    // Set parameter via wg.params (aman, hanya penetapan properti).
    try {
      wg.params.showVideo = opts.showVideo !== false;
      wg.params.showFaceOverlay = opts.showFaceOverlay !== false;
      wg.params.showFaceFeedbackBox = !!opts.showFaceFeedbackBox;
      wg.params.showGazeDot = !!opts.showPredictionPoints;
      if (opts.mirrorVideo != null) wg.params.mirrorVideo = !!opts.mirrorVideo;
      wg.params.videoViewerWidth = opts.videoW || 220;
      wg.params.videoViewerHeight = opts.videoH || 165;
    } catch (e) {}

    // Kalibrasi TIDAK disimpan antar sesi: tiap anak wajib dikalibrasi dari nol.
    // Kalau true, begin() memuat data kalibrasi subjek sebelumnya ke model dan
    // klik menyimpan crop gambar mata anak ke IndexedDB.
    try { wg.saveDataAcrossSessions(false); } catch (e) {}
    try { if (wg.applyKalmanFilter) wg.applyKalmanFilter(opts.kalman !== false); } catch (e) {}

    // begin() memulai kamera. Pada sebagian build mengembalikan Promise,
    // pada build lain mengembalikan objek webgazer (bukan Promise) — Promise.resolve
    // membungkus keduanya dengan aman.
    started = true;
    return Promise.resolve()
      .then(function () { return wg.begin(); })
      .then(function () {
        ready = true;
        // begin() otomatis memasang listener klik & gerak mouse global yang ikut
        // melatih model. Dilepas di sini: sampel kalibrasi direkam MANUAL lewat
        // recordClick() (1 klik = 1 sampel tepat di pusat titik), jadi window
        // sampel hanya berisi klik kalibrasi.
        try { wg.removeMouseEventListeners(); } catch (e) {}
        applySampleWindow();
        // Terapkan preferensi tampilan SETELAH begin. Tiap panggilan dibungkus
        // sendiri supaya kalau satu gagal, sisanya tetap jalan.
        try { if (wg.setVideoViewerSize) wg.setVideoViewerSize(wg.params.videoViewerWidth, wg.params.videoViewerHeight); } catch (e) {}
        try { wg.showVideo(opts.showVideo !== false); } catch (e) {}
        try { wg.showPredictionPoints(!!opts.showPredictionPoints); } catch (e) {}
        try { wg.showFaceOverlay(opts.showFaceOverlay !== false); } catch (e) {}
        try { if (wg.showFaceFeedbackBox) wg.showFaceFeedbackBox(!!opts.showFaceFeedbackBox); } catch (e) {}
        return true;
      })
      .catch(function (err) {
        // begin() gagal (izin kamera ditolak, MediaPipe gagal dimuat, dll.).
        // Lepas kamera/DOM yang sempat dibuat dan kembalikan ke keadaan awal,
        // supaya "Mulai kalibrasi" berikutnya benar-benar memanggil begin() lagi.
        try { wg.removeMouseEventListeners(); } catch (e) {}
        try { wg.stopVideo(); } catch (e) {}
        try { wg.end(); } catch (e) {}
        started = false;
        ready = false;
        throw err;
      });
  }

  // pause(): hentikan pengumpulan data & prediksi (callback tidak jalan).
  function pause() {
    if (hasWebGazer() && started) global.webgazer.pause();
    if (simTimer) { clearInterval(simTimer); simTimer = null; }
  }

  // resume(): lanjutkan setelah pause().
  function resume() {
    if (hasWebGazer() && started) global.webgazer.resume();
    if (!hasWebGazer() && listener) startSim();
  }

  // end(): matikan WebGazer, lepas memori, simpan model untuk sesi berikutnya.
  function end() {
    if (hasWebGazer() && started) {
      try { global.webgazer.end(); } catch (e) {}
    }
    if (simTimer) { clearInterval(simTimer); simTimer = null; }
    started = false;
    ready = false;
    listener = null;
  }

  /* ----- Gaze listener --------------------------------------------------- */

  // setGazeListener(cb): cb(data, elapsedTime). data = {x, y} px atau null.
  function onGaze(cb) {
    listener = cb;
    if (hasWebGazer()) {
      global.webgazer.setGazeListener(function (data, t) { cb(data, t); });
    } else {
      startSim();
    }
  }

  // clearGazeListener(): stop callback tanpa menghentikan pengumpulan data.
  function offGaze() {
    listener = null;
    if (hasWebGazer() && started) global.webgazer.clearGazeListener();
    if (simTimer) { clearInterval(simTimer); simTimer = null; }
  }

  /* ----- Kalibrasi ------------------------------------------------------- */

  // Window sampel klik regresi ridge. Default WebGazer 3.5.3 hanya 50
  // (util_regression.mjs: dataWindow): sampel ke-51 menimpa yang tertua.
  // init({ sampleWindow }) memperbesarnya supaya SEMUA sampel kalibrasi dipakai.
  var sampleWindow = 50;
  var CLICK_WINDOWS = ["screenXClicksArray", "screenYClicksArray", "eyeFeaturesClicks", "dataClicks"];

  // MODIFIKASI INTERNAL (bukan API resmi WebGazer): ubah windowSize DataWindow
  // sampel klik pada RidgeReg aktif. Hanya aman saat window masih kosong, dan
  // harus dipasang ulang setiap clearData() karena RidgeReg membuat window baru.
  function applySampleWindow() {
    try {
      var reg = global.webgazer.getRegression()[0];
      CLICK_WINDOWS.forEach(function (k) { reg[k].windowSize = sampleWindow; });
    } catch (e) {}
  }

  // Kapasitas window sampel klik yang benar-benar berlaku (-1 kalau tidak terbaca).
  function sampleCapacity() {
    try {
      var reg = global.webgazer.getRegression()[0];
      var cap = Math.min.apply(null, CLICK_WINDOWS.map(function (k) { return reg[k].windowSize; }));
      return isFinite(cap) ? cap : -1;
    } catch (e) { return -1; }
  }

  // Jumlah sampel klik di model regresi aktif (-1 kalau tidak terbaca).
  function sampleCount() {
    try { return global.webgazer.getRegression()[0].getData().length; }
    catch (e) { return -1; }
  }

  // recordScreenPosition(x, y, 'click'): daftarkan titik layar sebagai data latih.
  // x, y dalam koordinat viewport (clientX/clientY).
  // Mengembalikan false kalau sampel TIDAK masuk model: WebGazer diam-diam
  // mengabaikannya bila wajah/mata tidak terdeteksi di frame terakhir.
  function recordClick(x, y) {
    if (!hasWebGazer()) return true;   // simulasi: tidak ada pelatihan nyata
    if (!started) return false;
    var before = sampleCount();
    try { global.webgazer.recordScreenPosition(x, y, "click"); } catch (e) { return false; }
    // Di luar rentang ini pertambahan jumlah sampel tidak bisa dijadikan bukti.
    if (before < 0 || before >= sampleCapacity()) return true;
    return sampleCount() > before;
  }

  /* ----- Posisi kepala & perangkat --------------------------------------- */

  // Pose kepala dari fitur mata WebGazer (data.eyeFeatures / sampel kalibrasi),
  // dalam px gambar kamera (tidak dicerminkan): pusat kedua mata dan jarak
  // antar-mata (proksi jarak wajah ke kamera). Model ridge hanya melihat isi
  // potongan mata, bukan posisinya, jadi geseran kepala tidak terkoreksi model.
  function poseOf(eyes) {
    if (!eyes || !eyes.left || !eyes.right) return null;
    var lx = eyes.left.imagex + eyes.left.width / 2, ly = eyes.left.imagey + eyes.left.height / 2;
    var rx = eyes.right.imagex + eyes.right.width / 2, ry = eyes.right.imagey + eyes.right.height / 2;
    var iod = Math.sqrt((lx - rx) * (lx - rx) + (ly - ry) * (ly - ry));
    return iod > 0 ? { cx: (lx + rx) / 2, cy: (ly + ry) / 2, iod: iod } : null;
  }

  // Pose kepala dari frame kamera TERAKHIR, langsung dari landmark FaceMesh. Dipakai di
  // fase atur posisi: sebelum ada sampel kalibrasi, RidgeReg.predict() = null sehingga
  // listener gaze menerima data null (tanpa eyeFeatures), padahal wajah sudah terdeteksi.
  // Kotak mata dihitung PERSIS seperti TFFaceMesh.getEyePatches di webgazer 3.5.3
  // (indeks landmark di bawah), jadi hasilnya identik dengan poseOf(data.eyeFeatures)
  // dan sebanding dengan pose acuan kalibrasi.
  var EYE_LANDMARKS = [
    { top: [466, 388, 387, 386, 385, 384, 398], bottom: [263, 249, 390, 373, 374, 380, 381, 382, 362] },
    { top: [246, 161, 160, 159, 158, 157, 173], bottom: [33, 7, 163, 144, 145, 153, 154, 155, 133] }
  ];
  var lastPositions = null;
  function eyeBoxOf(pos, lm) {
    var xs = lm.top.map(function (i) { return pos[i] && pos[i][0]; });
    var ys = lm.top.map(function (i) { return pos[i] && pos[i][1]; });
    var xe = lm.bottom.map(function (i) { return pos[i] && pos[i][0]; });
    var ye = lm.bottom.map(function (i) { return pos[i] && pos[i][1]; });
    if (xs.concat(ys, xe, ye).some(function (v) { return typeof v !== "number" || !isFinite(v); })) return null;
    var x = Math.round(Math.min.apply(null, xs)), y = Math.round(Math.min.apply(null, ys));
    var w = Math.round(Math.max.apply(null, xe)) - x, h = Math.round(Math.max.apply(null, ye)) - y;
    return w > 0 && h > 0 ? { imagex: x, imagey: y, width: w, height: h } : null;
  }
  // null bila tidak ada wajah BARU sejak panggilan sebelumnya (FaceMesh hanya mengganti
  // positionsArray saat wajah terdeteksi), jadi panggil sekali per frame (listener gaze).
  function livePose() {
    if (!hasWebGazer() || !started) return null;
    var pos;
    try { pos = global.webgazer.getTracker().getPositions(); } catch (e) { return null; }
    if (!pos || pos === lastPositions) return null;
    lastPositions = pos;
    var a = eyeBoxOf(pos, EYE_LANDMARKS[0]), b = eyeBoxOf(pos, EYE_LANDMARKS[1]);
    return a && b ? poseOf({ left: a, right: b }) : null;
  }

  // Pose acuan = rata-rata pose seluruh sampel kalibrasi di model (pose yang dipelajari).
  function referencePose() {
    var data;
    try { data = global.webgazer.getRegression()[0].getData(); } catch (e) { return null; }
    var n = 0, cx = 0, cy = 0, iod = 0;
    data.forEach(function (d) {
      var p = poseOf(d.eyes);
      if (p) { n++; cx += p.cx; cy += p.cy; iod += p.iod; }
    });
    return n ? { cx: cx / n, cy: cy / n, iod: iod / n, n: n } : null;
  }

  // Pengaturan kamera yang benar-benar dipakai browser (bukan yang diminta).
  function cameraInfo() {
    try {
      var s = document.getElementById("webgazerVideoFeed").srcObject.getVideoTracks()[0].getSettings();
      return { width: s.width, height: s.height, frameRate: s.frameRate };
    } catch (e) { return null; }
  }

  function kalmanOn() {
    return hasWebGazer() && !!global.webgazer.params.applyKalmanFilter;
  }

  /* ----- Session data ---------------------------------------------------- */

  // clearData(): hapus kalibrasi dari model & penyimpanan global.
  function clearData() {
    if (hasWebGazer() && typeof global.webgazer.clearData === "function") {
      global.webgazer.clearData();
      applySampleWindow();   // RidgeReg baru saja membuat window baru berukuran 50
      return true;
    }
    return false;
  }

  /* ----- Display toggles ------------------------------------------------- */

  function showVideo(b) { if (hasWebGazer() && started) global.webgazer.showVideo(!!b); }
  function showPredictionPoints(b) { if (hasWebGazer() && started) global.webgazer.showPredictionPoints(!!b); }
  function showFaceOverlay(b) { if (hasWebGazer() && started) global.webgazer.showFaceOverlay(!!b); }
  function showFaceFeedbackBox(b) { if (hasWebGazer() && started) global.webgazer.showFaceFeedbackBox(!!b); }

  /* ----- Status ---------------------------------------------------------- */

  function isReal() { return hasWebGazer(); }
  function isStarted() { return started; }
  function isReady() { return ready; }

  // detectCompatibility(): apakah browser memenuhi syarat WebGazer.
  function compatible() {
    if (hasWebGazer() && typeof global.webgazer.detectCompatibility === "function") {
      try { return global.webgazer.detectCompatibility(); } catch (e) { return true; }
    }
    return true;
  }

  /* ----- Simulasi (fallback saat webgazer.js tidak ada) ------------------ */

  function simPoint() {
    return {
      x: Math.round(global.innerWidth * (0.3 + 0.4 * Math.random())),
      y: Math.round(global.innerHeight * (0.3 + 0.4 * Math.random()))
    };
  }
  function startSim() {
    if (simTimer) clearInterval(simTimer);
    var t0 = performance.now();
    // ~30 Hz untuk meniru dataTimestep WebGazer (default 50ms = 20Hz; kita pakai 33ms).
    simTimer = setInterval(function () {
      if (listener) listener(simPoint(), performance.now() - t0);
    }, 33);
  }

  /* ----- Export API ------------------------------------------------------ */

  global.Atensio = global.Atensio || {};
  global.Atensio.gazer = {
    init: init,
    pause: pause,
    resume: resume,
    end: end,
    onGaze: onGaze,
    offGaze: offGaze,
    recordClick: recordClick,
    sampleCapacity: sampleCapacity,
    sampleCount: sampleCount,
    clearData: clearData,
    showVideo: showVideo,
    showPredictionPoints: showPredictionPoints,
    showFaceOverlay: showFaceOverlay,
    showFaceFeedbackBox: showFaceFeedbackBox,
    poseOf: poseOf,
    livePose: livePose,
    referencePose: referencePose,
    cameraInfo: cameraInfo,
    kalmanOn: kalmanOn,
    isReal: isReal,
    isStarted: isStarted,
    isReady: isReady,
    compatible: compatible
  };
})(window);
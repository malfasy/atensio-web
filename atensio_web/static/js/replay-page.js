/* Atensio - halaman replay satu sesi: ambil CSV mentah dari server lalu putar.
   Untuk peneliti, fiksasi I-DT dari layanan scoring ikut digambar. */
(function () {
  "use strict";
  var cfg = window.ATENSIO_REPLAY || {};
  if (!window.AtensioReplay || !cfg.csvUrl) return;
  fetch(cfg.csvUrl, { credentials: "same-origin" })
    .then(function (res) {
      if (!res.ok) throw new Error("CSV tidak bisa dimuat (" + res.status + ")");
      return res.text();
    })
    .then(function (csv) {
      var ok = window.AtensioReplay.load(csv, { label: cfg.label || "", fixations: cfg.fixations || [] });
      var vid = cfg.video || {};
      if (ok && vid.url) window.AtensioReplay.loadVideoUrl(vid.url, vid.mirror);
      var cam = cfg.webcam || {};
      if (ok && cam.url) window.AtensioReplay.loadWebcam(cam.url, cam.offsetMs);
      if (!ok && window.atensioToast) window.atensioToast("CSV tidak bisa diputar ulang");
    })
    .catch(function (e) { window.AtensioReplay.showError(e.message); });
})();

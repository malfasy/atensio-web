/* Atensio - preferensi perangkat (disimpan di browser ini) di halaman Pengaturan. */
(function () {
  "use strict";
  function $(id) { return document.getElementById(id); }
  function readPref(key, def) {
    try { var v = localStorage.getItem(key); return v === null ? def : v === "1"; } catch (e) { return def; }
  }
  function writePref(key, val) { try { localStorage.setItem(key, val ? "1" : "0"); } catch (e) {} }
  var toast = window.atensioToast || function () {};

  if ($("setShowVideo")) {
    $("setShowVideo").checked = readPref("atensio_wg_showvideo", true);
    $("setShowVideo").addEventListener("change", function () { writePref("atensio_wg_showvideo", this.checked); toast("Tersimpan di browser ini"); });
  }
  if ($("setDevMode")) {
    $("setDevMode").checked = readPref("atensio_devmode", false);
    $("setDevMode").addEventListener("change", function () {
      writePref("atensio_devmode", this.checked);
      toast(this.checked ? "Mode developer AKTIF di browser ini" : "Mode developer mati");
    });
  }

  // Hapus model kalibrasi WebGazer yang mungkin tersisa di penyimpanan browser
  // (versi lama menyimpan data antar sesi). webgazer.js baru dimuat saat dibutuhkan.
  var btn = $("clearCalib");
  if (btn) btn.addEventListener("click", function () {
    if (btn.dataset.armed !== "1") return;   // tunggu konfirmasi (layout.js)
    function clear() {
      var ok = false;
      try { if (window.webgazer && window.webgazer.clearData) { window.webgazer.clearData(); ok = true; } } catch (e) {}
      try { if (window.localforage) window.localforage.clear(); } catch (e) {}
      toast(ok ? "Data kalibrasi di browser ini dihapus" : "Tidak ada data kalibrasi untuk dihapus");
    }
    if (window.webgazer) { clear(); return; }
    var s = document.createElement("script");
    s.src = btn.getAttribute("data-webgazer");
    s.onload = clear;
    s.onerror = function () { toast("webgazer.js tidak bisa dimuat"); };
    document.head.appendChild(s);
  });

  var st = $("wgStatus");
  if (st) st.textContent = "dimuat di halaman Screening (assets/webgazer.js)";
})();

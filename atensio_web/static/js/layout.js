/* Atensio - perilaku tata letak bersama semua halaman: sidebar, drawer, tema, toast. */
(function () {
  "use strict";
  function $(id) { return document.getElementById(id); }

  var collapse = $("collapseBtn");
  if (collapse) collapse.addEventListener("click", function () {
    var sb = $("sidebar");
    sb.classList.toggle("collapsed");
    try { localStorage.setItem("atensio_sidebar_collapsed", sb.classList.contains("collapsed") ? "1" : "0"); } catch (e) {}
  });
  try { if (localStorage.getItem("atensio_sidebar_collapsed") === "1" && $("sidebar")) $("sidebar").classList.add("collapsed"); } catch (e) {}

  function openDrawer() { $("sidebar").classList.add("open"); $("scrim").hidden = false; }
  function closeDrawer() { $("sidebar").classList.remove("open"); $("scrim").hidden = true; }
  if ($("menuBtn")) $("menuBtn").addEventListener("click", openDrawer);
  if ($("scrim")) $("scrim").addEventListener("click", closeDrawer);

  // Tema: default terang (ceria). Mode gelap hanya untuk halaman pemeriksa; panggung
  // stimulus selalu terang.
  function currentTheme() { return document.documentElement.getAttribute("data-theme") || "light"; }
  function updateThemeLabel() {
    var dark = currentTheme() === "dark";
    if (!$("themeLabel")) return;
    $("themeLabel").textContent = dark ? "Mode terang" : "Mode gelap";
    $("themeIcon").innerHTML = dark
      ? '<circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/>'
      : '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79Z"/>';
  }
  updateThemeLabel();
  if ($("themeToggle")) $("themeToggle").addEventListener("click", function () {
    var next = currentTheme() === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    try { localStorage.setItem("atensio_theme", next); } catch (e) {}
    updateThemeLabel();
  });

  var toastTimer;
  window.atensioToast = function (msg) {
    var t = $("toast");
    if (!t) return;
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.classList.remove("show"); }, 2800);
  };

  // Konfirmasi dua klik untuk tombol berbahaya: <button data-confirm="Teks konfirmasi">.
  document.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest("[data-confirm]");
    if (!b) return;
    if (b.dataset.armed === "1") return;
    e.preventDefault();
    e.stopPropagation();
    b.dataset.armed = "1";
    var orig = b.textContent;
    b.textContent = b.getAttribute("data-confirm");
    setTimeout(function () { b.dataset.armed = "0"; b.textContent = orig; }, 3500);
  }, true);
})();

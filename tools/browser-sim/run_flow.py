"""Uji alur screening di Chrome headless terhadap server Atensio yang sedang jalan,
mode simulasi (webgazer.js diblokir, jadi tidak perlu kamera).

  python -m atensio_web demo
  uvicorn atensio_web.main:app --port 8720 &
  python tools/browser-sim/run_flow.py http://127.0.0.1:8720
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8720"
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
errors = []


def new_page(ctx):
    pg = ctx.new_page()
    pg.route("**/assets/webgazer.js*", lambda r: r.abort())
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: m.type == "error" and "webgazer" not in m.text and "net::ERR_FAILED" not in m.text
          and errors.append(m.text))
    pg.on("dialog", lambda d: d.accept())
    return pg


def login(pg, email):
    pg.goto(BASE + "/login")
    pg.fill("#email", email); pg.fill("#password", "atensio-demo"); pg.click("button[type=submit]")
    pg.wait_for_url("**/screening")


def calibrate(pg):
    pg.click("#calBeginPoints")
    for _ in range(15):
        pg.wait_for_timeout(900)
        for _ in range(5):
            pg.keyboard.press("Space"); pg.wait_for_timeout(60)
    pg.wait_for_function("!document.getElementById('calResult').hidden", timeout=10000)
    return pg.inner_text("#calResult")


def fill_new(pg, sex, age):
    pg.select_option("#psex", sex); pg.fill("#page", str(age)); pg.click("#submit1")
    pg.wait_for_selector("#subjectBadge:not([hidden])")


with sync_playwright() as p:
    b = p.chromium.launch(headless=True, **({"executable_path": sys.argv[2]} if len(sys.argv) > 2 else {}))
    ctx = b.new_context(viewport={"width": 1366, "height": 768})

    # A: lolos -> rekam -> unggah -> replay -> hasil
    pg = new_page(ctx); login(pg, "operator@atensio.test")
    fill_new(pg, "P", 4); print("A:", pg.inner_text("#subjectBadge"))
    pg.click("#startCal"); pg.wait_for_selector("#calBeginPoints:not([hidden])", timeout=10000)
    print("A kalibrasi:", calibrate(pg)[:110])
    pg.wait_for_timeout(400); pg.click("#next2")
    pg.wait_for_function("!document.getElementById('view-3').hidden", timeout=8000)
    pg.click("#startTest"); pg.wait_for_selector("#fixConfirm:not([hidden])"); pg.click("#fixConfirm")
    pg.wait_for_selector("#stopTest:not([hidden])", timeout=8000); pg.wait_for_timeout(5000)
    pg.screenshot(path=str(OUT / "a_stimulus.png"))
    pg.click("#stopTest"); pg.wait_for_selector("#postSkip:not([hidden])"); pg.click("#postSkip")
    pg.wait_for_selector("#next3:not([hidden])"); pg.click("#next3")
    pg.wait_for_url("**/replay?alur=1", timeout=20000); pg.wait_for_selector("#rpBody:not([hidden])", timeout=10000)
    pg.screenshot(path=str(OUT / "a_replay.png"), full_page=True)
    print("A replay:", pg.inner_text("#rpSubject"))
    pg.click("text=Lanjut ke hasil"); pg.wait_for_url("**/hasil")
    pg.screenshot(path=str(OUT / "a_result.png"), full_page=True)
    print("A hasil:", pg.inner_text(".qc-verdict").replace("\n", " | "))

    # C: anak datang lagi -> sesi ke-2
    pg.goto(BASE + "/screening")
    pg.click("text=Sudah pernah ikut"); pg.fill("#pcode", "ats-0001"); pg.fill("#page", "5"); pg.click("#submit1")
    pg.wait_for_selector("#subjectBadge:not([hidden])"); print("C:", pg.inner_text("#subjectBadge"))
    # Kembali ke formulir: identitas subjek terkunci (anak lain harus lewat Batal).
    pg.click("#back2")
    print("C terkunci:", pg.is_disabled("#psex"), pg.is_disabled("#pcode"), "|", pg.inner_text("#submit1"))
    pg.click("#cancel1")
    pg.wait_for_function("!document.getElementById('psex').disabled && document.getElementById('subjectBadge').hidden")
    print("C batal: formulir kosong untuk anak berikutnya")
    pg.goto(BASE + "/sesi")

    # B: peneliti menaikkan ketatnya ambang -> gagal 3x -> dihentikan
    pr = new_page(ctx); ctx.clear_cookies(); login(pr, "peneliti@atensio.test")
    pr.goto(BASE + "/pengaturan"); pr.fill("input[name=calibration_threshold_px]", "40"); pr.click("text=Simpan pengaturan")
    pr.wait_for_selector(".alert--ok")
    pr.goto(BASE + "/screening"); fill_new(pr, "L", 7)
    pr.click("#startCal"); pr.wait_for_selector("#calBeginPoints:not([hidden])", timeout=10000)
    for n in (1, 2, 3):
        print(f"B kalibrasi {n}:", calibrate(pr)[:90])
        if n < 3:
            pr.click("#recal"); pr.wait_for_selector("#calBeginPoints:not([hidden])", timeout=10000)
    pr.wait_for_selector("#etBlocker:not([hidden])"); print("B:", pr.inner_text("#etBlockerTitle"))
    pr.click("#etDone"); pr.wait_for_url("**/hasil"); print("B status:", pr.inner_text(".summary-list .badge"))
    pr.goto(BASE + "/pengaturan"); pr.fill("input[name=calibration_threshold_px]", "180"); pr.click("text=Simpan pengaturan")

    # Peneliti melihat biomarker di replay sesi A
    pr.goto(BASE + "/sesi"); pr.click("text=Replay"); pr.wait_for_selector("#rpBody:not([hidden])", timeout=10000)
    print("Peneliti replay:", "Biomarker gaze" in pr.content(), "| subjek & label:", pr.goto(BASE + "/subjek").status)
    pr.screenshot(path=str(OUT / "researcher_replay.png"), full_page=True)
    b.close()
print("JS errors:", errors or "none")

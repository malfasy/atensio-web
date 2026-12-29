"""Uji alur stimulus satu video (intro + split-screen) di Chrome headless, mode simulasi.
Butuh server dengan STIMULUS_DIR berisi intro.mp4 dan utama.mp4.

  python tools/browser-sim/run_stimulus.py http://127.0.0.1:8731 /usr/bin/google-chrome
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8731"
OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
errors = []


def new_page(ctx):
    pg = ctx.new_page()
    pg.route("**/assets/webgazer.js*", lambda r: r.abort())
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: m.type == "error" and "webgazer" not in m.text and "net::ERR_FAILED" not in m.text
          and "fonts.g" not in m.text and errors.append(m.text))
    pg.on("dialog", lambda d: d.accept())
    return pg


def calibrate(pg):
    pg.click("#calBeginPoints")
    for _ in range(15):
        pg.wait_for_timeout(900)
        for _ in range(5):
            pg.keyboard.press("Space"); pg.wait_for_timeout(60)
    pg.wait_for_function("!document.getElementById('calResult').hidden", timeout=10000)


def run_session(pg, tag, full=False, consent=True):
    pg.goto(BASE + "/screening")
    pg.select_option("#psex", "P"); pg.fill("#page", "7")
    if consent:
        pg.check("#pvideo")
    pg.click("#submit1")
    pg.wait_for_selector("#subjectBadge:not([hidden])")
    badge = pg.inner_text("#subjectBadge")
    pg.click("#startCal"); pg.wait_for_selector("#calBeginPoints:not([hidden])", timeout=10000)
    calibrate(pg)
    pg.wait_for_timeout(400); pg.click("#next2")
    pg.wait_for_function("!document.getElementById('view-3').hidden", timeout=8000)
    pg.click("#startTest"); pg.wait_for_selector("#fixConfirm:not([hidden])"); pg.click("#fixConfirm")
    pg.wait_for_function("document.getElementById('testStatus').textContent.indexOf('INTRO') === 0", timeout=8000)
    pg.wait_for_timeout(3000)
    intro = pg.evaluate("""() => { const v = document.getElementById('introVideo');
        return { hidden: v.hidden, t: +v.currentTime.toFixed(2), paused: v.paused, dur: v.duration }; }""")
    pg.screenshot(path=str(OUT / f"{tag}_intro.png"))
    pg.wait_for_function("document.getElementById('testStatus').textContent.indexOf('MEREKAM') === 0", timeout=12000)
    pg.wait_for_timeout(4000)
    main = pg.evaluate("""() => { const v = document.getElementById('stimVideo');
        return { hidden: v.hidden, t: +v.currentTime.toFixed(2), paused: v.paused, dur: v.duration,
                 mirrored: v.classList.contains('is-mirrored'), src: v.getAttribute('src') }; }""")
    pg.screenshot(path=str(OUT / f"{tag}_stimulus.png"))
    if full:
        pg.wait_for_selector("#postSkip:not([hidden])", timeout=140000)   # berhenti sendiri saat video selesai
    else:
        pg.click("#stopTest"); pg.wait_for_selector("#postSkip:not([hidden])")
    pg.click("#postSkip")
    pg.wait_for_selector("#next3:not([hidden])"); pg.click("#next3")
    pg.wait_for_url("**/replay?alur=1", timeout=60000); pg.wait_for_selector("#rpBody:not([hidden])", timeout=10000)
    pg.wait_for_timeout(1500)
    rp = pg.evaluate("""() => { const v = document.getElementById('rpVideo');
        return { hidden: v.hidden, mirrored: v.classList.contains('is-mirrored'), ready: v.readyState }; }""")
    pg.screenshot(path=str(OUT / f"{tag}_replay.png"), full_page=True)
    uuid = pg.url.split("/sesi/")[1].split("/")[0]
    csv = pg.evaluate(f"() => fetch('/sesi/{uuid}/rekaman.csv').then(r => r.text())")
    head = {l[2:].split(",", 1)[0]: l[2:].split(",", 1)[1] for l in csv.splitlines() if l.startswith("# ") and "," in l}
    rows = [l.split(",") for l in csv.splitlines() if l and not l.startswith("#")][1:]
    phases = {}
    for r in rows:
        phases[r[2]] = phases.get(r[2], 0) + 1
    stim_vt = [float(r[3]) for r in rows if r[2] == "stimulus" and r[3]]
    pg.click("text=Lanjut ke hasil"); pg.wait_for_url("**/hasil")
    side_row = pg.inner_text("text=Sisi sosial >> xpath=..")
    print(f"[{tag}] {badge}")
    print(f"  intro  : {intro}")
    print(f"  utama  : {main}")
    print(f"  replay : {rp}")
    print(f"  csv    : fase={phases} video_time stimulus {min(stim_vt):.2f}-{max(stim_vt):.2f}s")
    print("  header : " + "; ".join(f"{k}={head.get(k)}" for k in (
        "aoi_sosial_sisi", "aoi_sosial_xywh", "aoi_geometris_xywh", "stimulus_intro_file", "stimulus_intro_detik",
        "stimulus_file", "stimulus_dicerminkan", "stimulus_durasi_file_detik")))
    print(f"  hasil  : {side_row.strip()}")
    print(f"  video  : {pg.inner_text('text=Video webcam >> xpath=..').strip()}")
    return uuid


with sync_playwright() as p:
    b = p.chromium.launch(headless=True, args=["--autoplay-policy=no-user-gesture-required",
                                               "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
                          **({"executable_path": sys.argv[2]} if len(sys.argv) > 2 else {}))
    ctx = b.new_context(viewport={"width": 1366, "height": 768})
    pg = new_page(ctx)
    pg.goto(BASE + "/login")
    pg.fill("#email", "operator@atensio.test"); pg.fill("#password", "atensio-demo"); pg.click("button[type=submit]")
    pg.wait_for_url("**/screening")
    u1 = run_session(pg, "s1")
    u2 = run_session(pg, "s2", full=True)
    run_session(pg, "s3", consent=False)
    # Peneliti: video webcam di replay, sinkron.
    ctx2 = b.new_context(viewport={"width": 1366, "height": 900})
    rp = new_page(ctx2)
    rp.goto(BASE + "/login")
    rp.fill("#email", "peneliti@atensio.test"); rp.fill("#password", "atensio-demo"); rp.click("button[type=submit]")
    rp.wait_for_load_state()
    rp.goto(BASE + f"/sesi/{u2}/replay")
    rp.wait_for_selector("#rpBody:not([hidden])", timeout=10000)
    rp.wait_for_function("document.getElementById('rpCam') && document.getElementById('rpCam').readyState >= 1", timeout=15000)
    cam0 = rp.evaluate("() => { const v = document.getElementById('rpCam'); return { dur: v.duration, t: +v.currentTime.toFixed(2) }; }")
    rp.click("#rpPlay"); rp.wait_for_timeout(3000); rp.click("#rpPlay")
    st = rp.evaluate("""() => { const v = document.getElementById('rpCam');
        const rt = parseFloat(document.getElementById('rpSeek').value);
        return { replay_t: +rt.toFixed(2), cam_t: +v.currentTime.toFixed(2), paused: v.paused }; }""")
    rp.screenshot(path=str(OUT / "peneliti_replay_webcam.png"), full_page=True)
    print("[peneliti] webcam awal:", cam0, "setelah putar 3 dtk:", st)
    b.close()
print("JS errors:", errors or "none")

from playwright.sync_api import sync_playwright
import json, time
DEMO="https://demo.us.espocrm.com/"
STAMP=time.strftime("%H%M%S")
FIRST,LAST="Avery",f"Probe{STAMP}"
out={}
def n(k,v):
    out[k]=v; print(f"{k}: {(json.dumps(v) if not isinstance(v,str) else v)[:500]}")
with sync_playwright() as p:
    b=p.chromium.launch(headless=True)
    pg=b.new_context(viewport={"width":1440,"height":900}).new_page()
    pg.goto(DEMO, wait_until="networkidle", timeout=60000)
    pg.click("#btn-login"); pg.wait_for_selector("a[href='#Contact']", timeout=60000)
    pg.goto(DEMO+"?l=en_US#Contact/create", wait_until="networkidle", timeout=60000)
    pg.wait_for_selector("input[data-name='firstName']", timeout=60000)
    n("form_ready", True)

    pg.fill("input[data-name='firstName']", FIRST)
    pg.fill("input[data-name='lastName']", LAST)
    pg.fill(".cell[data-name='emailAddress'] input[type='email']", f"avery.probe{STAMP}@example.invalid")
    pg.locator(".cell[data-name='phoneNumber'] input").nth(0).fill("+15550100")
    n("filled_values", {
        "firstName": pg.input_value("input[data-name='firstName']"),
        "lastName": pg.input_value("input[data-name='lastName']"),
        "email": pg.input_value(".cell[data-name='emailAddress'] input[type='email']"),
    })
    pg.screenshot(path="phase0/findings/05-filled.png", full_page=True)

    t0=time.time()
    pg.click("button[data-name='save']")
    saved=False
    try:
        pg.wait_for_url("**view/**", timeout=45000); saved=True
    except Exception as e:
        n("save_route_error", type(e).__name__)
    n("save_seconds", round(time.time()-t0,2))
    n("url_after_save", pg.url)
    n("record_id", pg.url.split("/view/")[-1] if "/view/" in pg.url else None)
    n("saved_routed", saved)
    pg.screenshot(path="phase0/findings/06-saved.png", full_page=True)

    # Independent verification through the list search, not the save response.
    pg.goto(DEMO+"?l=en_US#Contact", wait_until="networkidle", timeout=60000)
    pg.wait_for_selector("input.text-filter", timeout=60000)
    pg.fill("input.text-filter", LAST); pg.press("input.text-filter","Enter")
    pg.wait_for_timeout(4000)
    rows=pg.eval_on_selector_all("tr[data-id]","els=>els.map(e=>({id:e.getAttribute('data-id'),t:e.innerText.replace(/\\s+/g,' ').slice(0,70)}))")
    n("search_rows", rows)
    n("VERIFIED", any(LAST in r["t"] for r in rows))
    pg.screenshot(path="phase0/findings/07-verified.png", full_page=True)
    b.close()
open("phase0/findings/save-probe.json","w").write(json.dumps(out,indent=2))

from playwright.sync_api import sync_playwright
import json
DEMO="https://demo.us.espocrm.com/"
with sync_playwright() as p:
    b=p.chromium.launch(headless=True)
    pg=b.new_context(viewport={"width":1440,"height":900}).new_page()
    pg.goto(DEMO, wait_until="networkidle", timeout=60000)
    pg.click("#btn-login"); pg.wait_for_selector("a[href='#Contact']", timeout=60000)
    pg.goto(DEMO+"?l=en_US#Contact/create", wait_until="networkidle", timeout=60000)
    pg.wait_for_timeout(5000)
    print(json.dumps(pg.eval_on_selector_all("input,textarea,select,button",
      """els=>els.filter(e=>!!(e.offsetWidth||e.offsetHeight)).map(e=>({
          tag:e.tagName.toLowerCase(), own_data_name:e.getAttribute('data-name'),
          parent_data_name:(e.parentElement&&e.parentElement.getAttribute('data-name'))||null,
          cell:(e.closest('.cell')&&e.closest('.cell').getAttribute('data-name'))||null,
          ph:e.getAttribute('placeholder'), type:e.getAttribute('type'),
          cls:(e.className||'').slice(0,46), text:(e.innerText||'').trim().slice(0,16)}))"""), indent=1))
    b.close()

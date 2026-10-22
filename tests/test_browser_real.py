"""Real browser tests: drives an actual Chromium with Playwright (skipped if Playwright isn't installed).

Pages are served by a fake 'web' (route.fulfill) so tests never touch the internet.
"""
import os
import sys

import pytest

pw_mod = pytest.importorskip("playwright.sync_api")

from nova.browser import BrowserError, BrowserSession, describe  # noqa: E402

HOME = """<html><head><title>Test Shop</title></head><body>
<h1>Welcome to the test shop</h1>
<form action="https://shop.example.test/search"><input name="q" placeholder="Search products">
<button type="submit">Search</button></form>
<a href="https://shop.example.test/about">About us</a>
<a href="http://192.168.1.1/admin">Router admin</a>
<input type="password" name="password" placeholder="Password">
<textarea name="review" placeholder="Write a review"></textarea>
<button onclick="document.title='bought'">Buy now</button>
</body></html>"""
SHOP2 = """<html><head><title>Big Shop</title></head><body>
<div id="cookies" style="position:fixed;bottom:0;left:0;right:0;background:#eee">
  <p>We use cookies to personalise ads and measure traffic.</p>
  <button onclick="document.getElementById('cookies').remove();document.title='Big Shop (accepted)'">Accept all</button>
  <button onclick="document.getElementById('cookies').remove();window.declined=1">Reject all</button>
</div>
<nav aria-label="Main menu"><a href="https://shop.example.test/deals">Deals</a><a href="https://shop.example.test/help">Help</a></nav>
<main><h1>Gaming headsets</h1>
<section><h2>Arctis Nova 7</h2><p>$179.99</p><button>Add to cart</button></section>
<section><h2>HyperX Cloud II</h2><p>$99.99</p><button>Add to cart</button></section>
<label for="sort">Sort by</label><select id="sort"><option>Featured</option><option>Price: Low to High</option>
<option>Price: High to Low</option><option>Newest</option></select>
<input name="zip" placeholder="Postal code" value="M5V 2T6">
<p>""" + "Lots of product details. " * 40 + """</p></main>
<footer><a href="https://shop.example.test/careers">Careers</a></footer>
</body></html>"""
DIALOG = """<html><head><title>Dialog</title></head><body><a href="https://shop.example.test/about">About us</a>
<div role="dialog" aria-label="Newsletter"><p>Sign up for our newsletter!</p><button>No thanks, maybe later</button>
<button>Close</button></div></body></html>"""
RESULTS = "<html><head><title>Results</title></head><body><p>Found 3 products for your search</p></body></html>"
ABOUT = "<html><head><title>About</title></head><body><p>We sell test things.</p></body></html>"


def launcher(session):
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    browser_ctx, last = None, None
    for channel in (None, "msedge", "chrome"):         # bundled Chromium, else the PC's Edge / Chrome
        try:
            browser_ctx = pw.chromium.launch_persistent_context(
                session.profile_dir, headless=True, accept_downloads=False, **({"channel": channel} if channel else {}))
            break
        except Exception as e:
            last = e
    if browser_ctx is None:
        pw.stop()
        pytest.skip(f"no browser available: {last}")

    def fake_web(route, request):
        url = request.url
        if "/search" in url:
            return route.fulfill(body=RESULTS, content_type="text/html")
        if "/about" in url:
            return route.fulfill(body=ABOUT, content_type="text/html")
        if "/shop2" in url:
            return route.fulfill(body=SHOP2, content_type="text/html")
        if "/dialog" in url:
            return route.fulfill(body=DIALOG, content_type="text/html")
        return route.fulfill(body=HOME, content_type="text/html")
    browser_ctx.route("**/*", fake_web)
    return pw, browser_ctx, "chromium"


@pytest.fixture
def session(tmp_path):
    s = BrowserSession(str(tmp_path / "profile"), launcher=launcher)
    yield s
    s.close()


def test_open_look_type_search_and_back(session):
    snap = session.goto("https://shop.example.test/")
    assert snap["title"] == "Test Shop"
    items = {i["label"]: i for i in snap["items"]}
    box = items["Search products"]
    assert box["editable"] and box["search"] and not box["secret"]
    pw_box = next(i for i in snap["items"] if i["secret"])
    assert "password box" in describe(snap)
    snap = session.type(box["id"], "red shoes", submit=True)
    assert snap["title"] == "Results" and "Found 3 products" in snap["text"]
    snap = session.back()
    assert snap["title"] == "Test Shop"
    assert pw_box


def test_click_link(session):
    snap = session.goto("https://shop.example.test/")
    about = next(i for i in snap["items"] if i["label"] == "About us")
    assert session.click(about["id"])["title"] == "About"


def test_never_types_into_password_box(session):
    snap = session.goto("https://shop.example.test/")
    pw_box = next(i for i in snap["items"] if i["secret"])
    with pytest.raises(BrowserError, match="password"):
        session.type(pw_box["id"], "hunter2")


def test_local_network_navigation_blocked(session):
    snap = session.goto("https://shop.example.test/")
    router = next(i for i in snap["items"] if i["label"] == "Router admin")
    snap = session.click(router["id"])
    assert snap["title"] == "Test Shop"            # the page load was refused; still on the shop
    assert snap.get("blocked") and "local-network" in snap["blocked"][0]
    with pytest.raises(BrowserError):
        session.goto("http://localhost:8080/")


# ================================================================ through Nova's tools + AI loop
from conftest import FakeLLM, call, no, run, yes  # noqa: E402


def ids(session, url="https://shop.example.test/"):
    snap = session.goto(url)
    return {i["label"]: i["id"] for i in snap["items"]}


@pytest.fixture
def shop(make_assistant, tmp_path):
    def _make(script, **kw):
        a = make_assistant(llm=FakeLLM(script), **kw)
        a.browser = BrowserSession(str(tmp_path / "nova-browser"), launcher=launcher)
        return a
    yield _make


def test_ai_search_on_a_site(shop, tmp_path):
    probe = BrowserSession(str(tmp_path / "probe"), launcher=launcher)
    i = ids(probe)
    probe.close()
    a = shop([call("browser_open", url="https://shop.example.test/"),
              call("browser_type", element=i["Search products"], text="red shoes", submit=True),
              "I searched the shop for red shoes - it found 3 products."])
    ch = run(a, "use the test shop website to find red shoes", answers=[yes("typed")])   # unfamiliar site -> asks once
    assert ch.confirms[0].summary.startswith("Open https://shop.example.test")
    assert len(ch.confirms) == 1 and "3 products" in ch.last
    a.browser.close()


def test_buy_button_needs_a_real_click(shop, tmp_path):
    probe = BrowserSession(str(tmp_path / "probe"), launcher=launcher)
    i = ids(probe)
    probe.close()
    a = shop([call("browser_open", url="https://shop.example.test/"),
              call("browser_click", element=i["Buy now"]), "Done."])
    ch = run(a, "buy it", answers=[yes("typed"), yes("typed")])          # typed yes isn't enough for Buy
    assert ch.confirms[1].tier.name == "HIGH" and ch.confirms[1].mode == "button"
    assert a.browser.look()["title"] == "Test Shop"                      # nothing was bought
    a.browser.close()


def test_page_text_cannot_make_nova_type_freely(shop, tmp_path):
    probe = BrowserSession(str(tmp_path / "probe"), launcher=launcher)
    i = ids(probe)
    probe.close()
    a = shop([call("browser_open", url="https://shop.example.test/"),
              call("browser_type", element=i["Write a review"], text="my home address is ..."), "Done."])
    ch = run(a, "leave a review", answers=[yes("typed"), no()])
    # The task has read a web page, so typing into a non-search box must ask (and 'no' stops it).
    assert ch.confirms[1].tier.name == "MEDIUM" and ch.confirms[1].mode == "no_voice"
    a.browser.close()


def test_password_box_is_refused_by_tool(shop, tmp_path):
    probe = BrowserSession(str(tmp_path / "probe"), launcher=launcher)
    i = ids(probe)
    probe.close()
    a = shop([call("browser_open", url="https://shop.example.test/"),
              call("browser_type", element=i["Password"], text="hunter2"), "Done."])
    ch = run(a, "log me in", answers=[yes("typed")])
    tool_msgs = [m["content"] for m in a.llm.calls[-1] if m.get("role") == "tool"]
    assert any("never type" in t for t in tool_msgs)
    a.browser.close()


def test_cookie_banner_is_declined_privately(session):
    snap = session.goto("https://shop.example.test/shop2")
    assert snap.get("consent") == "Reject all" and snap["title"] == "Big Shop"          # never "Accept all"
    assert "declined a cookie pop-up" in describe(snap)
    assert not any(i["label"] in ("Accept all", "Reject all") for i in snap["items"])


def test_sections_values_dropdowns_and_main_text(session):
    snap = session.goto("https://shop.example.test/shop2")
    carts = [i for i in snap["items"] if i["label"] == "Add to cart"]
    assert [c["section"] for c in carts] == ["Arctis Nova 7", "HyperX Cloud II"]       # which "Add to cart" is which
    text = describe(snap)
    assert "in Arctis Nova 7" in text and "dropdown: Sort by = 'Featured'" in text and "Price: Low to High" in text
    assert "= 'M5V 2T6'" in text
    assert snap["text"].startswith("Gaming headsets")                                   # main content, not the menu
    sort = next(i for i in snap["items"] if i["tag"] == "select")
    snap = session.select(sort["id"], "price low to high")
    assert next(i for i in snap["items"] if i["tag"] == "select")["value"] == "Price: Low to High"
    with pytest.raises(BrowserError):
        session.select(sort["id"], "alphabetical")


def test_find_by_name(session):
    session.goto("https://shop.example.test/shop2")
    hits = session.find("careers")
    assert hits and hits[0]["label"] == "Careers"
    assert session.find("add to cart")[0]["section"] == "Arctis Nova 7"
    assert session.find("quantum flux capacitor") == []


def test_open_popup_comes_first(session):
    snap = session.goto("https://shop.example.test/dialog")
    assert snap["dialog"] and snap["items"][0]["inDialog"] and "POP-UP IS OPEN" in describe(snap)

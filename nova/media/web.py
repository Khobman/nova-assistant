"""Playing things on websites in Nova's browser: YouTube videos, Netflix (and Disney+ / Prime Video) titles,
and picking things that are on the page right now ("play the second video", "the one by MrBeast").

Everything goes through Nova's browser (nova/browser.py), so its safety checks still apply to every page
load: no local-network addresses, no download links, never typing into password boxes. Nova never signs
in for you - if a site needs you to sign in, Nova brings its window to the front and asks you to do it once.
"""
from __future__ import annotations
import re
from urllib.parse import quote, quote_plus, urlparse

from ..browser import BrowserError, navigation_problem
from .matching import Item, choose, ordinal, split_by

YOUTUBE_ITEMS_JS = r"""
() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const isJunk = s => !s || /^(\d+:)?\d+:\d+/.test(s) || /^(now playing|live|new|shorts|4k|cc|hd)$/i.test(s);
  const out = [];
  const sel = 'ytd-video-renderer, ytd-rich-item-renderer, ytd-compact-video-renderer, ytd-grid-video-renderer, ' +
              'ytd-playlist-renderer, ytd-radio-renderer, yt-lockup-view-model, ytd-reel-item-renderer';
  const seen = new Set();
  for (const el of document.querySelectorAll(sel)) {
    if (el.closest('ytd-ad-slot-renderer, ytd-promoted-video-renderer, ytd-in-feed-ad-layout-renderer, ytd-display-ad-renderer')) continue;
    if (el.parentElement && el.parentElement.closest(sel)) continue;          // nested renderer: handled by its parent
    // the title: the dedicated title element first, never the thumbnail's duration badge
    const tEl = el.querySelector('#video-title, a#video-title-link, .yt-lockup-metadata-view-model__title, ' +
                                 '.yt-lockup-metadata-view-model-wiz__title, h3 a, h3');
    let title = '';
    if (tEl) title = clean(tEl.getAttribute('title') || tEl.getAttribute('aria-label') || tEl.textContent);
    if (isJunk(title)) {
      for (const a of el.querySelectorAll('a[title], a[aria-label]')) {
        const t = clean(a.getAttribute('title') || a.getAttribute('aria-label'));
        if (!isJunk(t)) { title = t; break; }
      }
    }
    title = title.replace(/\s+\d+ (?:minutes?|seconds?|hours?).*$/i, '');   // aria-labels add "by X 10 minutes ..."
    const link = (tEl && tEl.closest('a[href]')) || (tEl && tEl.querySelector && tEl.querySelector('a[href]')) ||
                 el.querySelector('a[href*="/watch?v="], a[href*="/shorts/"], a[href*="list="]');
    const href = link ? link.href : '';
    if (isJunk(title) || !/\/watch\?v=|\/shorts\/|[?&]list=/.test(href) || seen.has(href)) continue;
    seen.add(href);
    const r = el.getBoundingClientRect();
    if (r.width < 20 || r.height < 20) continue;
    const ch = el.querySelector('ytd-channel-name #text, ytd-channel-name a, .yt-content-metadata-view-model__metadata-text, ' +
                                '.yt-content-metadata-view-model-wiz__metadata-text, #channel-name #text, ' +
                                'a[href^="/@"], a[href*="/channel/"]');
    let by = ch ? clean(ch.textContent) : '';
    if (!by) {                                   // newer layout: first metadata line under the title
      const meta = el.querySelector('[class*="metadata-row"], [class*="metadata"] span');
      by = meta ? clean(meta.textContent).split(/ • |·/)[0] : '';
    }
    if (by === title) by = '';
    out.push({title: title.slice(0, 160), by: by.slice(0, 80), href,
              top: r.top + scrollY, left: r.left, inView: r.top < innerHeight && r.bottom > 60,
              shorts: href.includes('/shorts/')});
  }
  return out;
}
"""

LINK_ITEMS_JS = r"""
(hrefPattern) => {
  const re = new RegExp(hrefPattern);
  const out = [], seen = new Set();
  for (const a of document.querySelectorAll('a[href]')) {
    const href = a.href || '';
    if (!re.test(href) || seen.has(href)) continue;
    const r = a.getBoundingClientRect();
    if (r.width < 20 || r.height < 20) continue;
    const img = a.querySelector('img[alt]');
    const label = (a.getAttribute('aria-label') || (img && img.alt) || a.title || a.textContent || '').trim().replace(/\s+/g, ' ');
    if (!label) continue;
    seen.add(href);
    out.push({title: label.slice(0, 160), by: '', href, top: r.top + scrollY, left: r.left,
              inView: r.top < innerHeight && r.bottom > 0});
  }
  return out;
}
"""

STREAMING = {
    # service: (search URL, links that start playback / open a title, sign-in markers)
    "netflix": ("https://www.netflix.com/search?q={q}", r"netflix\.com/(watch|title)/\d+", ("/login", "/signup")),
    "disney plus": ("https://www.disneyplus.com/search?q={q}", r"disneyplus\.com/.*(video|movies|series|browse/entity)",
                    ("/login", "/identity")),
    "prime video": ("https://www.primevideo.com/search/ref=atv_nb_sr?phrase={q}", r"primevideo\.com/.*detail",
                    ("/ap/signin",)),
}
DOMAINS = {"netflix": "netflix.com", "disney plus": "disneyplus.com", "prime video": "primevideo.com"}
VIDEO_KEYS = {  # action -> (YouTube key, Netflix key)
    "pause": ("k", "Space"), "play": ("k", "Space"), "fullscreen": ("f", "f"), "exit_fullscreen": ("Escape", "Escape"),
    "captions": ("c", None), "mute": ("m", "m"), "next": ("Shift+N", None), "forward": ("l", "ArrowRight"),
    "back": ("j", "ArrowLeft"), "theater": ("t", None),
}


class SignInNeeded(BrowserError):
    pass


class ProfileNeeded(BrowserError):
    def __init__(self, names: list[str]):
        super().__init__("Which profile?")
        self.names = names


def _check(url: str, host_end: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if not (host == host_end or host.endswith("." + host_end)):
        raise BrowserError(f"That link left {host_end}, so I didn't open it.")
    why = navigation_problem(url, [])
    if why:
        raise BrowserError(f"I won't open that: {why}.")
    return url


def _items(raw: list[dict], reading_order: bool) -> list[Item]:
    rows = sorted(raw, key=lambda r: (round(r["top"] / 60), r["left"])) if reading_order else raw
    return [Item(label=(r["title"] + (f" by {r['by']}" if r.get("by") else "")), title=r["title"], by=r.get("by", ""),
                 kind="short" if r.get("shorts") else "video", rank=i, ref=r["href"],
                 extra={"inView": r.get("inView", True)}) for i, r in enumerate(rows)]


def _ensure_playing(page) -> bool:
    try:
        page.wait_for_selector("video", timeout=12000)
        page.wait_for_timeout(1500)
        paused = page.evaluate("() => { const v = document.querySelector('video'); return !v || v.paused; }")
        if paused:
            page.evaluate("() => { const v = document.querySelector('video'); if (v) v.play().catch(() => {}); }")
            page.wait_for_timeout(800)
            paused = page.evaluate("() => { const v = document.querySelector('video'); return !v || v.paused; }")
        return not paused
    except Exception:
        return False


# ================================================================ YouTube
def youtube_play(session, request: str) -> dict:
    title, by = split_by(request)
    query = f"{title} {by}".strip()
    wants_shorts = "short" in request.lower()

    def job(page):
        url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
        page.goto(url, wait_until="domcontentloaded", timeout=25000)
        page.bring_to_front()
        try:
            page.wait_for_selector("ytd-video-renderer, yt-lockup-view-model", timeout=10000)
        except Exception:
            pass
        page.wait_for_timeout(600)
        items = [i for i in _items(page.evaluate(YOUTUBE_ITEMS_JS), reading_order=False)
                 if wants_shorts or i.kind != "short"]
        if not items:
            raise BrowserError(f"YouTube didn't show any videos for “{query}”.")
        pick, score = choose(title, items, by=by, min_score=0.35)
        pick = pick or items[0]
        page.goto(_check(pick.ref, "youtube.com"), wait_until="domcontentloaded", timeout=25000)
        playing = _ensure_playing(page)
        return {"title": pick.title, "by": pick.by, "playing": playing, "url": pick.ref}
    return session.with_page(job, timeout=75)


def pick_on_page(session, request: str) -> dict:
    """'the second video', 'the one by mrbeast', 'the minecraft one' - on whatever page Nova's browser shows."""
    target, by = split_by(re.sub(r"^(play|click|open|watch|pick|choose|select|start)\s+", "", request.strip(), flags=re.I))
    target = re.sub(r"\b(the\s+)?(one|video|result|link)\s+(about|called|named|titled|with)\b", "", target, flags=re.I).strip()

    def job(page):
        host = (urlparse(page.url).hostname or "").lower()
        if host.endswith("youtube.com"):
            raw = page.evaluate(YOUTUBE_ITEMS_JS)
            items = _items(raw, reading_order=True)
            visible = [i for i in items if i.extra.get("inView")] or items
            pool = visible if ordinal(target) else items
            domain = "youtube.com"
        else:
            svc = next((k for k, d in DOMAINS.items() if host == d or host.endswith("." + d)), None)
            pattern = STREAMING[svc][1] if svc else r"^https?://"
            raw = page.evaluate(LINK_ITEMS_JS, pattern)
            pool = _items(raw, reading_order=True)
            domain = ".".join(host.split(".")[-2:]) if host else ""
        if not pool:
            raise BrowserError("I don't see anything to pick on this page.")
        pick, score = choose(target or request, pool, by=by, min_score=0.45)
        if not pick:
            options = "; ".join(i.title[:50] for i in pool[:5])
            raise BrowserError(f"I'm not sure which one you mean. I can see: {options}")
        page.goto(_check(pick.ref, domain), wait_until="domcontentloaded", timeout=25000)
        playing = _ensure_playing(page) if domain in ("youtube.com", "netflix.com") else None
        return {"title": pick.title, "by": pick.by, "playing": playing, "url": pick.ref}
    return session.with_page(job, timeout=60)


# ================================================================ Netflix / Disney+ / Prime Video
def stream_play(session, service: str, title: str, profile: str | None = None) -> dict:
    if service not in STREAMING:
        raise BrowserError("I can play from Netflix, Disney+ and Prime Video.")
    search, pattern, signin = STREAMING[service]

    def job(page):
        page.goto(search.format(q=quote(title)), wait_until="domcontentloaded", timeout=25000)
        page.bring_to_front()
        page.wait_for_timeout(2000)
        if any(m in page.url for m in signin) or page.query_selector("input[type=password]"):
            raise SignInNeeded(f"{service.title()} needs you to sign in first. I opened it in my browser window - "
                               "sign in there once (I never type passwords), then ask me again.")
        profiles = page.query_selector_all('[data-uia="profile-link"], .profile-link, a.profile-link')
        if profiles:
            names = [(p.inner_text() or "").strip() for p in profiles]
            names = [n for n in names if n]
            if not profile and len(names) > 1:
                raise ProfileNeeded(names)
            pick, _ = choose(profile or names[0], [Item(label=n, rank=i) for i, n in enumerate(names)], min_score=0.3)
            idx = names.index(pick.label) if pick else 0
            profiles[idx].click()
            page.wait_for_timeout(2500)
            page.goto(search.format(q=quote(title)), wait_until="domcontentloaded", timeout=25000)
            page.wait_for_timeout(2000)
        items = _items(page.evaluate(LINK_ITEMS_JS, pattern), reading_order=False)
        if not items:
            raise BrowserError(f"I couldn't find “{title}” on {service.title()}.")
        pick, score = choose(title, items, min_score=0.5)
        pick = pick or items[0]
        url = pick.ref
        if service == "netflix":
            m = re.search(r"/(?:watch|title)/(\d+)", url)
            if m:
                url = f"https://www.netflix.com/watch/{m.group(1)}"     # start playback directly
        page.goto(_check(url, DOMAINS[service]), wait_until="domcontentloaded", timeout=25000)
        playing = _ensure_playing(page)
        return {"title": pick.title, "by": "", "playing": playing, "url": url}
    return session.with_page(job, timeout=75)


# ================================================================ controls
def video_control(session, action: str) -> str:
    def job(page):
        host = (urlparse(page.url).hostname or "").lower()
        if action == "skip_ad":
            btn = page.query_selector(".ytp-skip-ad-button, .ytp-ad-skip-button, .ytp-ad-skip-button-modern, "
                                      "button[id^='skip-button']")
            if not btn:
                return "There's no skippable ad right now."
            btn.click()
            return "Skipped the ad."
        if action == "skip_intro":
            btn = page.query_selector('[data-uia="player-skip-intro"], [data-uia="player-skip-recap"], .skip-credits a')
            if not btn:
                return "There's no Skip Intro button right now."
            btn.click()
            return "Skipped the intro."
        if action == "next_episode":
            btn = page.query_selector('[data-uia="next-episode-seamless-button"], [data-uia="control-next"]')
            if not btn:
                return "I don't see a next-episode button."
            btn.click()
            return "Next episode."
        keys = VIDEO_KEYS.get(action)
        if not keys:
            raise BrowserError("Video controls: pause, play, fullscreen, exit fullscreen, captions, mute, next, "
                               "forward, back, theater, skip ad, skip intro, next episode.")
        key = keys[1] if "netflix" in host else keys[0]
        if key is None:
            return "That control isn't available here."
        if action in ("pause", "play"):
            state = page.evaluate("""(want) => { const v = document.querySelector('video'); if (!v) return 'none';
                if (want === 'pause') { v.pause(); } else { v.play().catch(() => {}); } return v.paused ? 'paused' : 'playing'; }""",
                                  action)
            if state == "none":
                return "There's no video on the page."
            return "Paused." if action == "pause" else "Playing."
        page.bring_to_front()
        page.keyboard.press(key)
        return {"fullscreen": "Full screen.", "exit_fullscreen": "Exited full screen.", "captions": "Captions toggled.",
                "mute": "Mute toggled.", "next": "Next video.", "forward": "Skipped forward.", "back": "Went back a bit.",
                "theater": "Theater mode toggled."}.get(action, "Done.")
    return session.with_page(job, timeout=30)

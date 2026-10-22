"""Nova's own browser window, which Nova can navigate: open pages, see what's
on them, click, type into search boxes, scroll.

Why a separate window? Chrome locks your normal profiles while Chrome is open
and (since Chrome 136) refuses to let tools drive them. So Nova uses its own
Chrome (or Edge) profile in %APPDATA%\\Nova\\browser. Sign in to the sites you
want once; it remembers, like any browser. Your normal Chrome is untouched.

Safety, enforced here (below the AI):
  * Every page load (including links and redirects) is checked: http/https
    only, no local-network or raw-IP addresses, no blocked domains, no
    download links. Downloads are switched off entirely.
  * Nova never types into password, card or one-time-code fields.
  * Page text is marked as untrusted, so a page can't boss the AI around
    (see the risk rules in tools/browse.py).

Playwright objects only work on the thread that created them, so everything
runs on one dedicated browser thread; other threads hand it jobs.
"""
from __future__ import annotations
import os
import queue
import re
import threading
from urllib.parse import urlparse

from .security import validators

SNAPSHOT_JS = r"""
(maxItems) => {
  const sel = 'a[href], button, input:not([type=hidden]), textarea, select, [role=button], [role=link], [role=tab],' +
              '[role=menuitem], [role=checkbox], [role=radio], [role=option], [role=combobox], [role=searchbox],' +
              '[role=textbox], [role=switch], [contenteditable=""], [contenteditable=true], summary';
  document.querySelectorAll('[data-nova-id]').forEach(e => e.removeAttribute('data-nova-id'));
  const vw = innerWidth, vh = innerHeight, items = [], seen = new Set();
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4 || el.disabled) continue;
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || st.opacity === '0') continue;
    const inView = r.bottom > 0 && r.right > 0 && r.top < vh && r.left < vw;
    const isField = ['input', 'textarea', 'select'].includes(el.tagName.toLowerCase()) &&
                    !['button', 'submit', 'reset', 'image'].includes((el.getAttribute('type') || '').toLowerCase());
    let forLabel = '';
    if (el.id) { try { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
      if (l) forLabel = l.innerText.trim(); } catch (e) {} }
    if (!forLabel && el.closest && el.closest('label')) forLabel = el.closest('label').innerText.trim();
    const lb = el.getAttribute('aria-labelledby');
    const byId = lb ? lb.split(/\s+/).map(i => (document.getElementById(i) || {}).innerText || '').join(' ').trim() : '';
    // Form fields are named by what they're FOR (their label), never by what's typed in them or their options.
    let label = (isField ? (el.getAttribute('aria-label') || byId || forLabel || el.placeholder || el.title || el.name || '')
                         : (el.getAttribute('aria-label') || byId || el.innerText || el.value || el.title ||
                            el.getAttribute('alt') || forLabel || el.name || '')).trim().replace(/\s+/g, ' ');
    if (!label) { const img = el.querySelector('img[alt]'); if (img) label = img.alt; }
    label = label.slice(0, 90);
    const tag = el.tagName.toLowerCase(), type = (el.getAttribute('type') || '').toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase();
    const key = tag + '|' + label + '|' + Math.round(r.top) + '|' + Math.round(r.left);
    if (seen.has(key)) continue; seen.add(key);
    const ac = (el.getAttribute('autocomplete') || '').toLowerCase();
    const nm = ((el.name || '') + ' ' + (el.id || '')).toLowerCase();
    const hint = (nm + ' ' + (el.placeholder || '') + ' ' + (el.getAttribute('aria-label') || '')).toLowerCase();
    const editable = (tag === 'input' && !['button','submit','checkbox','radio','image','reset','file','color','range'].includes(type))
                     || tag === 'textarea' || el.isContentEditable || ['textbox','searchbox','combobox'].includes(role);
    items.push({el, inView, top: r.top, info: {
      tag, type, role, label, editable,
      href: tag === 'a' ? String(el.href).slice(0, 300) : '',
      secret: type === 'password' || /password|cc-|one-time-code|csc|cvc/.test(ac) || /passw|cvv|cvc|card.?num|cardnumber|ssn|pin\b/.test(nm),
      search: type === 'search' || role === 'searchbox' || /search|query|\bq\b|find/.test(hint),
      checked: el.checked === true,
    }});
  }
  // An open pop-up / dialog: its items come first (that's what the person sees and has to deal with).
  const dialogs = [...document.querySelectorAll('dialog[open], [role=dialog], [role=alertdialog], [aria-modal=true]')]
    .filter(d => { const r = d.getBoundingClientRect(); const st = getComputedStyle(d);
                   return r.width > 50 && r.height > 50 && st.display !== 'none' && st.visibility !== 'hidden'; });
  for (const it of items) it.inDialog = dialogs.some(d => d.contains(it.el));
  items.sort((a, b) => (b.inDialog - a.inDialog) || (b.inView - a.inView) || (a.top - b.top));
  const sectionOf = (el) => {
    for (let p = el.parentElement, n = 0; p && n < 12; p = p.parentElement, n++) {
      const tag = p.tagName.toLowerCase();
      if (['nav','header','footer','aside','form','section','article','dialog','main','li'].includes(tag) ||
          ['navigation','dialog','search','banner','contentinfo','region','listitem'].includes(p.getAttribute('role'))) {
        const lab = p.getAttribute('aria-label') || (p.querySelector('h1,h2,h3,h4,legend') || {}).innerText || '';
        const name = lab.trim().replace(/\s+/g, ' ').slice(0, 40);
        if (name && name !== '' ) return name;
        if (['nav','header','footer'].includes(tag)) return tag === 'nav' ? 'menu' : tag;
      }
    }
    return '';
  };
  const out = [];
  items.slice(0, maxItems).forEach((it, i) => {
    const el = it.el, info = it.info;
    el.setAttribute('data-nova-id', String(i + 1)); info.id = i + 1; info.inView = it.inView; info.inDialog = it.inDialog;
    info.section = sectionOf(el);
    if (info.editable && !info.secret && typeof el.value === 'string' && el.value) info.value = el.value.slice(0, 60);
    if (info.tag === 'select') {
      info.options = [...el.options].slice(0, 12).map(o => o.text.trim().slice(0, 40));
      info.value = (el.selectedOptions[0] || {}).text || '';
    }
    out.push(info); });
  const main = document.querySelector('main, article, [role=main]');
  const mainText = main ? main.innerText : '';
  const text = ((mainText && mainText.length > 400) ? mainText : (document.body ? document.body.innerText : ''))
               .replace(/\n{3,}/g, '\n\n');
  return {title: document.title.slice(0, 150), url: location.href, items: out, text: text.slice(0, 12000),
          scrollY: Math.round(scrollY), height: document.documentElement.scrollHeight, vh, dialog: dialogs.length > 0};
}
"""

# Cookie / consent pop-ups: Nova picks the most private choice for you, so they stop getting in the way.
CONSENT_JS = r"""
() => {
  const reject = /^(reject all|reject|decline|decline all|refuse all|refuse|deny|deny all|necessary only|only necessary|
    use necessary cookies only|only essential cookies|essential cookies only|reject non-essential|reject optional cookies|
    continue without accepting|no,? thanks|i do not agree|do not accept)$/i;
  const about = /cookie|consent|privacy|tracking|personali[sz]/i;
  const nodes = document.querySelectorAll('button, [role=button], a[role=button], input[type=button], input[type=submit]');
  for (const el of nodes) {
    const t = (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ');
    if (!t || t.length > 50 || !reject.test(t.replace(/\n/g, ' '))) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) continue;
    let box = el, ok = false;
    for (let i = 0; i < 8 && box; i++, box = box.parentElement) if (about.test(box.innerText || '')) { ok = true; break; }
    if (!ok) continue;
    el.click();
    return t;
  }
  return '';
}
""".replace("\n    ", "")

LOCAL_HOST = re.compile(r"^(localhost|.*\.(local|internal|lan|home|corp))$|^\d{1,3}(\.\d{1,3}){3}$|:")


class BrowserError(Exception):
    pass


def navigation_problem(url: str, blocked_domains: list[str]) -> str | None:
    """Why the browser must not load this page, or None if it's fine."""
    try:
        p = urlparse(url)
    except ValueError:
        return "the address is broken"
    if p.scheme in ("about", "chrome-error") and url.startswith(("about:blank", "chrome-error://")):
        return None
    if p.scheme not in ("http", "https"):
        return f"'{p.scheme}:' links aren't allowed"
    host = (p.hostname or "").lower().rstrip(".")
    if not host or LOCAL_HOST.match(host):
        return "local-network and raw IP addresses aren't allowed"
    # Re-use the main link rules (lookalikes are only warnings there; here we only hard-block).
    v = validators.validate_url("https://" + url.split("://", 1)[1], set(), blocked_domains)
    if not v.allowed and "unusual port" not in v.reason:
        return v.reason
    return None


class BrowserSession:
    """Owns the Playwright browser on a dedicated thread. Cheap to create; launches on first use."""

    def __init__(self, profile_dir: str, blocked_domains=lambda: [], launcher=None, max_items: int = 60):
        self.profile_dir = profile_dir
        self.blocked_domains = blocked_domains
        self.max_items = max_items
        self._launcher = launcher               # tests inject a fake
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._pw = self._ctx = self._page = None
        self.elements: dict[int, dict] = {}
        self.blocked: list[str] = []
        self.channel = ""
        self.consent = ""                       # cookie pop-up Nova just declined
        self._signin = None                     # the plain Chrome window used for signing in
        self.last_url = ""

    # ------------------------------------------------------------ thread plumbing
    def call(self, fn, timeout: float = 45):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, daemon=True, name="nova-browser")
            self._thread.start()
        box = {"ev": threading.Event()}
        self._jobs.put((fn, box))
        if not box["ev"].wait(timeout):
            raise BrowserError("The browser took too long to respond.")
        if "err" in box:
            raise box["err"]
        return box.get("res")

    def _loop(self):
        while True:
            try:
                # While a page is open, keep Playwright's event loop turning (so pages keep loading
                # and our safety checks keep running) even when Nova isn't actively doing anything.
                if self._page is not None and not self._page.is_closed():
                    try:
                        job = self._jobs.get_nowait()
                    except queue.Empty:
                        try:
                            self._page.wait_for_timeout(60)
                        except Exception:
                            self._reset()
                        continue
                else:
                    job = self._jobs.get()
            except Exception:
                continue
            fn, box = job
            try:
                box["res"] = fn()
            except BrowserError as e:
                box["err"] = e
            except Exception as e:      # Playwright errors -> friendly message
                msg = str(e).split("\n")[0][:200]
                if "closed" in msg.lower() or "target" in msg.lower():
                    self._reset()
                    box["err"] = BrowserError("The browser window was closed. Ask again and I'll reopen it.")
                else:
                    box["err"] = BrowserError(f"The page didn't cooperate: {msg}")
            finally:
                box["ev"].set()

    def _reset(self):
        for obj in (self._ctx,):
            try:
                obj and obj.close()
            except Exception:
                pass
        try:
            self._pw and self._pw.stop()
        except Exception:
            pass
        self._pw = self._ctx = self._page = None
        self.elements = {}

    # ------------------------------------------------------------ launching (browser thread only)
    def _ensure(self):
        if self._page is not None and not self._page.is_closed():
            return self._page
        if self._ctx is not None:
            try:
                live = [p for p in self._ctx.pages if not p.is_closed()]
                if live:
                    self._page = live[-1]
                    return self._page
                self._page = self._ctx.new_page()
                return self._page
            except Exception:
                self._reset()
        if self._signin is not None and self._signin.poll() is None:
            raise BrowserError("You're still signing in. Close that Chrome window when you're done, then ask again.")
        self._signin = None
        if self._launcher:
            self._pw, self._ctx, self.channel = self._launcher(self)
        else:
            self._pw, self._ctx, self.channel = self._launch_real()
        self._ctx.route("**/*", self._route)
        self._ctx.on("page", self._on_new_page)
        pages = [p for p in self._ctx.pages if not p.is_closed()]
        self._page = pages[0] if pages else self._ctx.new_page()
        return self._page

    def _launch_real(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise BrowserError("Website control isn't installed in this build of Nova.")
        os.makedirs(self.profile_dir, exist_ok=True)
        from .proc import clean_launch
        with clean_launch():                    # the driver (and Chrome under it) mustn't inherit Nova's DLL folder
            pw = sync_playwright().start()
        last = None
        for channel in ("chrome", "msedge"):
            try:
                ctx = pw.chromium.launch_persistent_context(
                    self.profile_dir, channel=channel, headless=False, no_viewport=True, accept_downloads=False,
                    args=["--no-first-run", "--no-default-browser-check", "--disable-features=Translate",
                          "--autoplay-policy=no-user-gesture-required", "--start-maximized"],
                    # Let Chrome install its video-protection component (needed by Netflix, Disney+ ...)
                    # and hide the "controlled by automated software" bar.
                    ignore_default_args=["--disable-component-update", "--enable-automation"])
                return pw, ctx, channel
            except Exception as e:
                last = e
        pw.stop()
        raise BrowserError(f"I couldn't start Chrome or Edge ({type(last).__name__}).")

    def _on_new_page(self, page):
        self._page = page                       # follow new tabs / pop-ups

    def _route(self, route, request):
        try:
            if request.resource_type == "document":
                why = navigation_problem(request.url, self.blocked_domains())
                if why:
                    self.blocked.append(f"{request.url[:100]} ({why})")
                    return route.abort("blockedbyclient")
            return route.fallback()
        except Exception:
            try:
                route.fallback()
            except Exception:
                pass

    # ------------------------------------------------------------ operations (run on the browser thread)
    def _settle(self, page):
        try:
            page.wait_for_load_state("domcontentloaded", timeout=8000)
        except Exception:
            pass
        try:                                    # pages that keep loading content (search results, feeds)
            page.wait_for_load_state("networkidle", timeout=2500)
        except Exception:
            pass
        page.wait_for_timeout(350)
        self.consent = ""
        try:
            declined = page.evaluate(CONSENT_JS)
            if declined:
                self.consent = declined
                page.wait_for_timeout(600)
        except Exception:
            pass

    def _snapshot(self) -> dict:
        page = self._ensure()
        snap = page.evaluate(SNAPSHOT_JS, self.max_items)
        self.elements = {it["id"]: it for it in snap["items"]}
        if self.consent:
            snap["consent"] = self.consent
        if snap.get("url", "").startswith("http"):
            self.last_url = snap["url"]
        return snap

    def find(self, text: str) -> list[dict]:
        """Items on the whole page whose label matches the words (best first). Updates the numbers."""
        def job():
            snap = self._snapshot()
            return rank_items(snap["items"], text)
        return self.call(job)

    def goto(self, url: str) -> dict:
        def job():
            why = navigation_problem(url, self.blocked_domains())
            if why:
                raise BrowserError(f"I won't open that page: {why}.")
            page = self._ensure()
            self.blocked.clear()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=25000)
            except Exception as e:
                if self.blocked:
                    raise BrowserError("That page was blocked for safety: " + self.blocked[-1])
                raise e
            page.bring_to_front()
            self._settle(page)
            return self._snapshot()
        return self.call(job)

    def look(self) -> dict:
        return self.call(self._snapshot)

    def element(self, eid: int) -> dict | None:
        return self.elements.get(eid)

    def with_page(self, fn, timeout: float = 60):
        """Run fn(page) on the browser thread (for site-specific helpers like YouTube and Netflix)."""
        def job():
            page = self._ensure()
            self.blocked.clear()
            return fn(page)
        return self.call(job, timeout=timeout)

    def click(self, eid: int) -> dict:
        def job():
            page = self._ensure()
            self.blocked.clear()
            loc = page.locator(f'[data-nova-id="{int(eid)}"]').first
            if loc.count() == 0:
                raise BrowserError("That item isn't on the page any more - let me look again.")
            try:
                loc.scroll_into_view_if_needed(timeout=4000)
                loc.click(timeout=5000)
            except Exception as e:
                msg = str(e).lower()
                if "intercept" in msg or "not visible" in msg or "timeout" in msg:
                    # something (a pop-up, a sticky bar) is in the way: close it and press the item directly
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(300)
                    if loc.count() == 0:
                        raise BrowserError("That item disappeared - let me look again.")
                    loc.evaluate("el => el.click()")
                else:
                    raise
            self._settle(self._page or page)
            cur = self._page or page
            if self.blocked and (cur.url.startswith("chrome-error://") or cur.url == "about:blank"):
                try:                     # the click led to a blocked page: return to where we were
                    cur.go_back(wait_until="domcontentloaded", timeout=8000)
                    self._settle(cur)
                except Exception:
                    pass
            snap = self._snapshot()
            if self.blocked:
                snap["blocked"] = list(self.blocked)
            return snap
        return self.call(job)

    def type(self, eid: int, text: str, submit: bool = False) -> dict:
        def job():
            page = self._ensure()
            loc = page.locator(f'[data-nova-id="{int(eid)}"]').first
            if loc.count() == 0:
                raise BrowserError("That box isn't on the page any more - let me look again.")
            # Re-check at the last moment: never type into a password/card field.
            secret = loc.evaluate("""el => { const t = (el.getAttribute('type')||'').toLowerCase();
                const ac = (el.getAttribute('autocomplete')||'').toLowerCase();
                const nm = ((el.name||'') + ' ' + (el.id||'')).toLowerCase();
                return t === 'password' || /password|cc-|one-time-code|csc|cvc/.test(ac) ||
                       /passw|cvv|cvc|card.?num|cardnumber|ssn|pin\\b/.test(nm); }""")
            if secret:
                raise BrowserError("That's a password or payment box. I never type into those - please do it yourself.")
            loc.scroll_into_view_if_needed(timeout=4000)
            try:
                loc.fill(text, timeout=5000)
            except Exception:
                loc.click(timeout=4000)
                page.keyboard.type(text, delay=15)
            if submit:
                page.keyboard.press("Enter")
                self._settle(page)
            else:
                page.wait_for_timeout(400)
            return self._snapshot()
        return self.call(job)

    def select(self, eid: int, option: str) -> dict:
        """Choose an option in a dropdown, matched by its text."""
        def job():
            page = self._ensure()
            loc = page.locator(f'[data-nova-id="{int(eid)}"]').first
            if loc.count() == 0:
                raise BrowserError("That dropdown isn't on the page any more - let me look again.")
            options = loc.evaluate("el => [...el.options].map(o => o.text.trim())")
            best = best_text(option, options)
            if best is None:
                raise BrowserError(f"That dropdown has no option like '{option}'. Options: " + ", ".join(options[:12]))
            loc.select_option(label=best, timeout=5000)
            self._settle(page)
            return self._snapshot()
        return self.call(job)

    def sign_in(self, url: str):
        """Open a plain Chrome window on Nova's browser profile so you can sign in.

        Google and some other sites refuse sign-in in a browser that's being controlled by a program (which Nova's
        browser is, while Nova uses it). This window is ordinary Chrome with nothing attached, so sign-in works -
        and because it uses the same profile, Nova's browser is signed in afterwards too."""
        import subprocess
        from .proc import clean_launch
        why = navigation_problem(url, self.blocked_domains())
        if why:
            raise BrowserError(f"I won't open that page: {why}.")
        exe = browser_exe(self.channel or "chrome")
        if not exe:
            raise BrowserError("I couldn't find Chrome or Edge on this PC.")
        self.close()                                # Nova's controlled window lets go of the profile
        os.makedirs(self.profile_dir, exist_ok=True)
        with clean_launch():
            self._signin = subprocess.Popen([exe, f"--user-data-dir={self.profile_dir}", "--no-first-run",
                                             "--no-default-browser-check", "--new-window", url], close_fds=True)
        return self._signin

    def signing_in(self) -> bool:
        return self._signin is not None and self._signin.poll() is None

    def press(self, key: str) -> dict:
        def job():
            page = self._ensure()
            page.keyboard.press(key)
            self._settle(page)
            return self._snapshot()
        return self.call(job)

    def scroll(self, direction: str) -> dict:
        def job():
            page = self._ensure()
            js = {"down": "window.scrollBy(0, innerHeight * 0.85)", "up": "window.scrollBy(0, -innerHeight * 0.85)",
                  "top": "window.scrollTo(0, 0)", "bottom": "window.scrollTo(0, document.documentElement.scrollHeight)"}
            page.evaluate(js[direction])
            page.wait_for_timeout(500)
            return self._snapshot()
        return self.call(job)

    def back(self) -> dict:
        def job():
            page = self._ensure()
            page.go_back(wait_until="domcontentloaded", timeout=15000)
            self._settle(page)
            return self._snapshot()
        return self.call(job)

    def read(self) -> dict:
        return self.call(self._snapshot)

    def close(self):
        if self._thread and self._thread.is_alive():
            try:
                self.call(self._reset, timeout=10)
            except BrowserError:
                pass


def browser_exe(channel: str = "chrome") -> str | None:
    """Chrome (or Edge) on this PC."""
    import sys
    if sys.platform != "win32":
        return None
    pf, pf86, local = (os.environ.get("ProgramFiles", r"C:\Program Files"),
                       os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("LOCALAPPDATA", ""))
    chrome = [os.path.join(b, "Google", "Chrome", "Application", "chrome.exe") for b in (pf, pf86, local) if b]
    edge = [os.path.join(b, "Microsoft", "Edge", "Application", "msedge.exe") for b in (pf86, pf) if b]
    for p in (edge + chrome) if channel == "msedge" else (chrome + edge):
        if os.path.isfile(p):
            return p
    return None


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (s or "").lower())).strip()


def best_text(want: str, options: list[str]) -> str | None:
    """The option that best matches what was asked for ("2nd grade" -> "Grade 2" works via word overlap)."""
    import difflib
    w = _norm(want)
    if not w:
        return None
    scored = []
    for o in options:
        n = _norm(o)
        if not n:
            continue
        if n == w:
            return o
        ws, ns = set(w.split()), set(n.split())
        overlap = len(ws & ns) / max(1, len(ws))
        contains = 0.85 if (w in n or n in w) else 0
        scored.append((max(overlap * 0.9, contains, difflib.SequenceMatcher(None, w, n).ratio()), o))
    scored.sort(reverse=True)
    return scored[0][1] if scored and scored[0][0] >= 0.6 else None


def rank_items(items: list[dict], text: str) -> list[dict]:
    """Page items whose label (or link address) matches the words, best first."""
    import difflib
    w = _norm(text)
    out = []
    for it in items:
        lab = _norm(it.get("label", ""))
        if not lab and not it.get("href"):
            continue
        ws, ls = set(w.split()), set(lab.split())
        score = len(ws & ls) / max(1, len(ws))
        if w and w in lab:
            score = max(score, 0.9 - 0.3 * max(0, len(lab) - len(w)) / max(len(lab), 1))
        if lab == w:
            score = 1.0
        score = max(score, difflib.SequenceMatcher(None, w, lab).ratio() * 0.9)
        if it.get("href") and w.replace(" ", "") in it["href"].lower():
            score = max(score, 0.7)
        if score >= 0.55:
            out.append((score + (0.02 if it.get("inView") else 0) + (0.03 if it.get("inDialog") else 0), it))
    out.sort(key=lambda x: -x[0])
    return [it for _, it in out]


def describe(snap: dict, limit_text: int = 1500, only_view: bool = False) -> str:
    """Turn a page snapshot into compact text for the AI (and you)."""
    lines = [f"PAGE: {snap.get('title', '')}", f"URL: {snap.get('url', '')}"]
    if snap.get("blocked"):
        lines.append("BLOCKED FOR SAFETY: " + "; ".join(snap["blocked"][-3:]))
    if snap.get("consent"):
        lines.append(f"(I declined a cookie pop-up: clicked '{snap['consent']}'.)")
    if snap.get("dialog"):
        lines.append("A POP-UP IS OPEN - its items are listed first. Deal with it (or press escape) before the rest.")
    pos = snap.get("scrollY", 0)
    more = snap.get("height", 0) > pos + snap.get("vh", 0) + 50
    lines.append("Things on the page (use the number to click or type):")
    for it in snap.get("items", []):
        if only_view and not it.get("inView"):
            continue
        kind = ("password box - never type here" if it.get("secret") else
                "search box" if it.get("editable") and it.get("search") else
                "text box" if it.get("editable") else
                "link" if it.get("tag") == "a" or it.get("role") == "link" else
                it.get("role") or it.get("type") or it.get("tag"))
        extra = " [checked]" if it.get("checked") else ""
        if it.get("tag") == "select":
            kind = "dropdown"
            extra += f" = '{it.get('value', '')}'" + (f" (options: {', '.join(it.get('options', [])[:8])})"
                                                    if it.get("options") else "")
        elif it.get("value"):
            extra += f" = '{it['value']}'"
        if it.get("section"):
            extra += f"  · in {it['section']}"
        where = "" if it.get("inView") else " (scroll to see)"
        lines.append(f"  [{it['id']}] {kind}: {it.get('label') or '(no label)'}{extra}{where}")
    text = (snap.get("text") or "").strip()
    if text:
        lines.append("PAGE TEXT (start):\n" + text[:limit_text])
    if more:
        lines.append("(More below - scroll down to see it.)")
    return "\n".join(lines)

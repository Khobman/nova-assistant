"""Turns what you say/type into a structured Intent - instantly, without the AI.

Handles everyday commands directly (open, search, play, music controls,
settings pages, files) and is forgiving about wording and speech-to-text
slips. Anything it isn't sure about goes to the AI brain (if set up), which
uses the same tools and the same safety checks.
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field

from .understand import best, norm, voice_fix

MAX_INPUT = 500

LEAD_FILLER = re.compile(
    r"^(?:(?:hey|hi|ok|okay|yo|so|um|uh|alright|and)\s+)*(?:nova[,!.]*\s+)?"
    r"(?:(?:can|could|would|will) you(?: please)?|please|i want(?: you)? to|i wanna|i'd like(?: you)? to|"
    r"i need(?: you)? to|let's|lets|go ahead and|just|quickly|now)\s+")
TAIL_FILLER = re.compile(r"(?:\s+(?:please|for me|now|right now|thanks|thank you|real quick|quickly|asap))+$")


@dataclass
class Intent:
    kind: str                      # see _parse for the list
    target: str = ""               # name / search text
    account: str | None = None     # account key from config, if mentioned
    extra: dict = field(default_factory=dict)
    source: str = "text"           # text | voice | button - affects how confirmations work


def _clean(text: str) -> str:
    t = voice_fix(text.strip().lower())
    t = re.sub(r"[“”\"]", "", t)
    t = re.sub(r"[?!.,;:]+$", "", t).strip()
    t = re.sub(r",\s*", " ", t)
    t = re.sub(r"^(?:(?:hey|hi|ok|okay|yo)\s+)?nova\b[!.]*\s*", "", t)       # "Nova, open YouTube"
    for _ in range(3):                      # "ok nova can you please ..." -> strip repeatedly
        new = LEAD_FILLER.sub("", t, count=1)
        if new == t:
            break
        t = new
    t = TAIL_FILLER.sub("", t)
    return re.sub(r"\s+", " ", t).strip()


def _find_account(text: str, cfg: dict) -> tuple[str | None, str]:
    """Find 'on my school account' style phrases; return (account_key, text_without_it)."""
    for key, acct in cfg["accounts"].items():
        words = [key] + acct.get("aliases", [])
        for w in words:
            # The account word must be followed by "account"/"profile" or end the sentence,
            # so "on my school account" never matches the alias "my".
            pat = (rf"\s*\b(on|with|using|in|for|from)\s+(my\s+|the\s+)?{re.escape(w)}"
                   rf"(\s+(account|accounts|profile|acc|count|counts|email|google)\b|$)")
            m = re.search(pat, text)
            if m:
                return key, (text[:m.start()] + text[m.end():]).strip()
    # An account we don't know ("on my work account") - pass it on so the
    # safety layer can say clearly that it doesn't exist.
    m = re.search(r"\s+\b(on|with|using)\s+(my\s+|the\s+)?([a-z0-9]+)\s+(account|profile)$", text)
    if m:
        return m.group(3), text[:m.start()].strip()
    return None, text


def _candidates(cfg: dict, catalog=None) -> list[tuple[str, str, list[str]]]:
    out = [(k, "site", [k, *v.get("aliases", [])]) for k, v in cfg["sites"].items()]
    out += [(k, "app", [k, *v.get("aliases", [])]) for k, v in cfg["apps"].items()]
    if catalog is not None:
        out += [(a.name, "start", [a.name]) for a in catalog.apps()]
    return out


def resolve_name(name: str, cfg: dict, catalog=None, account: str | None = None, threshold: float | None = None):
    """Best site/app for a spoken name. Sites win ties if an account was mentioned."""
    name = re.sub(r"^(?:the|my)\s+", "", name.strip())
    name = re.sub(r"\s+(?:app|application|program|website|site|page|tab)$", "", name)
    kw = {"threshold": threshold} if threshold else {}
    m = best(name, _candidates(cfg, catalog), **kw)
    if m and account and m.kind != "site":
        site = best(name, [c for c in _candidates(cfg) if c[1] == "site"], **kw)
        if site and site.score >= m.score - 0.05:
            return site
    return m


def parse(text: str, cfg: dict, source: str = "text", catalog=None) -> Intent:
    intent = _parse(text[:MAX_INPUT] if isinstance(text, str) else "", cfg, catalog)
    intent.source = source
    return intent


MEDIA = [
    (r"(?:pause|resume|unpause)(?: the| my)?(?: music| song| video| spotify| it| playback)?|"
     r"play(?: the| my)? (?:music|song|it|spotify)|play|stop the music", "play_pause"),
    (r"(?:next|skip)(?: the| this)?(?: song| track| one| video)?|skip|play the next(?: song| track)?", "next"),
    (r"(?:previous|last|go back a|play the previous|play the last)(?: song| track| one)?|go back a song", "previous"),
    (r"(?:turn (?:the volume|it|the music|sound) up|volume up|louder|raise the volume|increase the volume|"
     r"turn up the (?:volume|music))(?: a (?:lot|bit|little))?", "volume_up"),
    (r"(?:turn (?:the volume|it|the music|sound) down|volume down|quieter|lower the volume|decrease the volume|"
     r"turn down the (?:volume|music))(?: a (?:lot|bit|little))?", "volume_down"),
    (r"(?:mute|unmute)(?: the)?(?: sound| volume| audio| music| it)?", "mute"),
]


def _parse(text: str, cfg: dict, catalog=None) -> Intent:
    t = _clean(text)
    if not t:
        return Intent("unknown")

    # ---------------------------------------------------------- built-ins
    if t in ("hi", "hello", "hey", "yo", "sup", "nova", "hey nova", "good morning", "good evening"):
        return Intent("chat", "greeting")
    if t in ("help", "what can you do", "commands", "show help", "open help", "help guide",
             "what are your capabilities", "how do i use you", "show me what you can do"):
        return Intent("chat", "help")
    if t in ("new conversation", "start over", "forget that", "reset", "new chat", "clear"):
        return Intent("chat", "reset")
    if re.fullmatch(r"(what('s| is) the |what )?time( is it)?( now)?|tell me the time", t):
        return Intent("chat", "time")
    if re.fullmatch(r"(what('s| is) )?(today'?s |the )?date( today)?|what day is (it|today)", t):
        return Intent("chat", "date")
    if t in ("thanks", "thank you", "thank you nova", "thanks nova", "cool", "nice", "great", "perfect"):
        return Intent("chat", "thanks")

    if re.fullmatch(r"undo( that| it| the last (change|thing))?|put (it|that|them) back", t):
        return Intent("undo")

    # ---------------------------------------------------------- music / volume
    for pat, action in MEDIA:
        if re.fullmatch(pat, t):
            steps = 10 if re.search(r"a lot", t) else 3 if re.search(r"a (bit|little)", t) else 5
            return Intent("media", action, extra={"steps": steps})

    # ---------------------------------------------------------- files
    if re.fullmatch(r"(?:unzip|extract)(?: the| my)?(?: latest| newest| last| most recent)?(?: zip)?(?: file)?"
                    r"(?: (?:that )?i(?: just)? downloaded| from downloads| in downloads)?", t):
        return Intent("extract_latest_zip")
    m = re.fullmatch(r"(?:open|show)(?: me)?(?: my| the)? (downloads|documents|desktop|pictures|music|videos)(?: folder)?", t)
    if m:
        return Intent("open_folder", m.group(1))
    m = re.fullmatch(r"(?:find|where is|where's|locate)(?: the| my)? (.+?)(?: file)?", t)
    if m and len(m.group(1)) <= 80 and not re.search(r"\b(and|then)\b", m.group(1)) and FILE_WORDS.search(t) \
            and not re.search(r"\b(on|in) (amazon|youtube|spotify|google|wikipedia|reddit|ebay)\b", t):
        return Intent("find_files", m.group(1))   # multi-step requests ("find X and move it") go to the AI

    # ---------------------------------------------------------- windows & settings
    m = re.fullmatch(r"(?:switch|go back|change|flip|jump) to (?:the |my )?(.+?)(?: window| app| tab)?", t)
    if m:
        return Intent("switch", m.group(1).strip())
    if re.fullmatch(r"(?:what|which) (?:windows|apps|programs) (?:are|do i have) open|list (?:my )?(?:open )?windows", t):
        return Intent("list_windows")
    m = re.fullmatch(r"(?:open|show|go to|take me to|pull up)?(?: me)?(?: my| the)? ?(.+?) settings", t)
    if m:
        return Intent("settings", m.group(1).strip())

    account, t = _find_account(t, cfg)

    # ---------------------------------------------------------- searching in a specific app / site
    m = (re.fullmatch(r"(?:search|look up|look for|find|search up|play|watch|listen to|show me|pull up|put on)"
                      r"\s+(?:for\s+)?(.+?)\s+(?:on|in|using|at|from)\s+(?:the\s+)?(.+?)", t)
         or None)
    if m:
        from .tools.search import find_service
        svc = find_service(m.group(2))
        if svc:
            return _search_intent(svc.key, m.group(1), account)
    m = re.fullmatch(r"(?:search|look up|check)\s+(?:the\s+)?(.+?)\s+for\s+(.+)", t)
    if m:
        from .tools.search import find_service
        svc = find_service(m.group(1))
        if svc:
            return _search_intent(svc.key, m.group(2), account)
    m = re.fullmatch(r"(youtube|spotify|amazon|wikipedia|reddit|google maps|maps|google images)\s+(?:search\s+)?(?:for\s+)?(.+)", t)
    if m:
        from .tools.search import find_service
        return _search_intent(find_service(m.group(1)).key, m.group(2), account)
    m = re.fullmatch(r"show me (?:some )?(?:pictures|photos|images) of (.+)", t)
    if m:
        return Intent("search_in", m.group(1), account, {"service": "google images"})
    m = re.fullmatch(r"(?:directions|how do i get|navigate) to (.+)|where is (.+?) on (?:the )?map", t)
    if m:
        return Intent("search_in", m.group(1) or m.group(2), account, {"service": "google maps"})
    m = re.fullmatch(r"define (.+)|what(?:'s| is| does) the (?:definition|meaning) of (.+)", t)
    if m:
        return Intent("search_in", m.group(1) or m.group(2), account, {"service": "dictionary"})

    # "play X": a game/app if X is one, otherwise music
    m = re.fullmatch(r"(?:play|put on|listen to)\s+(.+)", t)
    if m:
        name = m.group(1)
        hit = resolve_name(name, cfg, catalog, threshold=0.85)
        if hit and hit.kind in ("app", "start") and not hit.ambiguous:
            return Intent("open_app", hit.key)
        music = "spotify" if "spotify" in cfg["apps"] else "youtube"
        return _search_intent(music, name, account)

    # ---------------------------------------------------------- web search
    m = re.fullmatch(r"(?:search|look up|google|search up)\s+(?:for\s+|up\s+)?(.+?)(?:\s+on\s+google)?", t)
    if m and m.group(1) not in cfg["sites"]:
        return Intent("search", m.group(1).strip(), account)

    # ---------------------------------------------------------- opening things
    m = re.fullmatch(r"(?:open|launch|start|run|go to|take me to|pull up|load|bring up|fire up|boot up|show me|"
                     r"get|visit|navigate to|head to)\s+(?:up\s+)?(.+)", t)
    if m:
        name = m.group(1).strip()
        if re.fullmatch(r"([a-z][a-z0-9+.-]*://)?[\w-]+(\.[\w-]+)+(:\d+)?(/\S*)?", name):
            # Keep whatever scheme was typed (http://, ftp://...) so the safety
            # layer can refuse it with a clear reason, instead of quietly upgrading.
            url = name if "://" in name else "https://" + name
            return Intent("open_url", url, account)
        return _open_intent(name, cfg, catalog, account) or \
            Intent("unknown", name, account, {"reason": "not_in_list"})

    # Just a name on its own: "youtube", "spotify please"
    if len(t.split()) <= 4:
        hit = resolve_name(t, cfg, catalog, account, threshold=0.88)
        if hit:
            return _open_intent(t, cfg, catalog, account)

    if QUESTION_RE.match(t):
        return Intent("question", text.strip()[:MAX_INPUT])
    return Intent("unknown", t, account)


def _search_intent(service: str, query: str, account) -> Intent:
    query = re.sub(r"^(?:the|some)\s+", "", query.strip()) if service != "dictionary" else query.strip()
    if service == "youtube":
        return Intent("youtube_search", query, account)
    if service == "google":
        return Intent("search", query, account)
    return Intent("search_in", query, account, {"service": service})


def _open_intent(name: str, cfg: dict, catalog, account) -> Intent | None:
    hit = resolve_name(name, cfg, catalog, account)
    if not hit:
        return None
    if hit.ambiguous:
        return Intent("open_app", name, account)          # the tool will ask "which one?"
    if hit.kind == "site":
        return Intent("open_site", hit.key, account)
    return Intent("open_app", hit.key)


FILE_WORDS = re.compile(r"\b(my|zip|pdf|files?|docs?|documents?|essays?|reports?|photos?|pictures?|images?|"
                        r"screenshots?|videos?|songs?|music|downloads?|downloaded|folders?|slides?|spreadsheets?)\b"
                        r"|\.\w{2,4}\b")
QUESTION_RE = re.compile(r"^(find me|find out|what|what's|whats|who|who's|why|how|when|where|which|is|are|was|were|does|do|did|"
                         r"should|explain|define|research|summari[sz]e|tell me about|teach me|compare|can|could)\b")

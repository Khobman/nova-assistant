"""Turns what you say/type into a structured Intent.

This prototype uses simple rules so it works 100% offline and predictably.
Upgrade path: swap `parse()` for a local LLM (e.g. Ollama) that outputs the
same Intent objects - the safety layer and actions don't need to change.
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field

FILLER = r"^(hey |hi |ok |okay )?(nova[, ]+)?(can you |could you |please |would you )*"


@dataclass
class Intent:
    kind: str                      # open_site | open_app | search | youtube_search | open_url | chat | unknown
    target: str = ""               # site/app name or search query
    account: str | None = None     # account key from config, if mentioned
    extra: dict = field(default_factory=dict)
    source: str = "text"           # text | voice | button - affects how confirmations work


def _clean(text: str) -> str:
    t = text.strip().lower()
    t = re.sub(r"[?!.]+$", "", t)
    t = re.sub(FILLER, "", t)
    return t.strip()


def _find_account(text: str, cfg: dict) -> tuple[str | None, str]:
    """Find 'on my school account' style phrases; return (account_key, text_without_it)."""
    for key, acct in cfg["accounts"].items():
        words = [key] + acct.get("aliases", [])
        for w in words:
            # The account word must be followed by "account"/"profile" or end the sentence,
            # so "on my school account" never matches the alias "my".
            pat = rf"\s*\b(on|with|using|in|for)\s+(my\s+|the\s+)?{re.escape(w)}(\s+(account|accounts|profile|acc|count|counts)\b|$)"
            m = re.search(pat, text)
            if m:
                return key, (text[:m.start()] + text[m.end():]).strip()
    # An account we don't know ("on my work account") - pass it on so the
    # safety layer can say clearly that it doesn't exist.
    m = re.search(r"\s+\b(on|with|using)\s+(my\s+|the\s+)?([a-z0-9]+)\s+(account|profile)$", text)
    if m:
        return m.group(3), text[:m.start()].strip()
    return None, text


def _lookup(name: str, table: dict) -> str | None:
    name = name.strip().removeprefix("the ").strip()
    for key, item in table.items():
        if name == key or name in item.get("aliases", []):
            return key
    return None


MAX_INPUT = 500


def parse(text: str, cfg: dict, source: str = "text") -> Intent:
    intent = _parse(text[:MAX_INPUT] if isinstance(text, str) else "", cfg)
    intent.source = source
    return intent


def _parse(text: str, cfg: dict) -> Intent:
    t = _clean(text)
    if not t:
        return Intent("unknown")

    # Small talk / built-ins
    if t in ("hi", "hello", "hey", "yo", "sup"):
        return Intent("chat", "greeting")
    if t in ("help", "what can you do", "commands", "show help", "open help", "help guide", "what are your capabilities"):
        return Intent("chat", "help")
    if t in ("new conversation", "start over", "forget that", "reset", "new chat", "clear"):
        return Intent("chat", "reset")
    if re.fullmatch(r"(what('s| is) the |what )?time( is it)?( now)?", t):
        return Intent("chat", "time")
    if re.fullmatch(r"(what('s| is) )?(today'?s |the )?date( today)?", t):
        return Intent("chat", "date")

    if re.fullmatch(r"undo( that| it| the last (change|thing))?|put (it|that|them) back", t):
        return Intent("undo")
    # Quick file commands (work even without the AI brain)
    if re.fullmatch(r"(?:unzip|extract)(?: the| my)?(?: latest| newest| last| most recent)?(?: zip)?(?: file)?"
                    r"(?: (?:that )?i(?: just)? downloaded| from downloads| in downloads)?", t):
        return Intent("extract_latest_zip")
    m = re.fullmatch(r"(?:open|show)(?: me)?(?: my| the)? (downloads|documents|desktop|pictures|music|videos)(?: folder)?", t)
    if m:
        return Intent("open_folder", m.group(1))
    m = re.fullmatch(r"(?:find|where is|where's|locate)(?: the| my)? (.+?)(?: file)?", t)
    if m and len(m.group(1)) <= 80 and not re.search(r"\b(and|then)\b", m.group(1)) and FILE_WORDS.search(t):
        return Intent("find_files", m.group(1))   # multi-step requests ("find X and move it") go to the AI

    m = re.fullmatch(r"(?:switch|go back|change|flip) to (?:the )?(.+?)(?: window| app)?", t)
    if m:
        return Intent("switch", m.group(1).strip())

    account, t = _find_account(t, cfg)

    # YouTube search: "search lofi on youtube", "play lofi on youtube", "youtube lofi"
    m = re.fullmatch(r"(?:search|look up|find|play|watch)\s+(?:for\s+)?(.+?)\s+on\s+youtube", t) \
        or re.fullmatch(r"youtube\s+(?:search\s+)?(?:for\s+)?(.+)", t)
    if m:
        return Intent("youtube_search", m.group(1).strip(), account)

    # Google search: "search for X", "google X", "look up X", "search X on google"
    # ("find ..." is NOT here - that usually means files, which the AI handles.)
    m = re.fullmatch(r"(?:search|look up|google)\s+(?:for\s+|up\s+)?(.+?)(?:\s+on\s+google)?", t)
    if m and m.group(1) not in cfg["sites"]:
        return Intent("search", m.group(1).strip(), account)

    # Open things: "open X", "launch X", "start X", "go to X"
    m = re.fullmatch(r"(?:open|launch|start|run|go to|take me to|pull up|load)\s+(?:up\s+)?(.+)", t)
    if m:
        name = m.group(1).strip()
        app = _lookup(name, cfg["apps"])
        site = _lookup(name, cfg["sites"])
        # If an account was mentioned, the user means the website.
        if site and (account or not app):
            return Intent("open_site", site, account)
        if app:
            return Intent("open_app", app)
        if re.fullmatch(r"([a-z][a-z0-9+.-]*://)?[\w-]+(\.[\w-]+)+(:\d+)?(/\S*)?", name):
            # Keep whatever scheme was typed (http://, ftp://...) so the safety
            # layer can refuse it with a clear reason, instead of quietly upgrading.
            url = name if "://" in name else "https://" + name
            return Intent("open_url", url, account)
        return Intent("unknown", name, account, {"reason": "not_in_list"})

    if QUESTION_RE.match(t):
        return Intent("question", text.strip()[:MAX_INPUT])
    return Intent("unknown", t, account)


FILE_WORDS = re.compile(r"\b(my|zip|pdf|files?|docs?|documents?|essays?|reports?|photos?|pictures?|images?|"
                        r"screenshots?|videos?|songs?|music|downloads?|downloaded|folders?|slides?|spreadsheets?)\b"
                        r"|\.\w{2,4}\b")
QUESTION_RE = re.compile(r"^(find me|find out|what|what's|whats|who|who's|why|how|when|where|which|is|are|was|were|does|do|did|"
                         r"should|explain|define|research|summari[sz]e|tell me about|teach me|compare)\b")

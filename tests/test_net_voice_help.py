"""Safe web fetching, voice logic and Help guide metadata."""
import socket

import pytest

from nova.security.net import FetchError, SafeFetcher, host_resolves_publicly, html_to_text
from nova.tools import CATEGORY_ORDER, default_toolbox
from nova.security import policy
from nova.security.policy import Tier
from nova.voice import is_stop, speakable, split_wake
from nova.voice.handsfree import HandsFree


# ================================================================ web fetch
def resolver_for(ip):
    return lambda host, port, proto=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]


@pytest.mark.parametrize("ip,public", [("93.184.216.34", True), ("127.0.0.1", False), ("192.168.1.1", False),
                                       ("10.0.0.5", False), ("169.254.169.254", False), ("0.0.0.0", False)])
def test_dns_rebinding_protection(ip, public):
    assert host_resolves_publicly("example.com", resolver_for(ip)) is public


class Resp:
    def __init__(self, status=200, headers=None, chunks=(b"<html><title>T</title><body>Hi</body></html>",)):
        self.status_code, self.headers, self._chunks, self.encoding = status, headers or {"content-type": "text/html"}, chunks, "utf-8"

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def iter_bytes(self):
        yield from self._chunks


class Client:
    def __init__(self, responses):
        self.responses, self.urls = list(responses), []

    def stream(self, method, url, params=None):
        self.urls.append(url)
        return self.responses.pop(0)


def fetcher(responses, ip="93.184.216.34"):
    c = Client(responses)
    return SafeFetcher([], client=c, resolver=resolver_for(ip)), c


def test_fetch_reads_page():
    f, _ = fetcher([Resp()])
    p = f.page("https://example.com")
    assert p.title == "T" and "Hi" in p.text


def test_fetch_rechecks_every_redirect():
    f, c = fetcher([Resp(302, {"location": "http://evil.com/"})])
    with pytest.raises(FetchError) as e:
        f.page("https://example.com")
    assert "https" in str(e.value)
    f, c = fetcher([Resp(302, {"location": "https://evil.com/setup.exe"})])
    with pytest.raises(FetchError):
        f.page("https://example.com")


def test_fetch_refuses_private_hosts():
    f, _ = fetcher([Resp()], ip="192.168.0.1")
    with pytest.raises(FetchError) as e:
        f.page("https://router.example.com")
    assert "private" in str(e.value)


def test_fetch_refuses_files():
    f, _ = fetcher([Resp(headers={"content-type": "application/octet-stream"})])
    with pytest.raises(FetchError):
        f.page("https://example.com/thing")


def test_fetch_size_cap():
    f, _ = fetcher([Resp(chunks=[b"a" * 1_000_000] * 5)])
    assert len(f.get("https://example.com")[2]) <= 1_500_000


def test_html_to_text_drops_scripts():
    title, text = html_to_text("<title>X</title><script>steal()</script><nav>menu</nav><p>Real content here</p>")
    assert title == "X" and "steal" not in text and "menu" not in text and "Real content" in text


# ================================================================ voice
@pytest.mark.parametrize("text,found,cmd", [
    ("hey nova open spotify", True, "open spotify"),
    ("Nova, what time is it?", True, "what time is it"),
    ("okay nova", True, ""),
    ("open spotify", False, ""),
    ("supernova is a star", False, ""),
])
def test_split_wake(text, found, cmd):
    assert split_wake(text) == (found, cmd)


def test_stop_words():
    assert is_stop("Stop!") and is_stop("nova stop") and not is_stop("stop the music on spotify")


def test_handsfree_flow():
    events = []
    busy = {"v": False}
    hf = HandsFree("model", on_command=None, on_wake=lambda: events.append("wake"),
                   on_stop=lambda: events.append("stop"), is_busy=lambda: busy["v"])
    assert hf.handle_utterance("hey nova open youtube", now=0) == "open youtube"
    assert hf.handle_utterance("open youtube", now=1) is None                  # no wake word: ignored
    assert hf.handle_utterance("hey nova", now=2) is None and events == ["wake"]
    assert hf.handle_utterance("open spotify", now=4) == "open spotify"         # command after the chime
    assert hf.handle_utterance("open spotify", now=20) is None                  # window closed
    hf.expect_followup(8)
    import time
    assert hf.handle_utterance("documents", now=time.monotonic()) == "documents"   # answer to a question
    busy["v"] = True
    assert hf.handle_utterance("stop", now=30) is None and events[-1] == "stop"
    assert hf.handle_utterance("nova stop", now=31) is None and events[-1] == "stop"


def test_speakable_trims():
    t = speakable("Auroras glow [1]. See https://x.com for more.\n\nSecond paragraph.")
    assert "[1]" not in t and "http" not in t and "Second" not in t


# ================================================================ tools / help guide
def test_every_tool_is_documented_and_registered():
    box = default_toolbox()
    for t in box.tools.values():
        assert t.name and t.title and t.description, t.name
        assert t.category in CATEGORY_ORDER, t.name
        cap = policy.get(t.name)
        assert cap and cap.tier == t.tier and cap.tier != Tier.FORBIDDEN
        if t.in_help and t.tier != Tier.SAFE:
            assert t.examples, f"{t.name} needs examples for the Help guide"


def test_agent_schemas_exclude_user_only_tools():
    names = {s["name"] for s in default_toolbox().schemas()}
    assert "open_source_link" not in names and "delete_files" in names


def test_risky_tools_have_correct_tiers():
    box = default_toolbox()
    assert box.get("delete_files").tier == Tier.HIGH
    assert box.get("open_url").tier == Tier.MEDIUM
    assert box.get("undo_last_change").tier == Tier.MEDIUM
    assert all(policy.get(n).tier == Tier.FORBIDDEN for n, _ in policy.FORBIDDEN)


# ================================================================ voice model download
def test_voice_model_link_passes_its_own_check():
    from nova.voice import models
    assert models.check_source(models.MODEL_URL)


@pytest.mark.parametrize("url", [
    "http://alphacephei.com/vosk/models/x.zip",                 # not https
    "https://alphacephei.com.evil.ru/vosk/models/x.zip",       # lookalike host
    "https://evil.com/vosk/models/x.zip",
    "https://alphacephei.com@evil.com/vosk/models/x.zip",      # @ trick
    "https://alphacephei.com:8443/vosk/models/x.zip",
    "https://alphacephei.com/other/x.zip",
    "https://alphacephei.com/vosk/models/x.exe",
])
def test_voice_model_source_is_pinned(url):
    from nova.voice import models
    assert not models.check_source(url)


def test_voice_model_download_end_to_end(tmp_path, monkeypatch):
    """Fake the network; check the real install path (inspect, extract, move into place)."""
    import io
    import zipfile
    import httpx
    from nova.voice import models
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{models.MODEL_NAME}/am/final.mdl", "m")
        z.writestr(f"{models.MODEL_NAME}/conf/model.conf", "c")
    data = buf.getvalue()

    class Resp:
        status_code, url, headers = 200, models.MODEL_URL, {"content-length": str(len(data))}
        def iter_bytes(self):
            yield data
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
    monkeypatch.setattr(httpx, "stream", lambda *a, **k: Resp())
    seen = []
    assert models.download(str(tmp_path), progress=seen.append) == models.model_dir(str(tmp_path))
    assert models.is_installed(str(tmp_path)) and seen[-1] == 1.0

    Resp.url = "https://evil.com/vosk/models/x.zip"                 # redirected elsewhere -> refused
    other = tmp_path / "other"
    with pytest.raises(RuntimeError, match="redirected"):
        models.download(str(other))
    assert not models.is_installed(str(other))

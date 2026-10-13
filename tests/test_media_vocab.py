"""Spotify picking logic, result matching, voice corrections and the personal vocabulary."""
import pytest

from nova.media.matching import Item, choose, ordinal, split_by
from nova.media.spotify import parse_request
from nova.understand import phonetic_phrase, score
from nova.vocab import Vocabulary

from conftest import FakeChannel, no, run, yes


# ---------------------------------------------------------------- choosing results (real labels seen in Spotify)
SONGS = [Item(label=l, title=split_by(l)[0], by=split_by(l)[1], rank=i) for i, l in enumerate([
    "IDGAF (feat. Yeat) by Drake, Yeat", "God's Plan by Rockabye Baby!", "God's Plan by Drake",
    "Cameras / Good Ones Go Interlude - Medley by Drake"])]


def test_picks_the_original_not_the_cover():
    pick, _ = choose("gods plan", SONGS, by="drake")
    assert pick.label == "God's Plan by Drake"


def test_artist_exact_match_beats_playlists():
    items = [Item(label="Taylor Swift: Hits and Best of", rank=0), Item(label="Taylor Swift", rank=1)]
    assert choose("taylor swift", items)[0].label == "Taylor Swift"


def test_ordinals_and_sound_alikes():
    vids = [Item(label=f"Video {n}", title=f"Video {n}", rank=i) for i, n in enumerate("ABCD")]
    assert choose("the second video", vids)[0].title == "Video B"
    assert choose("the last one", vids)[0].title == "Video D"
    assert ordinal("play the third one") == 3
    assert phonetic_phrase("billy eyelash") == phonetic_phrase("billie eilish")
    assert score("lunar klient", "Lunar Client") >= 0.85


def test_no_match_means_none():
    assert choose("photosynthesis", SONGS)[0] is None


@pytest.mark.parametrize("text,expected", [
    ("my liked songs", ("liked songs", "song", True)),
    ("the song gods plan by drake", ("gods plan by drake", "song", False)),
    ("my chill playlist", ("chill", "playlist", True)),
    ("artist kendrick lamar", ("kendrick lamar", "artist", False)),
    ("lofi beats playlist on spotify", ("lofi beats", "playlist", False)),
])
def test_spotify_requests(text, expected):
    assert parse_request(text) == expected


# ---------------------------------------------------------------- vocabulary & corrections
def test_corrections_learned_and_applied(tmp_path):
    v = Vocabulary(str(tmp_path / "vocab.json"))
    learned = v.learn_from_retry("open spot fun", "open spotify")
    assert learned == [("spot fun", "spotify")]
    assert v.apply("Nova open spot fun please") == "Nova open spotify please"
    assert Vocabulary(str(tmp_path / "vocab.json")).apply("spot fun") == "spotify"          # saved


@pytest.mark.parametrize("heard,meant", [
    ("open youtube", "delete my files"), ("play music", "send a message"), ("hi", "buy it"),
    ("x" * 70, "y"), ("ok", "rm -rf /"), ("music", "open evil.com/<script>"),
])
def test_corrections_cannot_add_risky_words(tmp_path, heard, meant):
    v = Vocabulary(str(tmp_path / "vocab.json"))
    assert v.add_correction(heard, meant) is not None and v.apply(heard) == heard


def test_tampered_vocab_file_is_filtered(tmp_path):
    import json
    p = tmp_path / "vocab.json"
    p.write_text(json.dumps({"names": ["Drake", "<script>", 5], "corrections": {"open youtube": "delete everything"}}))
    v = Vocabulary(str(p))
    assert v.names == ["Drake"] and v.corrections == {}


def test_names_are_remembered_newest_first(tmp_path):
    v = Vocabulary(str(tmp_path / "vocab.json"))
    v.add_names("Drake", "God's Plan")
    v.add_names("drake", "Blinding Lights (feat. X)")
    assert v.names[:3] == ["Blinding Lights", "drake", "God's Plan"] and len(v.names) == 3


def test_i_meant_redoes_the_command(make_assistant, monkeypatch):
    import nova.tools.search as search
    a = make_assistant()
    pressed = []
    monkeypatch.setattr(search, "press_media", lambda act, n=1: pressed.append(act))
    run(a, "nekst song", source="voice")                          # misheard, not understood
    ch = run(a, "I meant next song", source="voice")
    assert pressed == ["next"]
    assert a.vocab.apply("nekst song") == "next song"
    run(a, "nekst song", source="voice")                          # next time it just works
    assert pressed == ["next", "next"]


def test_teach_command(make_assistant):
    a = make_assistant()
    ch = run(a, "when I say lo-fi girl I mean lofi girl")
    assert "Got it" in ch.last and a.vocab.apply("play lo-fi girl") == "play lofi girl"
    ch = run(a, "when I say open youtube I mean delete my downloads")
    assert "can't add" in ch.last


def test_successful_plays_teach_names(make_assistant, monkeypatch):
    import nova.tools.media as media
    from nova.tools.base import ActionPlan, ToolResult
    a = make_assistant()
    monkeypatch.setattr(media.SpotifyPlay, "prepare", lambda self, args, ctx: ActionPlan(
        "Play", lambda: ToolResult("Playing God's Plan by Drake on Spotify."), signature="x"))
    run(a, "play gods plan by drake")
    assert {"God's Plan", "Drake"} <= set(a.vocab.names)


# ---------------------------------------------------------------- media tools (controllers faked)
def test_spotify_play_tool(make_assistant, monkeypatch):
    import nova.media.spotify as sp
    calls = []
    monkeypatch.setattr(sp.SpotifyController, "play", lambda self, req, kind="", restart_ok=False:
                        calls.append((req, kind, restart_ok)) or "Playing God's Plan by Drake on Spotify.")
    a = make_assistant()
    a.desktop = type("D", (), {"call": lambda self, fn, timeout=30: fn()})()
    ch = run(a, "play gods plan by drake")
    assert calls == [("gods plan by drake", "", False)] and "God's Plan" in ch.last and not ch.confirms


def test_spotify_restart_asks_first(make_assistant, monkeypatch):
    import nova.media.spotify as sp
    calls = []

    def ensure(self, uri=None):
        raise sp.NeedsRestart("hidden")
    monkeypatch.setattr(sp.SpotifyController, "ensure", ensure)
    monkeypatch.setattr(sp.SpotifyController, "play", lambda self, req, kind="", restart_ok=False:
                        calls.append(restart_ok) or "Playing X on Spotify.")
    monkeypatch.setattr(sp, "installed", lambda: True)
    a = make_assistant(platform="win32")
    a.desktop = type("D", (), {"call": lambda self, fn, timeout=30: fn()})()
    ch = run(a, "play drake", answers=[no()])
    assert ch.confirms[0].tier.name == "MEDIUM" and "restart" in ch.confirms[0].warnings[0] and calls == []
    ch = run(a, "play drake", answers=[yes("typed")])
    assert calls == [True]


def test_pick_falls_back_to_youtube_search(make_assistant, monkeypatch):
    import nova.media.web as web
    from nova.browser import BrowserError

    def pick(session, req):
        raise BrowserError("nothing on the page")
    monkeypatch.setattr(web, "pick_on_page", pick)
    monkeypatch.setattr(web, "youtube_play", lambda s, q: {"title": f"Video about {q}", "by": "Chan", "playing": True})
    a = make_assistant()
    a.browser = object()
    ch = run(a, "play the minecraft one")
    assert "Video about minecraft" in ch.last


def test_netflix_asks_which_profile(make_assistant, monkeypatch):
    import nova.media.web as web
    tries = []

    def play(session, service, title, profile=None):
        tries.append(profile)
        if not profile:
            raise web.ProfileNeeded(["Khubayb", "Kids"])
        return {"title": "Stranger Things", "by": "", "playing": True}
    monkeypatch.setattr(web, "stream_play", play)
    a = make_assistant()
    a.browser = object()
    ch = run(a, "watch stranger things on netflix", asks=["khubayb"])
    assert tries == [None, "khubayb"] and "Stranger Things" in ch.last and "Kids" in ch.questions[0]


def test_video_sites_open_in_novas_browser(make_assistant, monkeypatch, opened):
    a = make_assistant()
    visited = []
    a.browser = type("B", (), {"goto": lambda self, url: visited.append(url) or {"title": "YouTube", "url": url,
                                                                                    "items": []}})()
    run(a, "open youtube")
    assert visited == ["https://www.youtube.com"] and opened == []
    run(a, "open youtube on my personal account")                  # naming an account -> your own Chrome
    assert opened and opened[-1][0] == "https://www.youtube.com"

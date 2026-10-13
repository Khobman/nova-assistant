from nova.parser import parse


def p(text, cfg):
    i = parse(text, cfg)
    return i.kind, i.target, i.account


def test_open_site_with_account(cfg):
    assert p("open youtube on my personal account", cfg) == ("open_site", "youtube", "personal")
    assert p("Open Google Classroom on my school account.", cfg) == ("open_site", "google classroom", "school")
    assert p("hey nova can you open classroom with my school profile", cfg) == ("open_site", "google classroom", "school")


def test_open_app(cfg):
    assert p("open spotify", cfg) == ("open_app", "spotify", None)
    assert p("launch the calculator", cfg) == ("open_app", "calculator", None)


def test_searches(cfg):
    assert p("search for best pizza near me", cfg) == ("search", "best pizza near me", None)
    assert p("google how tall is mount everest", cfg) == ("search", "how tall is mount everest", None)
    assert p("play lofi beats on youtube", cfg) == ("youtube_play", "lofi beats", None)
    assert p("search lofi beats on youtube", cfg) == ("youtube_search", "lofi beats", None)
    assert p("search minecraft tutorials on youtube on my personal account", cfg) == \
        ("youtube_search", "minecraft tutorials", "personal")


def test_unknown_and_urls(cfg):
    assert p("open photoshop", cfg)[0] == "unknown"
    assert p("go to wikipedia.org", cfg) == ("open_url", "https://wikipedia.org", None)
    assert p("blah blah", cfg)[0] == "unknown"


def test_chat(cfg):
    assert p("help", cfg)[0] == "chat"
    assert p("what time is it", cfg) == ("chat", "time", None)


def test_source_is_recorded(cfg):
    assert parse("open spotify", cfg, "voice").source == "voice"


def test_http_url_is_not_silently_upgraded(cfg):
    # "go to http://x.com" must not become https://http://... or slip through
    assert p("go to http://example.com", cfg) == ("open_url", "http://example.com", None)


def test_unknown_account_is_passed_through(cfg):
    assert p("open youtube on my work account", cfg) == ("open_site", "youtube", "work")

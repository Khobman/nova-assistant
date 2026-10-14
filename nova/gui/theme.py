"""Nova's look: a night sky, and one star that flares when it hears you.

Colours are deliberately few. Gold means "Nova is acting", cyan means
"Nova is listening"; coral and mint are only for danger and success.
"""
import tkinter.font as tkfont

NIGHT = "#0E1A2B"          # window background (deep sky)
PANEL = "#132238"          # top bar, input dock
CARD = "#1A2C46"           # raised surfaces
CARD_HOVER = "#223857"
LINE = "#28405F"           # hairlines and outlines
TEXT = "#E9EFF7"           # starlight
MUTED = "#8A9BB3"
FAINT = "#5D708C"

GOLD = "#FFC24B"           # the nova - action, the primary button
GOLD_HOVER = "#F2B232"
GOLD_INK = "#1D1606"       # text on gold
CYAN = "#7FD8EA"           # listening
DANGER = "#FF6B6B"
DANGER_HOVER = "#E85A5A"
DANGER_BG = "#3A1C27"
OK = "#5DD39E"
OK_HOVER = "#48BF89"
WARN = "#FFB547"
WARN_BG = "#33291A"
LINK = "#9CC9FF"

# Older names kept so every window shares one palette.
BG = NIGHT
ACCENT = GOLD
ACCENT_HOVER = GOLD_HOVER
USER_BUBBLE = CARD

TIER_STYLE = {          # tier name -> (label, colour)
    "SAFE": ("Safe", "#3A4E6B"),
    "LOW": ("Just does it", OK),
    "MEDIUM": ("Asks first", WARN),
    "HIGH": ("Needs your click", DANGER),
    "FORBIDDEN": ("Never", "#7A2E3A"),
}

FONT = "Segoe UI"
DISPLAY = "Segoe UI"
MONO = "Consolas"
NUM = "Segoe UI"            # clock and countdowns: Bahnschrift (ships with Windows 10/11) when present
GOLD_SOFT = "#3A3220"       # gold-tinted surface (timer pills, the selected voice)
CYAN_SOFT = "#173847"       # cyan-tinted surface (now playing, listening)


def init_fonts() -> None:
    """Use Windows 11's Segoe UI Variable when it's installed (falls back to Segoe UI)."""
    global FONT, DISPLAY, NUM
    try:
        fams = set(tkfont.families())
    except Exception:
        return
    if "Segoe UI Variable Text" in fams:
        FONT = "Segoe UI Variable Text"
    if "Segoe UI Variable Display" in fams:
        DISPLAY = "Segoe UI Variable Display"
    elif "Segoe UI Semibold" in fams:
        DISPLAY = "Segoe UI Semibold"
    if "Bahnschrift" in fams:
        NUM = "Bahnschrift"
    elif "Bahnschrift Light" in fams:
        NUM = "Bahnschrift Light"

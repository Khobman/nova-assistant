"""Colours and fonts shared by every window."""
BG = "#0E1117"
PANEL = "#151A23"
CARD = "#1C2330"
CARD_HOVER = "#252D3D"
ACCENT = "#7C5CFF"
ACCENT_HOVER = "#6A4BF0"
TEXT = "#E8EAF0"
MUTED = "#8A93A6"
USER_BUBBLE = "#2B2F6B"
DANGER = "#E5484D"
DANGER_HOVER = "#C93C41"
DANGER_BG = "#4A1518"
OK = "#30A46C"
OK_HOVER = "#268A5B"
WARN = "#F5A623"
WARN_BG = "#3A2A10"
LINK = "#8AB4FF"

FONT = "Segoe UI"
MONO = "Consolas"

TIER_STYLE = {          # tier name -> (label, colour)
    "SAFE": ("Safe", "#3B4558"),
    "LOW": ("Just does it", OK),
    "MEDIUM": ("Asks first", WARN),
    "HIGH": ("Needs your click", DANGER),
    "FORBIDDEN": ("Never", "#6B1F22"),
}

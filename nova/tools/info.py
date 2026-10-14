"""Looking at your screen, the weather, and what's playing."""
from __future__ import annotations
import datetime as dt
import re

from ..security.policy import Tier
from .base import ActionPlan, Tool, ToolError, ToolResult


# ------------------------------------------------------------------ screen
class LookAtScreen(Tool):
    name = "look_at_screen"
    quick = True
    tier = Tier.LOW
    observes = True
    category = "Your screen"
    title = "Look at your screen"
    description = ("Take a screenshot of the window the user is working in (target 'window') or the whole screen "
                   "('screen') and answer their question about it with the local vision model: explain an error, "
                   "summarize a page, read text, describe what's there. The screenshot stays on this PC.")
    examples = ["what's on my screen", "what does this error mean", "summarize this page", "explain this question"]
    parameters = {"type": "object", "properties": {
        "question": {"type": "string"}, "target": {"type": "string", "enum": ["window", "screen"]}},
        "required": ["question"]}

    def prepare(self, args, ctx):
        from .. import screen
        from ..agent.llm import LLMError
        from ..agent.vision import OllamaVision
        question = self.arg_str(args, "question", max_len=300)
        target = "screen" if args.get("target") == "screen" else "window"
        ai = ctx.cfg.get("ai", {})
        if not ai.get("enabled", True):
            raise ToolError("The AI is turned off in settings, so I can't look at the screen.")
        model = ai.get("vision_model") or "qwen3-vl:4b-instruct"
        try:
            eyes = OllamaVision(ai.get("ollama_url", "http://127.0.0.1:11434"), model)
        except LLMError as e:
            raise ToolError(str(e))
        have = eyes.installed()
        if have is None:
            from ..agent.llm import start_ollama
            start_ollama()
            raise ToolError("Ollama isn't running yet - I just started it. Ask me again in a few seconds.")
        if not have:
            raise ToolError(f"To see your screen I need the free screen model ({model}, about 3 GB). Open "
                            "Settings → Screen and click Install - it's a one-time download.")

        def run():
            try:
                shot = screen.capture(target)
            except screen.ScreenError as e:
                return ToolResult(str(e), ok=False)
            if ctx.channel is not None and hasattr(ctx.channel, "picture"):
                ctx.channel.picture(shot.png, f"Looking at {shot.title}")
            elif ctx.channel is not None:
                ctx.channel.progress(f"Looking at {shot.title}…", speak=False)
            try:
                answer = eyes.ask(shot.png, question, shot.title)
            except LLMError as e:
                return ToolResult(str(e), ok=False)
            first = re.split(r"(?<=[.!?])\s+", answer)
            return ToolResult(answer, untrusted=True, speak=" ".join(first[:2]))
        return ActionPlan(f"Look at {'your screen' if target == 'screen' else 'the window you are using'}", run,
                          signature=f"screen|{question[:40]}", read_only=True)


# ------------------------------------------------------------------ weather
WMO = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "foggy", 51: "light drizzle",
       53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle", 61: "light rain",
       63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow",
       75: "heavy snow", 77: "snow grains", 80: "rain showers", 81: "rain showers", 82: "heavy rain showers",
       85: "snow showers", 86: "heavy snow showers", 95: "thunderstorms", 96: "thunderstorms with hail",
       99: "thunderstorms with hail"}
WET = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}
SNOWY = {71, 73, 75, 77, 85, 86}


def _get_json(url: str, params: dict) -> dict:
    import httpx
    from urllib.parse import urlsplit
    if urlsplit(url).hostname not in ("api.open-meteo.com", "geocoding-api.open-meteo.com"):
        raise ToolError("Unexpected weather address.", security=True)
    try:
        r = httpx.get(url, params=params, timeout=8, follow_redirects=False)
        r.raise_for_status()
        return r.json()
    except Exception:
        raise ToolError("I couldn't reach the weather service. Check your internet and try again.")


def geocode(place: str) -> tuple[float, float, str] | None:
    data = _get_json("https://geocoding-api.open-meteo.com/v1/search",
                     {"name": place, "count": 1, "language": "en", "format": "json"})
    res = (data.get("results") or [None])[0]
    if not res:
        return None
    label = ", ".join(x for x in (res.get("name"), res.get("admin1"), res.get("country_code")) if x)
    return float(res["latitude"]), float(res["longitude"]), label


class Weather(Tool):
    name = "weather"
    quick = True
    tier = Tier.SAFE
    category = "Weather & info"
    title = "Weather"
    description = ("Current weather and forecast (today, tomorrow or the week) for the user's city or a place "
                   "they name. Free Open-Meteo data, no account.")
    examples = ["what's the weather", "will it rain tomorrow", "weather in vancouver this week", "do i need a jacket"]
    parameters = {"type": "object", "properties": {
        "place": {"type": "string"}, "day": {"type": "string", "enum": ["today", "tomorrow", "week"]}}}

    def prepare(self, args, ctx):
        place = (self.arg_str(args, "place", required=False, max_len=60) or "").strip()
        day = args.get("day") if args.get("day") in ("today", "tomorrow", "week") else "today"
        wcfg = ctx.cfg.get("weather", {})
        units = wcfg.get("units", "celsius")
        question = (args.get("_question") or "").lower()

        def run():
            nonlocal place
            home = wcfg.get("city", "")
            saving = False
            if not place:
                place = home
            if not place:
                if ctx.channel is None:
                    return ToolResult("Which city should I use for the weather?", ok=False)
                place = (ctx.channel.ask("Which city should I use for the weather? (I'll remember it.)") or "").strip()
                if not place:
                    return ToolResult("Okay, no weather for now.", ok=False)
                saving = True
            if not re.fullmatch(r"[\w .,'-]{2,60}", place):
                return ToolResult("That doesn't look like a place name.", ok=False)
            loc = geocode(place)
            if not loc:
                return ToolResult(f"I couldn't find a place called “{place}”.", ok=False)
            lat, lon, label = loc
            if saving and getattr(ctx, "save_pref", None):
                ctx.save_pref("weather", "city", place)
            temp_unit = "fahrenheit" if units == "fahrenheit" else "celsius"
            data = _get_json("https://api.open-meteo.com/v1/forecast", {
                "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 7,
                "temperature_unit": temp_unit, "wind_speed_unit": "kmh" if temp_unit == "celsius" else "mph",
                "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,precipitation",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
            return ToolResult(describe_weather(data, label, day, question, "°F" if temp_unit == "fahrenheit" else "°C"))
        return ActionPlan("Check the weather", run, read_only=True)


def describe_weather(data: dict, label: str, day: str, question: str = "", unit: str = "°C") -> str:
    cur, daily = data.get("current", {}), data.get("daily", {})
    city = label.split(",")[0]

    def d(i):
        code = (daily.get("weather_code") or [0] * 7)[i]
        hi = round((daily.get("temperature_2m_max") or [0] * 7)[i])
        lo = round((daily.get("temperature_2m_min") or [0] * 7)[i])
        rain = (daily.get("precipitation_probability_max") or [0] * 7)[i] or 0
        return code, hi, lo, rain

    if day == "week":
        names = [dt.date.fromisoformat(x).strftime("%a") for x in (daily.get("time") or [])][:7]
        lines = []
        for i, n in enumerate(names):
            code, hi, lo, rain = d(i)
            lines.append(f"{n}: {WMO.get(code, 'mixed')}, {hi}°/{lo}°" + (f", {rain}% rain" if rain >= 30 else ""))
        return f"This week in {city}:\n" + "\n".join(lines)
    i = 1 if day == "tomorrow" else 0
    code, hi, lo, rain = d(i)
    if day == "tomorrow":
        text = f"Tomorrow in {city}: {WMO.get(code, 'mixed')}, high of {hi}{unit} and low of {lo}{unit}."
    else:
        now = round(cur.get("temperature_2m", hi))
        feels = round(cur.get("apparent_temperature", now))
        text = (f"It's {now}{unit} and {WMO.get(cur.get('weather_code', code), 'mixed')} in {city}"
                + (f", feels like {feels}{unit}" if abs(feels - now) >= 3 else "")
                + f". Today: high {hi}{unit}, low {lo}{unit}.")
    if rain >= 30 or code in WET:
        text += f" {rain}% chance of rain" + (" - bring an umbrella." if rain >= 50 else ".")
    elif code in SNOWY:
        text += " Snow is likely."
    if re.search(r"\b(jacket|coat|cold|warm|wear)\b", question):
        cold = 10 if unit == "°C" else 50
        text += " A jacket's a good idea." if lo < cold or (day == "today" and cur.get("apparent_temperature", 20) < cold) \
            else " You probably don't need a jacket."
    elif re.search(r"\bumbrella\b", question) and rain < 30:
        text += " No umbrella needed."
    return text


# ------------------------------------------------------------------ now playing
def now_playing() -> tuple[str, str] | None:
    """(title, artist) from Spotify's window title, which shows 'Song - Artist' while a song plays."""
    from .. import winctl
    for w in winctl.list_windows():
        if w.process == "spotify.exe" and " - " in w.title and not w.title.lower().startswith("spotify"):
            artist, _, title = w.title.partition(" - ")
            return title.strip(), artist.strip()
    return None


class NowPlaying(Tool):
    name = "now_playing"
    quick = True
    tier = Tier.SAFE
    category = "Music & video"
    title = "What's playing"
    description = "Tell the user which song is playing in Spotify right now."
    examples = ["what song is this", "who sings this", "what's playing"]

    def prepare(self, args, ctx):
        def run():
            got = now_playing()
            if not got:
                return ToolResult("Nothing's playing in Spotify right now.", ok=False)
            title, artist = got
            return ToolResult(f"This is “{title}” by {artist}.", speak=f"This is {title}, by {artist}.")
        return ActionPlan("What's playing", run, read_only=True)

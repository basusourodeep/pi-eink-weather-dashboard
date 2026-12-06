import datetime
import html
import email.utils
import json
import math
import os
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from PIL import Image, ImageDraw, ImageFont

# ---------------- CONFIG ----------------
WIDTH, HEIGHT = 1072, 1448      # match your Kindle screen (Device Info / model)
LAYOUT = "landscape"            # "landscape" (two columns) or "portrait"
ROTATE = 90                     # landscape is drawn 1448x1072 then rotated onto the
                                # portrait screen; use 270 if it comes out upside down
# Location: city-level defaults; your exact place goes in local_config.json (git-ignored,
# see local_config.example.json), which overrides these keys.
LOCATION_SHORT = "New Delhi"    # shown in the landscape header
LOCATION_NAME = "New Delhi"
LAT, LON = 28.61, 77.21
TIMEZONE = "Asia/Kolkata"
CPCB_CITY = "Delhi"             # city name in the CPCB (official AQI) feed
LOCAL_CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "local_config.json")
_LOCAL_KEYS = {"LOCATION_SHORT", "LOCATION_NAME", "LAT", "LON", "TIMEZONE", "CPCB_CITY"}
if os.path.exists(LOCAL_CONFIG):
    try:
        with open(LOCAL_CONFIG, encoding="utf-8") as _fh:
            _local = json.load(_fh)
        if set(_local) - _LOCAL_KEYS:
            print("local_config.json: ignoring unknown keys", sorted(set(_local) - _LOCAL_KEYS))
        globals().update({k: v for k, v in _local.items() if k in _LOCAL_KEYS})
    except (OSError, ValueError) as _exc:  # broken file: keep the city defaults, keep rendering
        print("local_config.json failed, using defaults:", _exc)
FORECAST_HOURS = 6              # coming 4-6 hours strip

# Optional: set to True and add a Google Maps Platform Weather API key
USE_GOOGLE_WEATHER = False
GOOGLE_WEATHER_API_KEY = ""

# News rotates one topic per Kindle refresh (every NEWS_ROTATE_MIN minutes),
# so each topic gets the whole news area.
NEWS_TOPICS = [
    ("CITY", "https://www.thehindu.com/news/cities/Delhi/feeder/default.rss"),
    ("INDIA", "https://www.thehindu.com/news/national/feeder/default.rss"),
    ("BUSINESS", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"),
    ("WORLD", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("TECH", "https://feeds.bbci.co.uk/news/technology/rss.xml"),
]
NEWS_ROTATE_MIN = 10            # match the Kindle's refresh interval (portrait layout)
MAX_NEWS_LANDSCAPE = 4          # headlines shown in the landscape layout
# landscape: a mix on every refresh -> (topic, short code, how many headlines)
NEWS_MIX = [
    ("CITY", "CITY", 2),
    ("INDIA", "IND", 2),
    ("BUSINESS", "BIZ", 1),
    ("WORLD", "WLD", 1),
    ("TECH", "TECH", 1),
]
MAX_HEADLINES = 6

# India: one "hero" index with an intraday chart + a row of smaller quotes
INDIA_HERO = ("^NSEI", "NIFTY 50", "")
INDIA_MARKET = [
    ("^BSESN", "SENSEX", ""),
    ("^NSEBANK", "BANK NIFTY", ""),
    ("INR=X", "USD/INR", "\u20b9"),
]

# landscape: the three small quotes under NIFTY
MINI_MARKET = [
    ("^BSESN", "SENSEX", ""),
    ("INR=X", "USD/INR", "\u20b9"),
    ("^IXIC", "NASDAQ", ""),
]

US_MARKET = [
    ("^IXIC", "NASDAQ", ""),
    ("NVDA", "NVIDIA", "$"),
    ("TXN", "TXN", "$"),
    ("GOOGL", "Google", "$"),
]

# the Pi's web server (pyserver) serves the kindle_auto folder
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kindle_auto", "status.png")
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
# ----------------------------------------


def _google_icon_kind(condition_type):
    ct = (condition_type or "").upper()
    if "THUNDER" in ct:
        return "storm"
    if "RAIN" in ct or "SHOWER" in ct or "DRIZZLE" in ct:
        return "rain"
    if "FOG" in ct or "MIST" in ct or "HAZE" in ct:
        return "fog"
    if "CLOUD" in ct or "OVERCAST" in ct:
        return "partly_cloudy" if "PARTLY" in ct else "cloudy"
    if "CLEAR" in ct:
        return "clear_day"
    return "partly_cloudy"


def get_google_weather(hours=6):
    if not GOOGLE_WEATHER_API_KEY:
        raise ValueError("Missing GOOGLE_WEATHER_API_KEY")

    cur_url = (
        "https://weather.googleapis.com/v1/currentConditions:lookup"
        f"?key={urllib.parse.quote(GOOGLE_WEATHER_API_KEY)}"
        f"&location.latitude={LAT}&location.longitude={LON}"
    )
    hr_url = (
        "https://weather.googleapis.com/v1/forecastHours:lookup"
        f"?key={urllib.parse.quote(GOOGLE_WEATHER_API_KEY)}"
        f"&location.latitude={LAT}&location.longitude={LON}&hours={hours}"
    )

    with urllib.request.urlopen(cur_url, timeout=10) as r:
        cur_data = json.load(r)
    temp_c = cur_data["temperature"]["degrees"]
    hum = cur_data.get("relativeHumidity")
    temp_str = f"{temp_c:.0f}\u00b0C"
    sub_str = (
        f"Humidity {hum}%"
        if hum is not None
        else cur_data.get("weatherCondition", {}).get("description", {}).get("text", "")
    )

    hourly_items = []
    with urllib.request.urlopen(hr_url, timeout=10) as r:
        hr_data = json.load(r)
    for item in hr_data.get("forecastHours", [])[:hours]:
        start_str = item.get("interval", {}).get("startTime", "")
        try:
            dt = datetime.datetime.fromisoformat(start_str.replace("Z", "+00:00")).astimezone()
            lbl = dt.strftime("%H:%M")
        except Exception:
            lbl = "--:--"
        t_val = item.get("temperature", {}).get("degrees")
        t_str = f"{t_val:.0f}\u00b0" if t_val is not None else "--\u00b0"
        ctype = item.get("weatherCondition", {}).get("type", "")
        hourly_items.append((lbl, t_str, _google_icon_kind(ctype)))

    return dict(temp=temp_c, feels=None, humidity=hum, wind=None, code=None, is_day=1,
                now=datetime.datetime.now(), days=[], aqi=None,
                hourly=[dict(label=l, temp=float(t.rstrip("\u00b0")) if t[0] != "-" else None,
                             kind=k, rain=0) for l, t, k in hourly_items])


def get_weather(hours=6):
    if USE_GOOGLE_WEATHER:
        try:
            return get_google_weather(hours=hours)
        except Exception as exc:
            print("Google weather fallback:", exc)

    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}"
        f"&timezone={urllib.parse.quote(TIMEZONE)}"
        "&current=temperature_2m,apparent_temperature,relative_humidity_2m,"
        "weather_code,is_day,wind_speed_10m"
        "&hourly=temperature_2m,weather_code,is_day,precipitation_probability"
        "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
        "precipitation_sum,sunrise,sunset,uv_index_max,weather_code"
        "&forecast_days=8"
    )
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            data = json.load(r)
    except Exception as exc:
        print("Weather fetch failed:", exc)
        return None

    cur = data.get("current", {})
    hourly = data.get("hourly", {})
    ref_dt = datetime.datetime.fromisoformat(cur["time"]) if cur.get("time") else datetime.datetime.now()

    def h(key, i, default=None):
        vals = hourly.get(key, [])
        return vals[i] if i < len(vals) and vals[i] is not None else default

    upcoming = []
    for i, t_iso in enumerate(hourly.get("time", [])):
        dt = datetime.datetime.fromisoformat(t_iso)
        if dt > ref_dt:
            upcoming.append(dict(
                label=dt.strftime("%H:%M"),
                temp=h("temperature_2m", i),
                kind=_wmo_icon_kind(h("weather_code", i, 1), h("is_day", i, 1)),
                rain=h("precipitation_probability", i, 0),
            ))
        if len(upcoming) >= hours:
            break

    daily = data.get("daily", {})
    days = []
    for i, day in enumerate(daily.get("time", [])):
        def dv(key):
            vals = daily.get(key, [])
            return vals[i] if i < len(vals) else None
        days.append(dict(
            date=datetime.date.fromisoformat(day),
            tmax=dv("temperature_2m_max"), tmin=dv("temperature_2m_min"),
            rain_pct=dv("precipitation_probability_max"), rain_mm=dv("precipitation_sum"),
            sunrise=dv("sunrise"), sunset=dv("sunset"),
            uv=dv("uv_index_max"), code=dv("weather_code"),
        ))

    return dict(
        temp=cur.get("temperature_2m"), feels=cur.get("apparent_temperature"),
        humidity=cur.get("relative_humidity_2m"), wind=cur.get("wind_speed_10m"),
        code=cur.get("weather_code"), is_day=cur.get("is_day", 1),
        now=ref_dt, hourly=upcoming, days=days, aqi=get_aqi(),
    )


def get_aqi():
    url = (f"https://air-quality-api.open-meteo.com/v1/air-quality"
           f"?latitude={LAT}&longitude={LON}&current=us_aqi")
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return json.load(r)["current"]["us_aqi"]
    except Exception as exc:
        print("AQI fetch failed:", exc)
        return None


WMO_TEXT = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Fog", 51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Freezing drizzle", 57: "Freezing drizzle", 61: "Light rain", 63: "Rain",
    65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain", 80: "Light showers",
    81: "Showers", 82: "Heavy showers", 95: "Thunderstorm", 96: "Thunderstorm", 99: "Thunderstorm",
}


def uv_word(uv):
    if uv is None:
        return ""
    return ("Low" if uv < 3 else "Moderate" if uv < 6 else "High" if uv < 8
            else "Very high" if uv < 11 else "Extreme")


def aqi_word(aqi):
    return ("Good" if aqi <= 50 else "Moderate" if aqi <= 100 else "Unhealthy*" if aqi <= 150
            else "Unhealthy" if aqi <= 200 else "Very poor" if aqi <= 300 else "Hazardous")


def days_from_today(days, now):
    """Daily forecast starting at today's date (the API's list can start a day early)."""
    today = now.date()
    return [x for x in days if x["date"] >= today]


def deg(v):
    return f"{v:.0f}\u00b0" if v is not None else "--\u00b0"


def _wmo_icon_kind(code, is_day=1):
    if code is None:
        return "none"
    if code in (95, 96, 99):
        return "storm"
    if code in (65, 67, 82):
        return "heavy_rain"
    if code in (61, 63, 66, 80, 81):
        return "rain"
    if code in (51, 53, 55, 56, 57):
        return "drizzle"
    if code in (45, 48):
        return "fog"
    if code in (1, 2):
        return "partly_cloudy" if is_day else "partly_cloudy_night"
    if code == 3:
        return "overcast"
    if code == 0:
        return "clear_day" if is_day else "clear_night"
    return "cloudy"


def _cloud(d, cx, cy, w, lw, fill=255, outline=0):
    """Cloud of width w centred on (cx, cy): union of three puffs and a flat base.
    The outline is drawn by painting the shape grown by lw in the outline colour,
    then the shape itself in the fill colour, so the puffs merge cleanly."""
    h = w * 0.34                       # base height
    by1 = cy + w * 0.22                # bottom of the cloud
    parts = [
        ("rr", (cx - w * 0.5, by1 - h, cx + w * 0.5, by1), h / 2),
        ("c", (cx - w * 0.20, by1 - h * 0.95), w * 0.20),
        ("c", (cx + w * 0.06, by1 - h * 1.25), w * 0.27),
        ("c", (cx + w * 0.30, by1 - h * 0.85), w * 0.17),
    ]

    def paint(grow, colour):
        for kind, geo, r in parts:
            if kind == "rr":
                x0, y0, x1, y1 = geo
                d.rounded_rectangle((x0 - grow, y0 - grow, x1 + grow, y1 + grow), radius=r + grow, fill=colour)
            else:
                x, y = geo
                d.ellipse((x - r - grow, y - r - grow, x + r + grow, y + r + grow), fill=colour)

    paint(lw, outline)
    paint(0, fill)
    return by1


SUN_STYLE = "B"   # A filled + 8 rays, B outline ring, C big disc + 12 short rays, D long/short rays


def _sun(d, cx, cy, r, lw, rays=True, style=None):
    style = style or SUN_STYLE
    if style == "B":
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=0, width=max(2, lw))
    elif style == "C":
        r *= 1.15
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=0)
    else:
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=0)
    if not rays:
        return
    if style == "C":
        angles, inner, outer = range(0, 360, 30), [1.35] * 12, [1.70] * 12
    elif style == "D":
        angles = range(0, 360, 45)
        inner = [1.40] * 8
        outer = [2.05 if a % 90 == 0 else 1.75 for a in angles]
    else:
        angles, inner, outer = range(0, 360, 45), [1.45] * 8, [1.95] * 8
    for a, i, o in zip(angles, inner, outer):
        ra = math.radians(a)
        _rline(d, cx + math.cos(ra) * r * i, cy + math.sin(ra) * r * i,
               cx + math.cos(ra) * r * o, cy + math.sin(ra) * r * o, lw)


def _rline(d, x0, y0, x1, y1, w, fill=0):
    """Line with round caps."""
    d.line((x0, y0, x1, y1), fill=fill, width=w)
    r = (w - 1) / 2                    # slightly under half width so caps don't bulge
    if r >= 1.5:
        for x, y in ((x0, y0), (x1, y1)):
            d.ellipse((x - r, y - r, x + r, y + r), fill=fill)


def _moon(d, cx, cy, r, bg=255):
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=0)
    cr = r * 0.86
    ox, oy = cx + r * 0.48, cy - r * 0.30
    d.ellipse((ox - cr, oy - cr, ox + cr, oy + cr), fill=bg)


# Weather Icons by Erik Flowers (SIL OFL 1.1), https://github.com/erikflowers/weather-icons
WEATHER_ICON_FONT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts",
                                 "weathericons-regular-webfont.ttf")
WEATHER_GLYPHS = {
    "clear_day": "\uf00d", "clear_night": "\uf02e",
    "partly_cloudy": "\uf002", "partly_cloudy_night": "\uf086",
    "cloudy": "\uf041", "overcast": "\uf013",
    "drizzle": "\uf01c", "rain": "\uf01a", "heavy_rain": "\uf019",
    "storm": "\uf01e", "fog": "\uf014",
}
_icon_fonts = {}


def draw_weather_icon(d, cx, cy, size, kind):
    """Weather Icons glyph centred (by its ink) on (cx, cy); hand-drawn fallback."""
    ch = WEATHER_GLYPHS.get(kind)
    if ch and os.path.exists(WEATHER_ICON_FONT):
        px = int(size * 0.70)
        fnt = _icon_fonts.get(px)
        if fnt is None:
            fnt = _icon_fonts[px] = ImageFont.truetype(WEATHER_ICON_FONT, px)
        x0, y0, x1, y1 = d.textbbox((0, 0), ch, font=fnt)
        d.text((cx - (x0 + x1) / 2, cy - (y0 + y1) / 2), ch, font=fnt, fill=0)
        return
    draw_weather_icon_drawn(d, cx, cy, size, kind)


def draw_weather_icon_drawn(d, cx, cy, size, kind):
    """E-ink weather icon in a size x size box centred on (cx, cy)."""
    s = size
    lw = max(2, round(s * 0.05))       # outline / stroke width scales with size

    if kind == "none":
        d.line((cx - s * 0.2, cy, cx + s * 0.2, cy), fill=140, width=lw)
        return
    if kind == "clear_day":
        _sun(d, cx, cy, s * 0.21, lw)
        return
    if kind == "clear_night":
        _moon(d, cx, cy, s * 0.30)
        return
    if kind == "fog":
        # four staggered mist bands with round ends, no cloud
        flw = max(3, round(s * 0.055))
        for dy, x0, x1 in ((-0.27, -0.34, 0.18), (-0.09, -0.22, 0.36),
                           (0.09, -0.36, 0.26), (0.27, -0.18, 0.34)):
            _rline(d, cx + x0 * s, cy + dy * s, cx + x1 * s, cy + dy * s, flw)
        return

    # everything else is built around a cloud (cloud height is about 0.7 x its width)
    has_precip = kind in ("drizzle", "rain", "heavy_rain", "storm")
    if kind in ("partly_cloudy", "partly_cloudy_night"):
        # sun / moon peeking out at the top right, cloud in front at bottom left
        if kind == "partly_cloudy":
            _sun(d, cx + s * 0.18, cy - s * 0.19, s * 0.12, max(2, lw - 1))
        else:
            _moon(d, cx + s * 0.18, cy - s * 0.18, s * 0.19)
        bottom = _cloud(d, cx - s * 0.08, cy + s * 0.16, s * 0.58, lw)
    elif kind == "overcast":
        # grey cloud behind and above the main one
        _cloud(d, cx + s * 0.12, cy - s * 0.08, s * 0.52, lw, fill=170, outline=0)
        bottom = _cloud(d, cx - s * 0.06, cy + s * 0.12, s * 0.66, lw)
    elif has_precip:
        bottom = _cloud(d, cx, cy - s * 0.10, s * 0.68, lw)
    else:
        bottom = _cloud(d, cx, cy + s * 0.10, s * 0.76, lw)

    top = bottom + s * 0.08
    if kind == "drizzle":
        r = max(2, s * 0.035)
        for dx, dy in ((-0.18, 0), (0.0, 0.08), (0.18, 0), (-0.09, 0.17), (0.09, 0.17)):
            x, y = cx + dx * s, top + dy * s + r
            d.ellipse((x - r, y - r, x + r, y + r), fill=0)
    elif kind in ("rain", "heavy_rain"):
        n = 2 if kind == "rain" else 3
        span = 0.26 if kind == "rain" else 0.40
        ln = s * (0.20 if kind == "rain" else 0.24)
        for i in range(n):
            x = cx - span * s / 2 + i * span * s / (n - 1)
            _rline(d, x + ln * 0.3, top, x - ln * 0.3, top + ln, lw)
    elif kind == "storm":
        # a big bolt that overlaps the cloud's base, with a white halo so it reads
        b = s * 0.46
        x0, y0 = cx + s * 0.02, bottom - s * 0.10
        bolt = [(x0 + b * 0.18, y0), (x0 - b * 0.30, y0 + b * 0.56), (x0 - b * 0.02, y0 + b * 0.56),
                (x0 - b * 0.22, y0 + b * 1.02), (x0 + b * 0.36, y0 + b * 0.38),
                (x0 + b * 0.06, y0 + b * 0.38), (x0 + b * 0.34, y0)]
        halo = max(3, round(s * 0.05))
        for ox in (-halo, 0, halo):
            for oy in (-halo, 0, halo):
                d.polygon([(x + ox, y + oy) for x, y in bolt], fill=255)
        d.polygon(bolt, fill=0)


def draw_drop(d, x, y, size, fill=0):
    """Raindrop whose bounding box starts at (x, y)."""
    r = size * 0.36
    cx, cy = x + size * 0.5, y + size - r
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill)
    d.polygon([(cx - r * 0.92, cy - r * 0.35), (cx, y), (cx + r * 0.92, cy - r * 0.35)], fill=fill)


def draw_sun_small(d, x, y, size, half=False):
    """Small sun (or a sunrise half-sun on a horizon line) in a size x size box."""
    cx, cy = x + size * 0.5, y + size * (0.68 if half else 0.5)
    r = size * 0.22
    for a in range(0, 360, 45):
        if half and 0 < a < 180:
            continue
        ra = math.radians(a)
        d.line((cx + math.cos(ra) * r * 1.5, cy + math.sin(ra) * r * 1.5,
                cx + math.cos(ra) * r * 2.1, cy + math.sin(ra) * r * 2.1), fill=0, width=2)
    if half:
        d.pieslice((cx - r, cy - r, cx + r, cy + r), 180, 360, fill=0)
        d.line((x, cy, x + size, cy), fill=0, width=2)
    else:
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=0)


def fetch_quote(symbol, intraday=False):
    """Return dict(price, prev, chg, pct, closes, is_open, as_of) or None."""
    encoded = urllib.parse.quote(symbol, safe="")
    interval = "5m" if intraday else "1d"
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?interval={interval}&range=1d"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            res = json.load(r)["chart"]["result"][0]
        meta = res["meta"]
        price = meta.get("regularMarketPrice")
        if price is None:
            return None
        # change is measured against the previous session's close (standard)
        prev = meta.get("chartPreviousClose") or meta.get("previousClose")
        closes = []
        if intraday:
            q = (res.get("indicators", {}).get("quote") or [{}])[0]
            closes = [c for c in q.get("close", []) if c is not None]

        period = meta.get("currentTradingPeriod", {}).get("regular", {})
        now_ts = datetime.datetime.now().timestamp()
        is_open = bool(period) and period.get("start", 0) <= now_ts <= period.get("end", 0)
        tz = datetime.timezone(datetime.timedelta(seconds=meta.get("gmtoffset", 0)))
        as_of = datetime.datetime.fromtimestamp(meta.get("regularMarketTime", now_ts), tz)

        chg = price - prev if prev else None
        pct = chg / prev * 100 if prev else None
        return dict(price=price, prev=prev, chg=chg, pct=pct, closes=closes,
                    is_open=is_open, as_of=as_of)
    except Exception as exc:
        print("quote failed", symbol, exc)
        return None


def fmt_price(v, prefix):
    if v is None:
        return "--"
    if prefix == "":
        return f"{v:,.0f}" if abs(v) >= 1000 else f"{v:,.2f}"
    return f"{prefix}{v:,.2f}"


def fmt_change(q, prefix, with_points=True):
    """'\u25b2 +1.8%  +416'  /  '\u25bc -0.8%  -212'"""
    if not q or q["chg"] is None:
        return "", None
    up = q["chg"] >= 0
    arrow = "\u25b2" if up else "\u25bc"
    sign = "+" if up else "\u2212"
    pts = abs(q["chg"])
    if prefix == "" and q["price"] >= 1000:
        pts_s = f"{pts:,.0f}"
    else:
        pts_s = f"{prefix}{pts:,.2f}"
    txt = f"{arrow} {sign}{abs(q['pct']):.2f}%"
    if with_points:
        txt += f"  {sign}{pts_s}"
    return txt, up


def market_status(q):
    if not q:
        return ""
    if q["is_open"]:
        return "LIVE"
    return "CLOSED \u00b7 " + q["as_of"].strftime("%a %H:%M")


def _parse_pubdate(text):
    if not text:
        return None
    text = text.strip()
    try:
        dt = email.utils.parsedate_to_datetime(text)
    except Exception:
        try:
            dt = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except Exception:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def fmt_age(dt, now):
    if dt is None:
        return ""
    mins = max(0, int((now - dt).total_seconds() // 60))
    if mins < 60:
        return f"{mins}m"
    if mins < 48 * 60:
        return f"{mins // 60}h"
    return f"{mins // 1440}d"


def get_headlines(rss_url, limit=6):
    """Newest-first list of (title, age_str); empty list on failure."""
    try:
        req = urllib.request.Request(rss_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            root = ET.fromstring(r.read())
    except Exception as exc:
        print("news failed", rss_url, exc)
        return []
    now = datetime.datetime.now(datetime.timezone.utc)
    items, seen = [], set()
    for it in root.iter("item"):
        title = " ".join(html.unescape(it.findtext("title", "") or "").split())
        if not title or title in seen or len(title.split()) < 4:
            continue
        seen.add(title)
        items.append((_parse_pubdate(it.findtext("pubDate")), title))
    oldest = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
    items.sort(key=lambda x: x[0] or oldest, reverse=True)
    return [(t, fmt_age(dt, now)) for dt, t in items[:limit]]


def get_news_mix():
    """[(code, title, age)] in NEWS_MIX order: newest N from each topic."""
    urls = dict(NEWS_TOPICS)
    out = []
    for topic, code, n in NEWS_MIX:
        for title, age in get_headlines(urls[topic], limit=n + 2)[:n + 2]:
            out.append((code, title, age, n))
    # keep n per topic but leave spares at the end in case long ones get skipped
    first, spare, used = [], [], {}
    for code, title, age, n in out:
        if used.get(code, 0) < n:
            first.append((code, title, age))
            used[code] = used.get(code, 0) + 1
        else:
            spare.append((code, title, age))
    return first, spare


def current_news_topic(now):
    slot = (now.hour * 60 + now.minute) // NEWS_ROTATE_MIN
    i = slot % len(NEWS_TOPICS)
    return i, NEWS_TOPICS[i]


def font(path, size):
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        if path != FONT:            # e.g. serif missing on the Pi: use the sans font
            return font(FONT, size)
        return ImageFont.load_default()


def wrap_hanging(draw, text, fnt, first_max_w, rest_max_w):
    """Wrap text with first line width `first_max_w` and continuation width `rest_max_w`."""
    lines, cur = [], ""
    limit_w = first_max_w
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=fnt) <= limit_w:
            cur = trial
        else:
            if cur:
                lines.append(cur)
                limit_w = rest_max_w
            cur = word
    if cur:
        lines.append(cur)
    return lines


def draw_section_header(d, title, tag, x, y, width, sec_f, tag_f):
    d.text((x, y), title, font=sec_f, fill=40)
    if tag:
        tw = d.textlength(title, font=sec_f)
        bx = x + tw + 14
        th = sec_f.getbbox(title)[3]
        pad_x, pad_y = 8, 3
        bw = d.textlength(tag, font=tag_f) + pad_x * 2
        bh = th + pad_y * 2
        by = y - pad_y + 1
        d.rounded_rectangle((bx, by, bx + bw, by + bh), radius=6, outline=150, width=1)
        d.text((bx + pad_x, by + pad_y - 1), tag, font=tag_f, fill=90)


def draw_status(d, text, right_x, y, f):
    """Right-aligned market status: filled dot when live."""
    if not text:
        return
    tw = d.textlength(text, font=f)
    x = right_x - tw
    d.text((x, y), text, font=f, fill=0 if text == "LIVE" else 110)
    if text == "LIVE":
        r = 6
        cy = y + f.getbbox(text)[3] * 0.55
        d.ellipse((x - 3 * r, cy - r, x - r, cy + r), fill=0)


def draw_sparkline(d, closes, prev, box):
    """Intraday line with a dotted previous-close baseline."""
    x0, y0, x1, y1 = box
    if len(closes) < 2:
        return
    lo = min(closes + ([prev] if prev else []))
    hi = max(closes + ([prev] if prev else []))
    span = (hi - lo) or 1

    def ypos(v):
        return y1 - (v - lo) / span * (y1 - y0)

    n = len(closes)
    # a full session of 5-minute bars is ~75 points; keep the x scale fixed
    slots = max(n, 75)
    pts = [(x0 + i / (slots - 1) * (x1 - x0), ypos(v)) for i, v in enumerate(closes)]

    if prev:
        by = ypos(prev)
        x = x0
        while x < x1:
            d.line((x, by, min(x + 6, x1), by), fill=150, width=2)
            x += 12
    # light fill under the line, then the line itself
    d.polygon(pts + [(pts[-1][0], y1), (pts[0][0], y1)], fill=228)
    d.line(pts, fill=0, width=3, joint="curve")
    lx, ly = pts[-1]
    d.ellipse((lx - 5, ly - 5, lx + 5, ly + 5), fill=0)


def draw_quote_cols(d, items, y, pad, width, label_f, price_f, chg_f):
    """items: [(label, quote_dict_or_None, prefix)]; returns bottom y."""
    col_w = (width - 2 * pad) / len(items)
    price_h = price_f.getbbox("0")[3]
    for idx, (label, q, prefix) in enumerate(items):
        x = pad + idx * col_w
        d.text((x, y), label, font=label_f, fill=95)
        d.text((x, y + 28), fmt_price(q["price"] if q else None, prefix), font=price_f, fill=0)
        chg, up = fmt_change(q, prefix, with_points=False)
        if chg:
            d.text((x, y + 28 + price_h + 10), chg, font=chg_f, fill=0 if not up else 60)
    return y + 28 + price_h + 10 + chg_f.getbbox("0")[3]


def draw_news_block(d, tag, next_tag, items, y, pad, width, sec_f, tag_f, body_f, age_f, line_step, item_gap, footer_limit,
                    plain_header=False):
    if plain_header:   # "NEWS  WORLD" in the same quiet style as the other headings
        d.text((pad, y), "NEWS", font=sec_f, fill=30)
        d.text((pad + d.textlength("NEWS", font=sec_f) + 14, y + 2), tag, font=tag_f, fill=120)
    else:
        draw_section_header(d, "NEWS", tag, pad, y, width, sec_f, tag_f)
    if next_tag:
        hint = "next: " + next_tag
        d.text((width - pad - d.textlength(hint, font=tag_f), y + 2), hint, font=tag_f, fill=130)
    y += 34

    if not items:
        d.text((pad, y), tag.title() + " news unavailable", font=body_f, fill=110)
        return y + line_step

    age_w = d.textlength("00h", font=age_f) + 14
    text_x = pad + age_w
    text_w = width - pad - text_x

    for title, age in items:
        wrapped = wrap_hanging(d, title, body_f, text_w, text_w)
        if y + len(wrapped) * line_step > footer_limit:
            continue   # too long for the space left: try a shorter headline
        # age right-aligned in its column, baseline-matched to the headline
        aw = d.textlength(age, font=age_f)
        d.text((text_x - 14 - aw, y + 6), age, font=age_f, fill=110)
        for line in wrapped:
            d.text((text_x, y), line, font=body_f, fill=0)
            y += line_step
        y += item_gap
    return y


def draw_weather(d, wx, now, y, pad):
    small_f = font(FONT, int(WIDTH * 0.024))
    small_b = font(FONT_BOLD, int(WIDTH * 0.026))
    tiny_b = font(FONT_BOLD, int(WIDTH * 0.019))

    # ---- left: big temperature, condition icon, feels-like / humidity / wind
    temp_f = font(FONT_BOLD, int(WIDTH * 0.120))
    temp_s = f"{wx['temp']:.0f}\u00b0" if wx and wx["temp"] is not None else "--\u00b0"
    d.text((pad, y), temp_s, font=temp_f, fill=0)
    tw = d.textlength(temp_s, font=temp_f)
    if wx and wx["code"] is not None:
        draw_weather_icon(d, pad + tw + 70, y + 66, 120, _wmo_icon_kind(wx["code"], wx["is_day"]))

    line1 = WMO_TEXT.get(wx["code"], "") if wx else "Weather unavailable"
    if wx and wx["feels"] is not None:
        line1 += f"  \u00b7  feels {deg(wx['feels'])}"
    parts = []
    if wx and wx["humidity"] is not None:
        parts.append(f"Humidity {wx['humidity']:.0f}%")
    if wx and wx["wind"] is not None:
        parts.append(f"Wind {wx['wind']:.0f} km/h")
    d.text((pad, y + 142), line1, font=font(FONT_BOLD, int(WIDTH * 0.029)), fill=20)
    d.text((pad, y + 182), "  \u00b7  ".join(parts), font=font(FONT, int(WIDTH * 0.026)), fill=80)

    # ---- right: day card (today, or tomorrow once the evening starts)
    cx0, cx1 = int(WIDTH * 0.52), WIDTH - pad
    cy0, cy1 = y + 4, y + 214
    d.rounded_rectangle((cx0, cy0, cx1, cy1), radius=16, outline=200, width=2, fill=250)
    days = wx["days"] if wx else []
    use_tomorrow = now.hour >= 18 and len(days) > 1
    days = days_from_today(days, now)
    day = days[1 if use_tomorrow else 0] if days else None
    ix = cx0 + 22
    ry = cy0 + 16
    title = "TOMORROW" if use_tomorrow else "TODAY"
    d.text((ix, ry), title, font=tiny_b, fill=90)
    if day and day["code"] is not None:
        cond = WMO_TEXT.get(day["code"], "")
        d.text((cx1 - 22 - d.textlength(cond, font=tiny_b), ry), cond, font=tiny_b, fill=90)
    ry += 36

    if day:
        # min/max range bar with today's position marked
        lo_s, hi_s = deg(day["tmin"]), deg(day["tmax"])
        d.text((ix, ry - 4), lo_s, font=small_b, fill=0)
        hx = cx1 - 22 - d.textlength(hi_s, font=small_b)
        d.text((hx, ry - 4), hi_s, font=small_b, fill=0)
        bx0 = ix + d.textlength(lo_s, font=small_b) + 14
        bx1 = hx - 14
        by = ry + 13
        d.rounded_rectangle((bx0, by - 6, bx1, by + 6), radius=6, fill=215)
        if not use_tomorrow and wx["temp"] is not None and day["tmax"] != day["tmin"]:
            f = (wx["temp"] - day["tmin"]) / (day["tmax"] - day["tmin"])
            px = bx0 + max(0, min(1, f)) * (bx1 - bx0)
            d.rounded_rectangle((bx0, by - 6, px, by + 6), radius=6, fill=120)
            d.ellipse((px - 11, by - 11, px + 11, by + 11), fill=255, outline=0, width=4)
        ry += 44

        rain = f"Rain {day['rain_pct'] or 0:.0f}%"
        if day["rain_mm"]:
            rain += f"  \u00b7  {day['rain_mm']:.1f} mm"
        draw_drop(d, ix + 2, ry + 1, 24)
        d.text((ix + 36, ry), rain, font=small_f, fill=0)
        ry += 38

        sr = day["sunrise"][-5:] if day["sunrise"] else "--"
        ss = day["sunset"][-5:] if day["sunset"] else "--"
        draw_sun_small(d, ix, ry, 28, half=True)
        d.text((ix + 36, ry), f"{sr} \u2191   {ss} \u2193", font=small_f, fill=0)
        ry += 38

        bits = []
        if day["uv"] is not None:
            bits.append(f"UV {day['uv']:.0f} {uv_word(day['uv'])}")
        if wx.get("aqi") is not None:
            bits.append(f"AQI {wx['aqi']:.0f} {aqi_word(wx['aqi'])}")
        draw_sun_small(d, ix, ry, 28)
        line = "  \u00b7  ".join(bits)
        while bits and d.textlength(line, font=small_f) > cx1 - 22 - (ix + 36):
            bits = bits[:-1]   # drop AQI rather than overflow the card
            line = "  \u00b7  ".join(bits)
        d.text((ix + 36, ry), line, font=small_f, fill=0)
    else:
        d.text((ix, ry), "forecast unavailable", font=small_f, fill=110)

    # ---- hourly strip: time, icon, temp, rain chance with a gauge fill
    y = cy1 + 22
    hourly = (wx["hourly"] if wx else []) or [
        dict(label="--:--", temp=None, kind="none", rain=0) for _ in range(FORECAST_HOURS)]
    hr_time_f = font(FONT, int(WIDTH * 0.023))
    hr_temp_f = font(FONT_BOLD, int(WIDTH * 0.029))
    rain_f = font(FONT_BOLD, int(WIDTH * 0.019))
    col_w = (WIDTH - 2 * pad) / len(hourly)
    icon_sz = int(col_w * 0.36)
    card_h = 100 + icon_sz

    for idx, hr in enumerate(hourly):
        x0 = pad + idx * col_w + 4
        x1 = pad + (idx + 1) * col_w - 4
        cx = (x0 + x1) / 2
        first = idx == 0
        box = (x0, y - 6, x1, y + card_h)
        d.rounded_rectangle(box, radius=12, fill=250, outline=150 if first else 215, width=2 if first else 1)
        # rain gauge: shade the card from the bottom up, in proportion to chance of rain
        pct = max(0, min(100, hr["rain"] or 0))
        if pct >= 10:
            top = box[3] - (card_h + 6) * pct / 100
            d.rounded_rectangle((x0 + 2, max(top, box[1] + 2), x1 - 2, box[3] - 2), radius=10, fill=228)
        tw = d.textlength(hr["label"], font=hr_time_f)
        d.text((cx - tw / 2, y), hr["label"], font=hr_time_f, fill=60 if first else 95)
        draw_weather_icon(d, cx, y + 27 + icon_sz * 0.5, icon_sz, hr["kind"])
        t = deg(hr["temp"])
        d.text((cx - d.textlength(t, font=hr_temp_f) / 2, y + 30 + icon_sz), t, font=hr_temp_f, fill=0)
        rs = f"{pct:.0f}%"
        rw = d.textlength(rs, font=rain_f) + 20
        draw_drop(d, cx - rw / 2, y + 72 + icon_sz, 15, fill=0 if pct >= 30 else 130)
        d.text((cx - rw / 2 + 20, y + 70 + icon_sz), rs, font=rain_f, fill=0 if pct >= 30 else 130)
    return y + card_h + 14


SERIF = "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"
SERIF_B = "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"
QUOTE_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "quote_cache.json")
FALLBACK_QUOTES = [
    ("The best time to plant a tree was 20 years ago. The second best time is now.", "Chinese proverb"),
    ("Simplicity is the ultimate sophistication.", "Leonardo da Vinci"),
    ("What we think, we become.", "Buddha"),
]


def get_quote(now):
    """Quote of the day from ZenQuotes, fetched once per day and cached on disk."""
    today = now.date().isoformat()
    try:
        with open(QUOTE_CACHE) as fh:
            c = json.load(fh)
        if c.get("date") == today:
            return c["q"], c["a"]
    except Exception:
        pass
    try:
        req = urllib.request.Request("https://zenquotes.io/api/today", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            q = json.load(r)[0]
        text, author = html.unescape(q["q"]).strip(), q["a"].strip()
        if text:
            with open(QUOTE_CACHE, "w") as fh:
                json.dump({"date": today, "q": text, "a": author}, fh)
            return text, author
    except Exception as exc:
        print("quote failed:", exc)
    return FALLBACK_QUOTES[now.toordinal() % len(FALLBACK_QUOTES)]


def render_landscape(now):
    """1448x1072: weather + quote on the left, markets + news on the right, dashed split."""
    W, H = HEIGHT, WIDTH
    PAD = 48
    GUT = 56                          # gap holding the dashed divider
    COL = (W - 2 * PAD - GUT) // 2
    LX = PAD
    RX = PAD + COL + GUT
    F, FB = FONT, FONT_BOLD
    f = font
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)

    def hdash(x0, x1, y, fill=190):
        x = x0
        while x < x1:
            d.line((x, y, min(x + 10, x1), y), fill=fill, width=2)
            x += 20

    # ---------------- dashed split ----------------
    sx = PAD + COL + GUT // 2
    yy = PAD
    while yy < H - PAD:
        d.line((sx, yy, sx, min(yy + 14, H - PAD)), fill=150, width=2)
        yy += 26


    def hdash(x0, x1, y, fill=190):
        x = x0
        while x < x1:
            d.line((x, y, min(x + 10, x1), y), fill=fill, width=2)
            x += 20


    # ================= LEFT: weather =================
    wx = get_weather(hours=12)
    if not wx:   # weather service unreachable: draw the layout with placeholders
        wx = dict(temp=None, feels=None, humidity=None, wind=None, code=None, is_day=1,
                  hourly=[], days=[], aqi=None)
    y = PAD - 8

    # header: short date
    d.text((LX, y), now.strftime("%a, %d %b"), font=f(FB, 42), fill=0)
    y += 64

    # now: big temperature, icon, then three short lines to the right
    temp_f = f(FB, 118)
    temp_s = deg(wx["temp"])
    d.text((LX, y - 10), temp_s, font=temp_f, fill=0)
    tw = d.textlength(temp_s, font=temp_f)
    if wx["code"] is not None:
        draw_weather_icon(d, LX + tw + 58, y + 52, 108, _wmo_icon_kind(wx["code"], wx["is_day"]))
    # current condition under the big temperature
    cond = WMO_TEXT.get(wx["code"], "") if wx["code"] is not None else "Weather unavailable"
    d.text((LX + 4, y + 116), cond, font=f(FB, 36), fill=0)
    nf = f(F, 31)
    lines = []
    if wx["feels"] is not None:
        lines.append(f"Feels {deg(wx['feels'])}")
    if wx["humidity"] is not None:
        lines.append(f"Humidity {wx['humidity']:.0f}%")
    if wx["wind"] is not None:
        lines.append(f"Wind {wx['wind']:.0f} km/h")
    for i, ln in enumerate(lines):
        # right-aligned against the centre divider, centred on the temperature block
        d.text((LX + COL - d.textlength(ln, font=nf), y + 22 + i * 46), ln, font=nf, fill=30)
    y += 176

    # day card (today, or tomorrow from 6 pm)
    days = days_from_today(wx["days"], now)
    use_tom = now.hour >= 18 and len(days) > 1
    day = days[1 if use_tom else 0] if days else None
    c0, c1 = y, y + 214
    d.rounded_rectangle((LX, c0, LX + COL, c1), radius=16, outline=200, width=2, fill=250)
    ix, ry = LX + 22, c0 + 16
    tb = f(FB, 27)
    d.text((ix, ry), "TOMORROW" if use_tom else "TODAY", font=tb, fill=60)
    if not day:
        d.text((ix, ry + 50), "forecast unavailable", font=f(F, 27), fill=110)
    else:
        dc = WMO_TEXT.get(day["code"], "")
        dcf = f(FB, 30)
        d.text((LX + COL - 22 - d.textlength(dc, font=dcf), ry - 2), dc, font=dcf, fill=0)
        ry += 46
        sb = f(FB, 36)
        lo_s, hi_s = deg(day["tmin"]), deg(day["tmax"])
        d.text((ix, ry - 6), lo_s, font=sb, fill=0)
        hx = LX + COL - 22 - d.textlength(hi_s, font=sb)
        d.text((hx, ry - 6), hi_s, font=sb, fill=0)
        bx0, bx1, by = ix + d.textlength(lo_s, font=sb) + 16, hx - 16, ry + 15
        d.rounded_rectangle((bx0, by - 7, bx1, by + 7), radius=7, fill=215)
        if not use_tom and wx["temp"] is not None and day["tmax"] != day["tmin"]:
            p = max(0, min(1, (wx["temp"] - day["tmin"]) / (day["tmax"] - day["tmin"])))
            px = bx0 + p * (bx1 - bx0)
            d.rounded_rectangle((bx0, by - 7, px, by + 7), radius=7, fill=120)
            d.ellipse((px - 13, by - 13, px + 13, by + 13), fill=255, outline=0, width=4)
        ry += 56
        sf = f(F, 29)
        # row: rain | sunrise-sunset
        draw_drop(d, ix + 2, ry + 2, 26)
        rain = f"{day['rain_pct'] or 0:.0f}%" + (f" · {day['rain_mm']:.1f} mm" if day["rain_mm"] else "")
        d.text((ix + 36, ry), rain, font=sf, fill=0)
        sx2 = LX + COL // 2 + 10
        draw_sun_small(d, sx2, ry - 1, 30, half=True)
        sr = day["sunrise"][-5:] if day["sunrise"] else "--"
        ss = day["sunset"][-5:] if day["sunset"] else "--"
        d.text((sx2 + 38, ry), f"{sr}↑  {ss}↓", font=sf, fill=0)
        ry += 44
        # row: UV | AQI
        draw_sun_small(d, ix, ry - 1, 30)
        if day["uv"] is not None:
            d.text((ix + 36, ry), f"UV {day['uv']:.0f} {uv_word(day['uv'])}", font=sf, fill=0)
        if wx.get("aqi") is not None:
            d.text((sx2 + 38, ry), f"AQI {wx['aqi']:.0f} {aqi_word(wx['aqi'])}", font=sf, fill=0)
    y = c1 + 22

    # next 6 hours
    hrs = wx["hourly"][:6]          # every hour for the next 6 hours
    d.text((LX, y), "NEXT 6 HOURS", font=f(FB, 24), fill=40)
    y += 38
    if hrs:
        cw = COL / len(hrs)
        card_h = 182
        tf, hf, rf = f(F, 25), f(FB, 34), f(FB, 22)
        for i, hr in enumerate(hrs):
            x0, x1 = LX + i * cw + 3, LX + (i + 1) * cw - 3
            cx = (x0 + x1) / 2
            d.rounded_rectangle((x0, y, x1, y + card_h), radius=12, fill=250,
                                outline=150 if i == 0 else 215, width=2 if i == 0 else 1)
            pct = max(0, min(100, hr["rain"] or 0))
            if pct >= 10:
                top = y + card_h - card_h * pct / 100
                d.rounded_rectangle((x0 + 2, max(top, y + 2), x1 - 2, y + card_h - 2), radius=10, fill=228)
            d.text((cx - d.textlength(hr["label"], font=tf) / 2, y + 8), hr["label"], font=tf, fill=60)
            draw_weather_icon(d, cx, y + 68, 56, hr["kind"])
            t = deg(hr["temp"])
            d.text((cx - d.textlength(t, font=hf) / 2, y + 102), t, font=hf, fill=0)
            rs = f"{pct:.0f}%"
            rw = d.textlength(rs, font=rf) + 20
            col = 0 if pct >= 30 else 110
            draw_drop(d, cx - rw / 2, y + 151, 17, fill=col)
            d.text((cx - rw / 2 + 20, y + 147), rs, font=rf, fill=col)
        y += card_h + 20
    else:
        d.text((LX, y), "hourly forecast unavailable", font=f(F, 27), fill=110)
        y += 60

    # 3-day outlook, temperature bars on a shared scale so days compare at a glance
    hdash(LX, LX + COL, y)
    y += 18
    d.text((LX, y), "NEXT 3 DAYS", font=f(FB, 24), fill=40)
    y += 44
    start = 2 if use_tom else 1
    outlook = [x for x in days[start:start + 3] if x["tmin"] is not None and x["tmax"] is not None]
    rowf, rowb = f(F, 32), f(FB, 32)
    tf_lo, tf_hi = f(F, 30), f(FB, 30)
    rain_col = 118                     # width reserved for the rain % on the right
    for od in outlook:
        d.text((LX, y), od["date"].strftime("%a"), font=rowb, fill=0)
        draw_weather_icon(d, LX + 132, y + 20, 52, _wmo_icon_kind(od["code"] or 1))
        # low / high, right-aligned just before the rain column
        lo_s, sep, hi_s = deg(od["tmin"]), " / ", deg(od["tmax"])
        t_right = LX + COL - rain_col
        hx = t_right - d.textlength(hi_s, font=tf_hi)
        sx = hx - d.textlength(sep, font=tf_lo)
        lx = sx - d.textlength(lo_s, font=tf_lo)
        d.text((lx, y + 2), lo_s, font=tf_lo, fill=90)
        d.text((sx, y + 2), sep, font=tf_lo, fill=150)
        d.text((hx, y + 2), hi_s, font=tf_hi, fill=0)
        # forecast in words between the icon and the temperatures
        words = WMO_TEXT.get(od["code"], "")
        wx0, wmax = LX + 176, lx - 14 - (LX + 176)
        for size in (28, 26, 24, 22):
            wf = f(F, size)
            if d.textlength(words, font=wf) <= wmax:
                break
        while words and d.textlength(words, font=wf) > wmax:
            words = words[:-2] + "\u2026"
        d.text((wx0, y + 4 + (28 - size) // 2), words, font=wf, fill=30)
        rp = od["rain_pct"] or 0
        col = 0 if rp >= 30 else 110
        rtxt = f"{rp:.0f}%"
        rtw = d.textlength(rtxt, font=rowf)
        draw_drop(d, LX + COL - rtw - 32, y + 6, 24, fill=col)
        d.text((LX + COL - rtw, y), rtxt, font=rowf, fill=col)
        y += 60

    lf = f(F, 24)
    d.text((LX, H - PAD - 20), LOCATION_NAME, font=lf, fill=110)

    # ================= RIGHT: minimal markets strip, then news =================
    y = PAD - 6
    sec_f, st_f = f(FB, 29), f(F, 25)
    hs, hl, hp = INDIA_HERO
    hero = fetch_quote(hs, intraday=True)
    d.text((RX, y), "MARKETS", font=sec_f, fill=30)
    status = market_status(hero)
    if status:
        d.text((RX + COL - d.textlength(status, font=st_f), y + 2), status, font=st_f, fill=110)
    y += 48

    # row 1: NIFTY price + change on the left, small intraday chart on the right
    d.text((RX, y), hl, font=f(F, 30), fill=70)
    ps = fmt_price(hero["price"] if hero else None, hp)
    pf = f(FB, 62)
    d.text((RX, y + 34), ps, font=pf, fill=0)
    chg, up = fmt_change(hero, hp, with_points=False)
    if chg:
        d.text((RX + d.textlength(ps, font=pf) + 14, y + 60), chg, font=f(FB, 32), fill=0)
    if hero and hero["closes"]:
        draw_sparkline(d, hero["closes"], hero["prev"], (RX + 490, y + 14, RX + COL, y + 100))
    y += 122

    # row 2: three small quotes
    mini = [MINI_MARKET[0], MINI_MARKET[1], MINI_MARKET[2]]
    cw = COL / len(mini)
    lf, vf, cf = f(F, 27), f(FB, 34), f(F, 26)
    for i, (sym, label, prefix) in enumerate(mini):
        q = fetch_quote(sym)
        x = RX + i * cw
        d.text((x, y), label, font=lf, fill=80)
        vs = fmt_price(q["price"] if q else None, prefix)
        d.text((x, y + 32), vs, font=vf, fill=0)
        if q and q["pct"] is not None:
            cs = ("\u25b2 " if q["chg"] >= 0 else "\u25bc ") + f"{abs(q['pct']):.2f}%"
            d.text((x, y + 76), cs, font=cf, fill=40)
    y += 122
    hdash(RX, RX + COL, y)
    y += 20

    # news: a mix of topics, each headline tagged with its topic code and age
    d.text((RX, y), "NEWS", font=sec_f, fill=30)
    y += 44
    foot = H - PAD - 34
    body_f, code_f, age_f = f(F, 32), f(FB, 21), f(F, 20)
    line_step, gap = 42, 18
    gutter = 76
    text_w = COL - gutter
    first, spare = get_news_mix()
    if not first:
        d.text((RX, y), "News unavailable", font=body_f, fill=110)
    shown = 0
    for code, title, age in first + spare:
        wrapped = wrap_hanging(d, title, body_f, text_w, text_w)
        if y + len(wrapped) * line_step > foot:
            continue          # too long for the space left: try the next one
        d.text((RX, y + 4), code, font=code_f, fill=40)
        d.text((RX, y + 28), age, font=age_f, fill=120)
        for ln in wrapped:
            d.text((RX + gutter, y), ln, font=body_f, fill=0)
            y += line_step
        y += gap
        shown += 1
        if shown >= MAX_NEWS_LANDSCAPE:
            break

    uf = f(F, 24)
    us_ = "Refreshed " + now.strftime("%H:%M")
    d.text((RX + COL - d.textlength(us_, font=uf), H - PAD - 20), us_, font=uf, fill=110)

    return img


def render_portrait(now):
    img = Image.new("L", (WIDTH, HEIGHT), 255)   # 8-bit grayscale, no alpha
    d = ImageDraw.Draw(img)
    pad = int(WIDTH * 0.055)

    # 1. Top Bar: Date + Location
    date_f = font(FONT_BOLD, int(WIDTH * 0.042))
    loc_f = font(FONT, int(WIDTH * 0.025))
    d.text((pad, pad - 8), now.strftime("%A, %d %B"), font=date_f, fill=0)
    loc_w = d.textlength(LOCATION_NAME, font=loc_f)
    d.text((WIDTH - pad - loc_w, pad + 2), LOCATION_NAME, font=loc_f, fill=100)

    # 2. Weather: now (left) + day card (right) + hourly strip with rain chance
    wx = get_weather(hours=FORECAST_HOURS)
    y = pad + int(WIDTH * 0.044)
    y = draw_weather(d, wx, now, y, pad)

    # 3. India Market: NIFTY hero with intraday chart + SENSEX / BANK NIFTY / USD-INR
    d.line((pad, y, WIDTH - pad, y), fill=0, width=3)
    y += 16

    sec_f = font(FONT_BOLD, int(WIDTH * 0.021))
    tag_f = font(FONT_BOLD, int(WIDTH * 0.017))
    status_f = font(FONT_BOLD, int(WIDTH * 0.019))
    label_f = font(FONT, int(WIDTH * 0.026))

    hero_sym, hero_label, hero_prefix = INDIA_HERO
    hero = fetch_quote(hero_sym, intraday=True)

    draw_section_header(d, "MARKETS", "INDIA", pad, y, WIDTH, sec_f, tag_f)
    draw_status(d, market_status(hero), WIDTH - pad, y, status_f)
    y += 40

    # hero: big number on the left, chart on the right
    hero_price_f = font(FONT_BOLD, int(WIDTH * 0.060))
    hero_chg_f = font(FONT_BOLD, int(WIDTH * 0.026))
    left_w = (WIDTH - 2 * pad) * 0.46
    d.text((pad, y), hero_label, font=label_f, fill=95)
    d.text((pad, y + 30), fmt_price(hero["price"] if hero else None, hero_prefix), font=hero_price_f, fill=0)
    chg, up = fmt_change(hero, hero_prefix)
    if chg:
        d.text((pad, y + 30 + int(WIDTH * 0.060) + 14), chg, font=hero_chg_f, fill=0)

    chart_box = (pad + left_w + 10, y + 6, WIDTH - pad, y + 130)
    if hero and hero["closes"]:
        draw_sparkline(d, hero["closes"], hero["prev"], chart_box)
        if hero["prev"]:
            note = f"prev close {fmt_price(hero['prev'], hero_prefix)}"
            nf = font(FONT, int(WIDTH * 0.018))
            d.text((WIDTH - pad - d.textlength(note, font=nf), chart_box[3] + 6), note, font=nf, fill=120)
    y += 172

    india_items = [(lbl, fetch_quote(sym), pre) for sym, lbl, pre in INDIA_MARKET]
    y = draw_quote_cols(
        d, india_items, y, pad, WIDTH,
        label_f,
        font(FONT_BOLD, int(WIDTH * 0.034)),
        font(FONT, int(WIDTH * 0.021)),
    )

    # 4. US Market
    y += 24
    d.line((pad, y, WIDTH - pad, y), fill=190, width=1)
    y += 20

    us_items = [(lbl, fetch_quote(sym), pre) for sym, lbl, pre in US_MARKET]
    draw_section_header(d, "MARKETS", "US", pad, y, WIDTH, sec_f, tag_f)
    draw_status(d, market_status(us_items[0][1]), WIDTH - pad, y, status_f)
    y += 36
    y = draw_quote_cols(
        d, us_items, y, pad, WIDTH,
        label_f,
        font(FONT_BOLD, int(WIDTH * 0.032)),
        font(FONT, int(WIDTH * 0.020)),
    )

    # 5. News Section: one rotating topic, newest first, with age
    y += 22
    d.line((pad, y, WIDTH - pad, y), fill=0, width=3)
    y += 18

    hf = font(FONT, int(WIDTH * 0.028))
    age_f = font(FONT_BOLD, int(WIDTH * 0.020))
    line_step = int(WIDTH * 0.036)
    item_gap = 9
    footer_limit = HEIGHT - pad - 40

    idx, (topic, url) = current_news_topic(now)
    next_topic = NEWS_TOPICS[(idx + 1) % len(NEWS_TOPICS)][0]
    news = get_headlines(url, limit=MAX_HEADLINES)
    draw_news_block(d, topic, next_topic, news, y, pad, WIDTH, sec_f, tag_f,
                    hf, age_f, line_step, item_gap, footer_limit)

    # 6. Footer Timestamp
    d.line((pad, HEIGHT - pad - 34, WIDTH - pad, HEIGHT - pad - 34), fill=220, width=1)
    d.text(
        (pad, HEIGHT - pad - 24),
        "updated " + now.strftime("%H:%M"),
        font=font(FONT, int(WIDTH * 0.025)),
        fill=115,
    )

    return img


def main():
    now = datetime.datetime.now()
    if LAYOUT == "landscape":
        img = render_landscape(now)
        if ROTATE:
            img = img.rotate(ROTATE, expand=True)
    else:
        img = render_portrait(now)
    if img.size != (WIDTH, HEIGHT):
        raise SystemExit(f"image is {img.size}, expected {(WIDTH, HEIGHT)}; check ROTATE")
    tmp = OUT + ".tmp.png"
    img.save(tmp)
    os.replace(tmp, OUT)   # never serve a half-written image
    print("wrote", OUT, img.size, img.mode)


if __name__ == "__main__":
    main()
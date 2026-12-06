"""Minimal, read-from-across-the-room Kindle dashboard (horizontal split).

Top:    weather - now, today's range, rain, AQI, wind + pressure, indoor (TMP117), moon, next hours.
Bottom: a quote (classic_quotes.json + optional extra_quotes.json), new every QUOTE_ROTATE_MIN minutes.
Footer: place name (left), refresh time (right).

Reuses the data fetchers and icons from make_status.py (left unchanged).
Usage:  python make_status_minimal.py [output.png]
        (default output: kindle_auto/status.png, the file pyserver serves)
"""
import datetime
import fcntl
import json
import math
import os
import random
import struct
import sys
import time
import urllib.parse
import urllib.request

from PIL import Image, ImageDraw, ImageFont

import make_status as ms
from make_status import font, deg, WMO_TEXT, draw_weather_icon, _wmo_icon_kind, draw_drop, draw_sun_small

# ---------------- CONFIG ----------------
HOUR_COLS = 6          # forecast columns
HOUR_STEP = 1          # hours between columns (6 x 1 = next 6 hours)
QUOTE_ROTATE_MIN = 15  # a new quote every 15 minutes
NIGHT_THEME = True     # after sunset (until sunrise): a few quiet night touches
QUOTE_MAX_PX = 80      # quote font starts here and shrinks until it fits
QUOTE_MIN_PX = 40
RAIN_MIN = 20          # rain chance (%) below which nothing is shown
PLACE = ms.LOCATION_NAME
OUT = ms.OUT
HERE = os.path.dirname(os.path.abspath(__file__))
BATTERY_FILE = os.path.join(HERE, "kindle_battery.json")   # written by kindle_server.py
BATTERY_MAX_AGE_H = 3                                       # older reports are not shown
BATTERY_LOW = 15
QUOTES_FILES = [os.path.join(HERE, f) for f in ("classic_quotes.json", "extra_quotes.json")]
WAQI_TOKEN_FILE = os.path.join(HERE, "waqi_token.txt")   # free token from aqicn.org/data-platform/token
AQI_MAX_AGE_H = 6      # ignore station readings older than this
# Official CPCB feed on India's open data portal (hourly). Own key: datagov_key.txt or DATAGOV_KEY.
DATAGOV_KEY_FILE = os.path.join(HERE, "datagov_key.txt")
DATAGOV_SAMPLE_KEY = "579b464db66ec23bdd000001cdd3946e44ce4aad7209ff7b23ac571b"   # portal's public demo key
CPCB_RESOURCE = "3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69"
CPCB_CITY = ms.CPCB_CITY   # from make_status / local_config.json
CPCB_MAX_AGE_H = 3     # skip stations whose last hourly update is older than this
CPCB_CACHE = os.path.join(HERE, "cpcb_aqi_cache.json")
CPCB_CACHE_MIN = 20    # the feed updates hourly; don't ask more often than this
INDOOR_I2C = ("/dev/i2c-1", 0x48)   # TMP117 on the Pi header (pins 1/3/5/9); missing -> not shown
# ----------------------------------------

F, FB = ms.FONT, ms.FONT_BOLD
SERIF, SERIF_B = ms.SERIF, ms.SERIF_B


def read_indoor_temp():
    """Room temperature (C) from the TMP117, or None (no sensor, e.g. on the PC).
    One-shot with 8 averages (~125 ms): the sensor sleeps between renders, so no self-heating."""
    try:
        fd = os.open(INDOOR_I2C[0], os.O_RDWR)
        try:
            fcntl.ioctl(fd, 0x0703, INDOOR_I2C[1])       # I2C_SLAVE

            def reg(r):
                os.write(fd, bytes([r]))
                return os.read(fd, 2)

            os.write(fd, b"\x01\x0c\x20")                # config: MOD=11 one-shot, AVG=01 (8x)
            for _ in range(50):                          # Data_Ready (config bit 13), give up after ~0.5 s
                time.sleep(0.01)
                if reg(0x01)[0] & 0x20:
                    break
            else:
                return None
            t = struct.unpack(">h", reg(0x00))[0] * 0.0078125
        finally:
            os.close(fd)
    except OSError:
        return None
    return t if -40 <= t <= 85 else None    # -256 = no conversion yet after power-up


def load_quotes():
    """[(quote, author, book)] from all QUOTES_FILES, in a fixed shuffled order,
    never the same author twice in a row."""
    quotes = []
    for path in QUOTES_FILES:
        try:
            with open(path, encoding="utf-8") as fh:
                quotes += [tuple(q) for q in json.load(fh) if len(q) >= 3 and q[0]]
        except Exception as exc:  # a missing/broken file just drops its quotes
            print("quotes file failed:", path, exc)
    if not quotes:
        return [(t, a, "") for t, a in ms.FALLBACK_QUOTES]
    random.Random(7).shuffle(quotes)
    out = []  # same order, but each quote goes to the latest slot not next to its own author
    for q in quotes:
        a = q[1].lower()
        ok = lambda k: not out or (out[k - 1][1].lower() != a and out[k % len(out)][1].lower() != a)  # wraps
        out.insert(next((k for k in range(len(out), -1, -1) if ok(k)), len(out)), q)
    return out


def current_quote(now):
    """Walks the whole list, one quote per QUOTE_ROTATE_MIN, continuing across days."""
    quotes = load_quotes()
    per_day = 24 * 60 // QUOTE_ROTATE_MIN
    slot = now.date().toordinal() * per_day + (now.hour * 60 + now.minute) // QUOTE_ROTATE_MIN
    return quotes[slot % len(quotes)]


WEATHER_CACHE = os.path.join(HERE, "weather_cache.pkl")
PRESSURE_CACHE = os.path.join(HERE, "pressure_cache.pkl")
STALE_MAX_H = 12       # show the last good weather for up to this long when a fetch fails


def _cache_save(path, value):
    import pickle
    try:
        with open(path + ".tmp", "wb") as fh:
            pickle.dump((datetime.datetime.now(), value), fh)
        os.replace(path + ".tmp", path)
    except OSError:
        pass


def _cache_load(path):
    """(saved_at, value) or (None, None) if missing or older than STALE_MAX_H."""
    import pickle
    try:
        with open(path, "rb") as fh:
            at, value = pickle.load(fh)
        if (datetime.datetime.now() - at).total_seconds() <= STALE_MAX_H * 3600:
            return at, value
    except Exception:
        pass
    return None, None


def get_weather_cached(hours):
    """Live weather; if the fetch fails, the last good result (hours already past are
    dropped from the hourly list). Returns (wx or None, time of the data if stale else None)."""
    wx = ms.get_weather(hours=hours + STALE_MAX_H)
    if wx and wx.get("temp") is not None:
        _cache_save(WEATHER_CACHE, wx)
        return wx, None
    at, wx = _cache_load(WEATHER_CACHE)
    if wx is None:
        return None, None
    gone = int((datetime.datetime.now() - at).total_seconds() // 3600)
    wx = dict(wx, hourly=wx["hourly"][gone:])
    print(f"weather: using cached data from {at:%H:%M}")
    return wx, at


def get_pressure():
    """(sea-level pressure hPa, change over the last 3 h, wind direction in degrees
    the wind comes FROM); missing values are None."""
    url = (f"https://api.open-meteo.com/v1/forecast?latitude={ms.LAT}&longitude={ms.LON}"
           "&current=pressure_msl,wind_direction_10m,dew_point_2m&hourly=pressure_msl&past_hours=3&forecast_hours=1"
           f"&timezone={urllib.parse.quote(ms.TIMEZONE)}")
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            data = json.load(r)
        now_p = data["current"]["pressure_msl"]
        past = [v for v in data.get("hourly", {}).get("pressure_msl", []) if v is not None]
        out = (now_p, (now_p - past[0]) if past else None, data["current"].get("wind_direction_10m"),
               data["current"].get("dew_point_2m"))
        _cache_save(PRESSURE_CACHE, out)
        return out
    except Exception as exc:
        print("pressure fetch failed:", exc)
        _, out = _cache_load(PRESSURE_CACHE)
        out = tuple(out or ())
        return out + (None,) * (4 - len(out))      # older 3-value cache files: no dew point


def compass(deg_from):
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int((deg_from % 360) / 45 + 0.5) % 8]


WIND_GLYPH = "\uf050"                 # Weather Icons: strong-wind
SYNODIC = 29.530588853
NEW_MOON_REF = datetime.datetime(2000, 1, 6, 18, 14, tzinfo=datetime.timezone.utc)
MOON_NAMES = ["New moon", "Waxing crescent", "First quarter", "Waxing gibbous",
              "Full moon", "Waning gibbous", "Last quarter", "Waning crescent"]


def moon_phase():
    """Phase from the mean synodic month (good to well under a day)."""
    now = datetime.datetime.now(datetime.timezone.utc)
    age = ((now - NEW_MOON_REF).total_seconds() / 86400) % SYNODIC
    p = age / SYNODIC                                   # 0 new, 0.5 full
    lit = (1 - math.cos(2 * math.pi * p)) / 2 * 100
    # principal phases (new / quarters / full) only within ~1 day of the exact moment;
    # otherwise crescent / gibbous (equal 1/8 slices called 64% lit "last quarter")
    win = 1.0 / SYNODIC
    exact = {0.0: 0, 0.25: 2, 0.5: 4, 0.75: 6, 1.0: 0}
    name = next((MOON_NAMES[i] for q, i in exact.items() if abs(p - q) <= win), None) or \
        MOON_NAMES[1 if p < 0.25 else 3 if p < 0.5 else 5 if p < 0.75 else 7]
    if p < 0.5:
        next_name, days = "FULL MOON", (0.5 - p) * SYNODIC
    else:
        next_name, days = "NEW MOON", (1 - p) * SYNODIC
    next_date = (now + datetime.timedelta(days=days)).astimezone().date()
    return dict(p=p, lit=lit, name=name, glyph=chr(0xF095 + int(p * 28 + 0.5) % 28),
                next_name=next_name, next_date=next_date)


def draw_moon(img, cx, cy, r, p, ss=4, shadow=165):
    """Almanac-style moon: lit part white (paper), shadow grey, thin black outline.
    New moon = grey disc, full moon = white circle. Drawn 4x oversize for smooth edges.
    p: 0 new, 0.5 full."""
    R = r * ss
    size = 2 * R + 4 * ss
    m = Image.new("L", (size, size), 255)
    md = ImageDraw.Draw(m)
    c = size / 2
    md.ellipse((c - R, c - R, c + R, c + R), fill=shadow)
    k = math.cos(2 * math.pi * p)
    for row in range(-R, R + 1):
        w = math.sqrt(max(0, R * R - row * row))
        x0, x1 = (w * k, w) if p < 0.5 else (-w, -w * k)   # waxing lit right, waning left
        if x1 > x0:
            md.line((c + x0, c + row, c + x1, c + row), fill=255)
    md.ellipse((c - R, c - R, c + R, c + R), outline=0, width=2 * ss)
    m = m.resize((size // ss, size // ss), Image.LANCZOS)
    img.paste(m, (int(cx - m.width / 2), int(cy - m.height / 2)))


def glyph(d, cx, cy, size, ch):
    """A Weather Icons glyph centred (by its ink) on (cx, cy)."""
    fnt = ImageFont.truetype(ms.WEATHER_ICON_FONT, size)
    x0, y0, x1, y1 = d.textbbox((0, 0), ch, font=fnt)
    d.text((cx - (x0 + x1) / 2, cy - (y0 + y1) / 2), ch, font=fnt, fill=0)


def centered(d, cx, y, text, fnt, fill=0):
    d.text((cx - d.textlength(text, font=fnt) / 2, y), text, font=fnt, fill=fill)


def india_aqi_word(a):
    return ("Good" if a <= 50 else "Satisfactory" if a <= 100 else "Moderate" if a <= 200
            else "Poor" if a <= 300 else "Very poor" if a <= 400 else "Severe")


def _cpcb_records():
    """All of the city's rows from the CPCB feed (one row per station x pollutant),
    cached for CPCB_CACHE_MIN minutes."""
    try:
        c = json.load(open(CPCB_CACHE))
        if datetime.datetime.now().timestamp() - c["at"] < CPCB_CACHE_MIN * 60:
            return c["records"]
    except Exception:
        pass
    key = os.environ.get("DATAGOV_KEY")
    if not key and os.path.exists(DATAGOV_KEY_FILE):
        key = open(DATAGOV_KEY_FILE).read().strip()
    key = key or DATAGOV_SAMPLE_KEY
    recs, offset = [], 0
    while True:                                  # the demo key returns 10 rows per call, so page
        q = urllib.parse.urlencode({"api-key": key, "format": "json", "limit": 100,
                                    "offset": offset, "filters[city]": CPCB_CITY})
        req = urllib.request.Request(f"https://api.data.gov.in/resource/{CPCB_RESOURCE}?{q}",
                                     headers={"User-Agent": "kindle-dash/1.0"})   # default Python UA is stalled
        with urllib.request.urlopen(req, timeout=20) as r:
            j = json.load(r)
        page = j.get("records", [])
        recs += page
        offset += len(page)
        if not page or offset >= int(j.get("total", 0)) or offset > 2000:
            break
    try:
        json.dump({"at": datetime.datetime.now().timestamp(), "records": recs}, open(CPCB_CACHE, "w"))
    except OSError:
        pass
    return recs


def get_cpcb_aqi():
    """India's official AQI (CPCB) from the nearest station with a fresh hourly update.
    The feed's per-pollutant values are sub-indices (24 h basis); the AQI is the highest
    of them, counted only when PM2.5 or PM10 is among at least three pollutants (CPCB rule).
    Returns (aqi, station_name, main_pollutant, {pollutant: score}, reading_time) or Nones."""
    try:
        recs = _cpcb_records()
    except Exception as exc:
        print("cpcb fetch failed:", exc)
        try:                                     # portal hiccup: reuse the last rows we got
            recs = json.load(open(CPCB_CACHE))["records"]
        except Exception:
            return None, None, None, {}, None
    st = {}
    for r in recs:
        s = st.setdefault(r["station"], {"sub": {}})
        s["t"], s["lat"], s["lon"] = r.get("last_update"), r.get("latitude"), r.get("longitude")
        try:
            s["sub"][r["pollutant_id"]] = float(r["avg_value"])
        except (TypeError, ValueError):
            pass                                 # "NA"
    # first choice: nearest station reporting BOTH PM2.5 and PM10 (a missing PM value makes
    # the AQI read too low); otherwise nearest with either one (CPCB's own minimum rule)
    for need_both in (True, False):
        best = None
        for name, s in st.items():
            try:
                t = datetime.datetime.strptime(s["t"], "%d-%m-%Y %H:%M:%S")
                lat, lon = float(s["lat"]), float(s["lon"])
            except (TypeError, ValueError):
                continue
            if (datetime.datetime.now() - t).total_seconds() > CPCB_MAX_AGE_H * 3600:
                continue
            sub = s["sub"]
            pm = {"PM2.5", "PM10"} & sub.keys()
            if len(sub) < 3 or not pm or (need_both and len(pm) < 2):
                continue
            km = 6371 * math.hypot(math.radians(lat - ms.LAT),
                                   math.radians(lon - ms.LON) * math.cos(math.radians(ms.LAT)))
            if best is None or km < best[0]:
                top = max(sub, key=sub.get)      # pollutant setting the AQI
                best = (km, sub[top], name.split(",")[0].replace("_", " ").strip(), top, sub, t)
        if best:
            return best[1:]
    return None, None, None, {}, None


def get_station_aqi():
    """US-scale AQI from the nearest real monitoring station (WAQI / aqicn.org).
    Returns (aqi, station_name, main_pollutant) or Nones when there is no token,
    no data, or the station's reading is stale."""
    token = os.environ.get("WAQI_TOKEN")
    if not token and os.path.exists(WAQI_TOKEN_FILE):
        token = open(WAQI_TOKEN_FILE).read().strip()
    if not token:
        return None, None, None, {}, None
    url = f"https://api.waqi.info/feed/geo:{ms.LAT};{ms.LON}/?token={urllib.parse.quote(token)}"
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            j = json.load(r)
        if j.get("status") != "ok":
            return None, None, None, {}, None
        data = j["data"]
        aqi = float(data["aqi"])
        t = datetime.datetime.fromisoformat(data["time"]["iso"])
        if (datetime.datetime.now(t.tzinfo) - t).total_seconds() > AQI_MAX_AGE_H * 3600:
            return None, None, None, {}, None
        name = data.get("city", {}).get("name", "").split(",")[0].strip()
        try:                                     # WAQI sometimes answers with a far-away city
            la, lo = (float(v) for v in data["city"]["geo"])
            km = 6371 * math.hypot(math.radians(la - ms.LAT),
                                   math.radians(lo - ms.LON) * math.cos(math.radians(ms.LAT)))
        except Exception:
            km = 999
        if km > 25:
            print(f"waqi: nearest station {name!r} is {km:.0f} km away, ignored")
            return None, None, None, {}, None
        iaqi = data.get("iaqi", {})
        sub = {k: iaqi[w]["v"] for k, w in (("PM2.5", "pm25"), ("PM10", "pm10")) if w in iaqi}
        return aqi, name, data.get("dominentpol"), sub, t.astimezone().replace(tzinfo=None)
    except Exception:
        return None, None, None, {}, None


def _cloud_tile(size):
    """Cloud glyph plus a mask of its filled silhouette, so it can hide what is behind it."""
    from PIL import ImageChops
    px = int(size * 0.62)
    fnt = ImageFont.truetype(ms.WEATHER_ICON_FONT, px)
    ch = ms.WEATHER_GLYPHS["cloudy"]
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    x0, y0, x1, y1 = probe.textbbox((0, 0), ch, font=fnt)
    g = Image.new("L", (x1 - x0 + 8, y1 - y0 + 8), 255)
    ImageDraw.Draw(g).text((4 - x0, 4 - y0), ch, font=fnt, fill=0)
    sil = g.point(lambda v: 0 if v < 160 else 255)
    ImageDraw.floodfill(sil, (0, 0), 128)
    mask = sil.point(lambda v: 0 if v == 128 else 255)
    return g, mask


def draw_moon_line(img, cx, cy, r, p, lw, ss=4):
    """Line-drawn moon in tonight's phase: just the outline of the lit shape
    (limb arc + terminator curve), white inside, matching the line icons.
    p: 0 new, 0.5 full."""
    from PIL import ImageChops
    R, W_ = r * ss, lw * ss
    size = 2 * R + 2 * W_ + 4
    L = Image.new("L", (size, size), 255)
    ld = ImageDraw.Draw(L)
    c = size / 2
    lit = (1 - math.cos(2 * math.pi * p)) / 2
    if lit < 0.03:                      # new moon: light grey disc so the icon never vanishes
        ld.ellipse((c - R, c - R, c + R, c + R), fill=215)
    ld.ellipse((c - R, c - R, c + R, c + R), outline=175, width=max(ss, W_ // 3))   # faint dark limb
    if lit > 0.97:                      # full moon: a touch heavier so it reads apart from the faint ring
        W_ = int(W_ * 1.25)
    if lit >= 0.03:
        from PIL import ImageFilter
        mask = Image.new("L", (size, size), 0)
        md = ImageDraw.Draw(mask)
        if lit > 0.97:
            md.ellipse((c - R, c - R, c + R, c + R), fill=255)
        else:
            k = math.cos(2 * math.pi * p)
            side = 1 if p < 0.5 else -1         # waxing lit on the right, waning on the left
            n = 240
            th = [-math.pi / 2 + math.pi * i / n for i in range(n + 1)]
            limb = [(c + side * R * math.cos(t), c + R * math.sin(t)) for t in th]
            term = [(c + side * k * R * math.cos(t), c + R * math.sin(t)) for t in reversed(th)]
            md.polygon(limb + term, fill=255)
        # stroke = shape minus the shape shrunk by the line width (clean, even outline)
        inner = mask.filter(ImageFilter.GaussianBlur(W_ / 2)).point(lambda v: 255 if v >= 250 else 0)
        ring = ImageChops.subtract(mask, inner)
        L.paste(255, (0, 0), mask)
        L.paste(0, (0, 0), ring)
    L = L.resize((size // ss, size // ss), Image.LANCZOS)
    x, y = int(cx - L.width / 2), int(cy - L.height / 2)
    img.paste(ImageChops.darker(img.crop((x, y, x + L.width, y + L.height)), L), (x, y))


def wx_icon(img, d, cx, cy, size, kind, mp):
    """Weather icon; at night the moon is drawn in tonight's real phase."""
    from PIL import ImageChops
    if kind == "clear_night":
        draw_moon_line(img, cx, cy, int(size * 0.33), mp["p"], max(2, round(size * 0.045)))
    elif kind == "partly_cloudy_night":
        draw_moon_line(img, cx + size * 0.16, cy - size * 0.17, int(size * 0.24), mp["p"],
                       max(2, round(size * 0.04)))
        g, mask = _cloud_tile(size)
        x, y = int(cx - size * 0.06 - g.width / 2), int(cy + size * 0.10 - g.height / 2)
        img.paste(255, (x, y), mask)
        img.paste(ImageChops.darker(img.crop((x, y, x + g.width, y + g.height)), g), (x, y))
    else:
        draw_weather_icon(d, cx, cy, size, kind)



def render_minimal(now):
    W, H = ms.HEIGHT, ms.WIDTH          # drawn landscape, rotated later
    PAD = 44
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)

    wx, stale_at = get_weather_cached(HOUR_COLS * HOUR_STEP)
    wx = wx or dict(temp=None, feels=None, humidity=None, wind=None, code=None, is_day=1,
                    hourly=[], days=[], aqi=None)
    _d0 = ms.days_from_today(wx["days"], now)
    night = NIGHT_THEME and is_night(_d0[0] if _d0 else None, now)

    # ================= TOP: weather =================
    # --- left block: date, big temperature + icon, condition, feels
    # night touch: "Saturday night · 28 Nov" instead of "Saturday, 28 Nov"
    hf = font(FB, 44)
    head = now.strftime("%a, %d %b")    # short day name, day and night
    d.text((PAD, PAD - 10), head, font=hf, fill=0)

    tf = font(FB, 170)
    ts = deg(wx["temp"])
    d.text((PAD - 6, 76), ts, font=tf, fill=0)
    tw = d.textlength(ts, font=tf)
    mp = moon_phase()
    if wx["code"] is not None:
        wx_icon(img, d, PAD + tw + 95, 175, 180, _wmo_icon_kind(wx["code"], wx["is_day"]), mp)
    if night:                           # night touch: a few small stars around the weather icon
        for sx, sy, sr_ in ((PAD + tw + 200, 96, 9), (PAD + tw + 212, 232, 6), (PAD + tw + 16, 268, 5),
                            (PAD + tw + 175, 270, 7), (PAD + tw + 22, 104, 6)):
            draw_star(d, sx, sy, sr_)

    cond = WMO_TEXT.get(wx["code"], "") if wx["code"] is not None else "Weather unavailable"
    d.text((PAD, 276), cond, font=font(FB, 46), fill=0)
    vf, uf = font(F, 48), font(F, 30)                 # same sizes as the grid values / units
    days = ms.days_from_today(wx["days"], now)
    day = days[0] if days else None
    # one line: humidity (RH) then today's min / max
    x, ly = PAD, 352
    if wx["humidity"] is not None:
        hs = f"{wx['humidity']:.0f}%"
        d.text((x, ly), hs, font=vf, fill=0)
        x += d.textlength(hs, font=vf) + 8
        d.text((x, ly + 14), "RH", font=uf, fill=60)
        x += d.textlength("RH", font=uf) + 40
    if day:
        d.text((x, ly), f"\u2193{deg(day['tmin'])}  \u2191{deg(day['tmax'])}", font=vf, fill=0)

    # --- right block: 2 columns x 3 rows of labelled values (no sun/moon arch)
    #   AQI (+ PM2.5 / PM10)  | wind (+ pressure)
    #   indoor (TMP117)       | moon phase
    #   feels like            | tomorrow (dotted box)
    RX0 = 640
    half = RX0 + 416                    # second column
    sf, lab, unit_f = font(F, 48), font(F, 28), font(F, 30)   # regular weight values
    R = [36, 190, 340]                  # label y of each row
    VAL = 32                            # value offset below its label

    def label(x, y, text):
        d.text((x, y), text, font=lab, fill=110)

    pres, trend, wdir, dew = get_pressure()

    # row 1 left: AQI, with PM2.5 / PM10 underneath
    y = R[0]
    # official CPCB station (India scale) -> WAQI station (US scale) -> model (US scale)
    aqi, station, pol, subs, aqi_t = get_cpcb_aqi()
    aqi_word = india_aqi_word
    if aqi is None:
        aqi, station, pol, subs, aqi_t = get_station_aqi()
        aqi_word = ms.aqi_word
    if aqi is None:
        aqi, station, pol, subs, aqi_t = wx.get("aqi"), "model", None, {}, None
    lt = "AQI" + (f"  \u00b7  {station.upper()}" if station else "")
    if aqi_t is not None:               # old reading: say how old (stations often report late)
        age_h = int((now - aqi_t).total_seconds() // 3600)
        if age_h >= 2:
            lt += f"  \u00b7  {age_h}h ago"
    while d.textlength(lt, font=lab) > half - RX0 - 20:
        lt = lt[:-2] + "\u2026"
    label(RX0, y, lt)
    if aqi is not None:
        a = f"{aqi:.0f} {aqi_word(aqi)}"
        for px in range(48, 30, -2):            # shrink the value until it fits the column
            af_ = font(F, px)
            if d.textlength(a, font=af_) <= half - RX0 - 20:
                break
        d.text((RX0, y + VAL + (48 - px) * 0.8), a, font=af_, fill=0)
    else:
        d.text((RX0, y + VAL), "--", font=sf, fill=110)
    py = y + VAL + 62
    pf, pu = font(F, 38), font(F, 26)
    x = RX0
    for k in ("PM2.5", "PM10"):
        v = subs.get(k)
        vs = f"{v:.0f}" if v is not None else "--"
        d.text((x, py), vs, font=pf, fill=30 if v is not None else 110)
        x += d.textlength(vs, font=pf) + 7
        d.text((x, py + 10), k, font=pu, fill=90)
        x += d.textlength(k, font=pu) + 30

    # row 2 right: moon phase (label: phase + % lit; value: days to next new / full moon)
    y = R[1]
    ml = f"{mp['name'].upper()}  \u00b7  {mp['lit']:.0f}%"
    if d.textlength(ml, font=lab) > W - PAD - half:
        ml = f"{mp['name'].upper()} \u00b7 {mp['lit']:.0f}%"
    label(half, y, ml)
    draw_moon(img, half + 22, y + VAL + 29, 21, mp["p"])
    nx = "full" if mp["next_name"] == "FULL MOON" else "new"
    days_to = (mp["next_date"] - now.date()).days
    big, small = (("Today", f"{nx} moon") if days_to <= 0 else
                  (f"{days_to}", f"day to {nx}" if days_to == 1 else f"days to {nx}"))
    d.text((half + 58, y + VAL), big, font=sf, fill=0)
    sx = half + 58 + d.textlength(big, font=sf) + 10
    # tiny almanac marker for the coming event: filled = new, open = full
    _, by0, _, by1 = d.textbbox((0, y + VAL + 14), "days", font=unit_f)
    mr, my = 8, (by0 + by1) / 2 + 1
    d.ellipse((sx, my - mr, sx + 2 * mr, my + mr), fill=(None if nx == "full" else 60),
              outline=60, width=2)
    d.text((sx + 2 * mr + 8, y + VAL + 14), small, font=unit_f, fill=60)

    # row 3 left: feels like, plus today's max UV while the sun is up
    y = R[2]
    show_uv = bool(day and day["uv"] is not None and day["sunrise"] and day["sunset"]) and \
        datetime.datetime.fromisoformat(day["sunrise"]) <= now < datetime.datetime.fromisoformat(day["sunset"])
    label(RX0, y, "FEELS LIKE")
    fs_ = deg(wx["feels"]) if wx["feels"] is not None else "--"
    d.text((RX0, y + VAL), fs_, font=sf, fill=0 if wx["feels"] is not None else 110)
    # by day: today's max UV; at night: dew point (how muggy the night feels)
    extra = (("UV", f"{day['uv']:.0f}") if show_uv else
             ("DEW", deg(dew)) if night and dew is not None else None)
    if extra:
        ux = RX0 + d.textlength(fs_, font=sf) + 34
        d.text((ux, y + VAL + 14), extra[0], font=unit_f, fill=60)
        d.text((ux + d.textlength(extra[0], font=unit_f) + 10, y + VAL), extra[1], font=sf, fill=0)

    # row 1 right: wind, with sea-level pressure + 3-hour trend underneath
    y = R[0]
    label(half, y, "WIND  \u00b7  PRESSURE")
    glyph(d, half + 22, y + VAL + 30, 44, WIND_GLYPH)
    if wx["wind"] is not None:
        ws = f"{wx['wind']:.0f}"
        d.text((half + 58, y + VAL), ws, font=sf, fill=0)
        unit = "km/h" + (f"  {compass(wdir)}" if wdir is not None else "")
        d.text((half + 58 + d.textlength(ws, font=sf) + 10, y + VAL + 14), unit, font=unit_f, fill=60)
    else:
        d.text((half + 58, y + VAL), "--", font=sf, fill=110)
    py = y + VAL + 58
    pf, pu = font(F, 38), font(F, 26)            # same look as the PM line under AQI
    if pres is not None:
        ps = f"{pres:.0f}"
        d.text((half, py), ps, font=pf, fill=30)
        ux = half + d.textlength(ps, font=pf) + 7
        d.text((ux, py + 10), "hPa", font=pu, fill=90)
        if trend is not None:
            arrow = "\u2197" if trend >= 1 else "\u2198" if trend <= -1 else "\u2192"
            d.text((ux + d.textlength("hPa", font=pu) + 12, py), arrow, font=pf, fill=30)
    else:
        d.text((half, py), "-- hPa", font=pf, fill=110)

    # row 2 left: indoor temperature from the TMP117 on the Pi header
    y = R[1]
    label(RX0, y, "INDOOR")
    indoor = read_indoor_temp()
    d.text((RX0, y + VAL - 4), f"{indoor:.1f}\u00b0" if indoor is not None else "--",
           font=font(F, 64), fill=0 if indoor is not None else 110)

    # row 3 right: tomorrow's forecast, framed by a dotted rectangle
    y = R[2]
    bx0, by0, bx1, by1 = half - 16, y - 12, W - PAD, y + VAL + 62
    step = 9
    for xx in range(int(bx0), int(bx1) + 1, step):
        for yy in (by0, by1):
            d.ellipse((xx - 1.5, yy - 1.5, xx + 1.5, yy + 1.5), fill=110)
    for yy in range(int(by0) + step, int(by1), step):
        for xx in (bx0, bx1):
            d.ellipse((xx - 1.5, yy - 1.5, xx + 1.5, yy + 1.5), fill=110)
    label(half, y, "TOMORROW")
    if len(days) > 1 and (days[1].get("rain_pct") or 0) >= 40:
        # rain chance + amount, slightly smaller so it stays inside the dotted box
        mm = days[1].get("rain_mm") or 0
        amt = f"{mm:.0f} mm" if mm >= 1 else "<1 mm"
        rf = font(F, 24)
        rt = f"{days[1]['rain_pct']:.0f}% \u00b7 {amt}"
        _, ly0, _, ly1 = d.textbbox((0, y), "T", font=lab)
        _, ry0, _, ry1 = d.textbbox((0, y), "T", font=rf)
        d.text((bx1 - 14 - d.textlength(rt, font=rf), y + (ly1 - ry1)), rt, font=rf, fill=110)
    tm = days[1] if len(days) > 1 else None
    if tm:
        draw_weather_icon(d, half + 26, y + VAL + 29, 62, _wmo_icon_kind(tm["code"], 1))
        d.text((half + 66, y + VAL), f"\u2193{deg(tm['tmin'])} \u2191{deg(tm['tmax'])}", font=sf, fill=0)
    else:
        d.text((half, y + VAL), "--", font=sf, fill=110)

    # --- next hours across the full width
    y = 454
    hrs = wx["hourly"][HOUR_STEP - 1::HOUR_STEP][:HOUR_COLS]
    rainy = any((h["rain"] or 0) >= RAIN_MIN for h in hrs)
    if hrs:
        cw = (W - 2 * PAD) / len(hrs)
        timef, tempf, rainf = font(F, 34), font(FB, 52), font(FB, 30)
        for i, hr in enumerate(hrs):
            cx = PAD + cw * i + cw / 2
            pct_ = max(0, min(100, hr["rain"] or 0))
            if pct_ >= RAIN_MIN:                # rainy hour: grey tile behind it
                g_ = 235 if pct_ < 50 else 205
                d.rounded_rectangle((cx - cw / 2 + 6, y - 8, cx + cw / 2 - 6, y + 168), 14, fill=g_)
            centered(d, cx, y, hr["label"], timef, fill=50)
            # icon and temperature side by side
            tstr = deg(hr["temp"])
            tws = d.textlength(tstr, font=tempf)
            gx = cx - (84 + 12 + tws) / 2
            wx_icon(img, d, gx + 42, y + 80, 90, hr["kind"], mp)
            d.text((gx + 96, y + 50), tstr, font=tempf, fill=0)
            if pct_ >= RAIN_MIN:
                centered(d, cx, y + 126, f"{pct_:.0f}% rain", font(FB if pct_ >= 50 else F, 30), fill=0)
    else:
        d.text((PAD, y), "forecast unavailable", font=font(F, 36), fill=110)

    # ================= BOTTOM: quote =================
    SPLIT = 644 if rainy else 592       # no rain row: move the divider up, more room for the quote
    if night:                           # night touch: a softer dotted divider
        for xx in range(PAD, W - PAD + 1, 12):
            d.ellipse((xx - 2.5, SPLIT - 2.5, xx + 2.5, SPLIT + 2.5), fill=60)
    else:
        d.line((PAD, SPLIT, W - PAD, SPLIT), fill=0, width=3)
    text, author, book = current_quote(now)
    af = font(SERIF, 36)
    a = "— " + author + (f", {book}" if book else "")
    top, bottom = SPLIT + 30, H - PAD - 90       # leave room for the author line
    qx = PAD + 88                                 # indent for the quote mark
    qw = W - PAD - qx
    for px in range(QUOTE_MAX_PX, QUOTE_MIN_PX - 1, -4):
        qf = font(SERIF_B, px)
        lines = ms.wrap_hanging(d, text, qf, qw, qw)
        step = int(px * 1.25)
        if len(lines) * step <= bottom - top:
            break
    qy = top + (bottom - top - len(lines) * step) / 2

    mark_f = font(SERIF_B, 150)
    mb = d.textbbox((0, 0), "“", font=mark_f)
    d.text((PAD - mb[0], qy + 4 - mb[1]), "“", font=mark_f, fill=190)
    for ln in lines:
        d.text((qx, qy), ln, font=qf, fill=0)
        qy += step
    d.text((W - PAD - d.textlength(a, font=af), qy + 14), a, font=af, fill=60)

    # ================= footer =================
    ff = font(F, 26)
    fy = H - PAD - 22
    d.text((PAD, fy), PLACE, font=ff, fill=120)
    stamp = now.strftime("%H:%M")
    if night:                           # night touch: when the sun comes back
        nd_ = ms.days_from_today(wx["days"], now + datetime.timedelta(hours=12))
        if nd_ and nd_[0].get("sunrise"):
            stamp = f"sunrise {nd_[0]['sunrise'][-5:]}  \u00b7  {stamp}"
    elif day and day.get("sunset"):     # by day: when it gets dark
        stamp = f"sunset {day['sunset'][-5:]}  \u00b7  {stamp}"
    if stale_at:                        # weather fetch failed: say how old the shown weather is
        stamp = f"weather from {stale_at:%H:%M}  \u00b7  {stamp}"
    d.text((W - PAD - d.textlength(stamp, font=ff), fy), stamp, font=ff, fill=150)
    draw_kindle_battery(d, W / 2, fy, ff)
    return img


def read_kindle_battery():
    """Last battery report from the Kindle, or None if missing / too old."""
    try:
        with open(BATTERY_FILE) as f:
            rec = json.load(f)
        age_h = (datetime.datetime.now().timestamp() - rec["t"]) / 3600
        if 0 <= age_h <= BATTERY_MAX_AGE_H and 0 <= int(rec["batt"]) <= 100:
            return rec
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def draw_kindle_battery(d, cx, fy, ff):
    """Small battery outline + percent, centred at cx on the footer line."""
    rec = read_kindle_battery()
    if not rec:
        return
    pct, chg = int(rec["batt"]), bool(rec.get("chg"))
    low = pct < BATTERY_LOW and not chg
    col = 0 if low else 150
    k = 1.5 if low else 1.0             # low battery: 1.5x, black, with the word "low"
    if low:
        ff = font(FB, round(ff.size * k))
        fy -= round(ff.size * (k - 1) / k * 0.6)    # keep the larger text on the footer line
    txt = f"{pct}%  low" if low else f"{pct}%"
    _, ty0, _, ty1 = d.textbbox((0, fy), "0", font=ff)
    bh, bw, nub, gap = 18 * k, 36 * k, 4 * k, 10 * k
    tw = d.textlength(txt, font=ff)
    x0 = cx - (bw + nub + gap + tw + ((bh / 2 + 3) * 1.25 + gap * 1.2 + 2 if chg else 0)) / 2
    my = (ty0 + ty1) / 2
    y0, y1 = my - bh / 2, my + bh / 2
    lw, pad_ = round(2 * k), round(4 * k)
    d.rounded_rectangle((x0, y0, x0 + bw, y1), round(3 * k), outline=col, width=lw)
    d.rectangle((x0 + bw, my - 4 * k, x0 + bw + nub, my + 4 * k), fill=col)
    inner = (bw - 2 * pad_) * max(pct, 4) / 100
    d.rectangle((x0 + pad_, y0 + pad_, x0 + pad_ + inner, y1 - pad_), fill=col)
    tx = x0 + bw + nub + gap
    if chg:                             # charging: solid bolt between the battery and the percent
        bx, s_ = tx + 2, bh / 2 + 3
        d.polygon([(bx + s_ * 0.95, my - s_), (bx, my + s_ * 0.2), (bx + s_ * 0.55, my + s_ * 0.2),
                   (bx + s_ * 0.3, my + s_), (bx + s_ * 1.25, my - s_ * 0.2), (bx + s_ * 0.7, my - s_ * 0.2)],
                  fill=col)
        tx += s_ * 1.25 + gap * 1.2
    d.text((tx, fy), txt, font=ff, fill=col)


def draw_star(d, cx, cy, r):
    """Small four-pointed sparkle."""
    k = r * 0.28
    d.polygon([(cx, cy - r), (cx + k, cy - k), (cx + r, cy), (cx + k, cy + k),
               (cx, cy + r), (cx - k, cy + k), (cx - r, cy), (cx - k, cy - k)], fill=0)


def is_night(day, now):
    """True between today's sunset and sunrise (falls back to 18:00-06:00 without data)."""
    try:
        sr = datetime.datetime.fromisoformat(day["sunrise"])
        ss_ = datetime.datetime.fromisoformat(day["sunset"])
        return not (sr <= now < ss_)
    except Exception:
        return not (6 <= now.hour < 18)


def main():
    now = datetime.datetime.now()
    out = sys.argv[1] if len(sys.argv) > 1 else OUT
    img = render_minimal(now)
    if ms.ROTATE:
        img = img.rotate(ms.ROTATE, expand=True)
    if img.size != (ms.WIDTH, ms.HEIGHT):
        raise SystemExit(f"image is {img.size}, expected {(ms.WIDTH, ms.HEIGHT)}")
    tmp = out + ".tmp.png"
    img.save(tmp)
    os.replace(tmp, out)
    print("wrote", out, img.size, img.mode)


if __name__ == "__main__":
    main()

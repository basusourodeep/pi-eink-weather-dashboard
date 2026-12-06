# Kindle dashboard (Raspberry Pi renderer)

![Dashboard on the e-reader](docs/screenshot.png)

*Sample render with the default location (New Delhi); indoor temperature and battery are sample values.*

A Raspberry Pi renders a grayscale `status.png` for a jailbroken Kindle that
fetches it on a schedule (kindle-dash style). Landscape layout:

- **Weather** (Open-Meteo): now, today's range, next hours, tomorrow, feels like, UV / dew point
- **Air quality**: India's official CPCB feed (data.gov.in), then WAQI, then the Open-Meteo model
- **Wind, pressure trend, moon phase**
- **Indoor temperature** from a TI TMP117 on the Pi's I2C header (optional)
- **Popular quotes from classic books**, a new one every 15 minutes: 167 quotes from 91 books
  by Shakespeare, Austen, Dickens, Tolstoy, Wilde, Marcus Aurelius, Steinbeck and more
  (`classic_quotes.json`), never the same author twice in a row
- **Kindle battery level** in the footer

## Setup

1. Python 3 with Pillow: `pip install pillow`
2. Copy `local_config.example.json` to `local_config.json` and set your place,
   coordinates, timezone and CPCB city. This file is git-ignored.
3. Optional tokens, each in its own git-ignored file:
   - `waqi_token.txt`: free token from https://aqicn.org/data-platform/token
   - `datagov_key.txt`: your data.gov.in key (a public demo key is used otherwise)
4. Optional quotes from Goodreads: `python3 fetch_goodreads_quotes.py` writes
   `goodreads_quotes.json` (not included in this repo).
5. Render: `python3 make_status_minimal.py [out.png]` (default: `kindle_auto/status.png`)
6. Serve it: `python3 kindle_server.py` (port 8000; also records the Kindle's battery
   from `status.png?batt=NN&chg=0|1`). `deploy/pyserver-override.conf` is a systemd
   drop-in example; replace `YOUR_USER`.
7. Cron the render, e.g. `*/10 * * * * cd ~/python_codes && python3 make_status_minimal.py`

## Kindle side

`kindle/` holds the scripts that run on the Kindle, modified from
[kindle-dash](https://github.com/pascalw/kindle-dash) (MIT, see `kindle/LICENSE-kindle-dash`):
suspend between scheduled refreshes, front light off, Wi-Fi off between fetches, power-key
watch, and the battery level sent to the Pi with each fetch.

1. Install kindle-dash on a jailbroken Kindle as its README describes; its release also
   provides the `next-wakeup` and `xh` binaries, which are not included here.
2. Copy these scripts over its `dashboard/` folder.
3. In `local/env.sh` and `local/fetch-dashboard.sh`, replace `YOUR_PI_IP` with your Pi's address.
   The refresh schedule is `REFRESH_SCHEDULE` in `local/env.sh`.

## Indoor sensor (TMP117)

V+ to pin 1 (3.3 V), SDA to pin 3, SCL to pin 5, GND to pin 9; address 0x48.
Read in one-shot mode with 8x averaging; the cell shows `--` without a sensor.

## License

MIT (see `LICENSE`). Weather Icons font: SIL OFL 1.1 (see `fonts/OFL.txt`).

---

*Not affiliated with or endorsed by Amazon or Texas Instruments. Kindle is a trademark of
Amazon.com, Inc.; TMP117 is a product of Texas Instruments.*

import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import feedparser
import requests
import yfinance as yf
from google import genai
from groq import Groq


# ============================================================
# CONFIGURATION
# ============================================================

BOT_TOKEN = os.getenv("BOT_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
GEMINI_API_KEYS = [
    os.getenv("GEMINI_API_KEY_1"),
    os.getenv("GEMINI_API_KEY_2"),
    os.getenv("GEMINI_API_KEY_3"),
]
GEMINI_API_KEYS = [key.strip() for key in GEMINI_API_KEYS if key and key.strip()]

GROQ_API_KEY = os.getenv("GROQ_API_KEY")

# Groq production fallback models.
GROQ_MODELS = [
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
]

CONTENT_TYPE = os.getenv("CONTENT_TYPE", "video").lower().strip()
SCRIPT_TIMEZONE = ZoneInfo("Asia/Kolkata")

# Gemini model
GEMINI_MODELS = [
    "gemini-3.6-flash",
    "gemini-3.1-pro-preview",
]

# Retry configuration
# MAX_GEMINI_RETRIES = 4
# RETRY_DELAYS = [30, 60, 120, 240]

# Output folders
POSTS_DIR = "posts"

os.makedirs(POSTS_DIR, exist_ok=True)


# ============================================================
# BASIC HELPERS
# ============================================================

def clean_text(text):
    """Clean basic whitespace."""
    if not text:
        return ""

    return " ".join(str(text).split())


def escape_html(text):
    """Escape HTML-sensitive characters."""
    if text is None:
        return ""

    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


# ============================================================
# MARKET DATA
# ============================================================

def summarize_weekly_closes(history):
    """Return recent closes and the percentage move across the available week."""
    closes = history["Close"].dropna()
    if closes.empty:
        return {"weekly_change_percent": None, "daily_closes": []}

    first_close = float(closes.iloc[0])
    latest_close = float(closes.iloc[-1])
    weekly_change = (
        ((latest_close - first_close) / first_close) * 100
        if first_close
        else None
    )
    return {
        "weekly_change_percent": (
            round(weekly_change, 2)
            if weekly_change is not None
            else None
        ),
        "daily_closes": [
            {
                "date": index.strftime("%Y-%m-%d"),
                "close": round(float(value), 2),
            }
            for index, value in closes.items()
        ],
    }


def get_market_data():
    print("Fetching market data...")

    market_data = {
        "nifty": None,
        "sensex": None,
    }

    try:
        print("Fetching Nifty data...")

        nifty = yf.Ticker("^NSEI")
        nifty_history = nifty.history(period="7d", interval="1d")

        if nifty_history.empty:
            raise RuntimeError("No Nifty data returned.")

        nifty_close = float(nifty_history["Close"].iloc[-1])
        market_data["nifty"] = nifty_close
        market_data["nifty_week"] = summarize_weekly_closes(nifty_history)

        print(f"Nifty Close: {nifty_close}")

    except Exception as e:
        print(f"⚠️ Nifty error: {e}")

    try:
        print("Fetching Sensex data...")

        sensex = yf.Ticker("^BSESN")
        sensex_history = sensex.history(period="7d", interval="1d")

        if sensex_history.empty:
            raise RuntimeError("No Sensex data returned.")

        sensex_close = float(sensex_history["Close"].iloc[-1])
        market_data["sensex"] = sensex_close
        market_data["sensex_week"] = summarize_weekly_closes(sensex_history)

        print(f"Sensex Close: {sensex_close}")

    except Exception as e:
        print(f"⚠️ Sensex error: {e}")

    return market_data


def resolve_script_mode(run_date=None):
    """Choose the report theme from the India-local calendar day."""
    run_date = run_date or datetime.now(SCRIPT_TIMEZONE).date()
    forced_mode = os.getenv("SCRIPT_MODE", "auto").lower().strip()

    if forced_mode == "regular":
        return "regular"
    if forced_mode == "saturday":
        return "commodities"
    if forced_mode == "sunday":
        return "weekly"
    if forced_mode in {"commodities", "weekly"}:
        return forced_mode

    if run_date.weekday() == 5:
        return "commodities"

    if run_date.weekday() == 6:
        return "weekly"

    return "regular"


def get_commodity_data():
    """Fetch the latest and recent weekly closes for commodity futures."""
    print("Fetching weekly commodity data...")

    instruments = {
        "Gold futures (COMEX)": "GC=F",
        "Silver futures (COMEX)": "SI=F",
        "WTI crude oil futures": "CL=F",
        "Brent crude oil futures": "BZ=F",
        "Natural gas futures": "NG=F",
    }
    results = {}

    for label, symbol in instruments.items():
        try:
            history = yf.Ticker(symbol).history(period="7d", interval="1d")
            if history.empty or "Close" not in history:
                print(f"⚠️ No recent data for {label}.")
                continue

            closes = history["Close"].dropna()
            if closes.empty:
                continue

            first_close = float(closes.iloc[0])
            latest_close = float(closes.iloc[-1])
            weekly_change = (
                ((latest_close - first_close) / first_close) * 100
                if first_close
                else None
            )
            observations = [
                {
                    "date": index.strftime("%Y-%m-%d"),
                    "close": round(float(value), 4),
                }
                for index, value in closes.items()
            ]

            results[label] = {
                "ticker": symbol,
                "quote_currency": "USD",
                "first_close": round(first_close, 4),
                "latest_close": round(latest_close, 4),
                "weekly_change_percent": (
                    round(weekly_change, 2)
                    if weekly_change is not None
                    else None
                ),
                "daily_closes": observations,
            }
            print(f"{label}: latest close {latest_close}")

        except Exception as e:
            print(f"⚠️ Commodity data error for {label}: {e}")

    return results


# ============================================================
# NEWS RSS
# ============================================================

RSS_FEEDS = [
    "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "https://www.moneycontrol.com/rss/marketreports.xml",
    "https://www.moneycontrol.com/rss/business.xml",
    "https://www.business-standard.com/rss/markets-106.rss",
    "https://www.business-standard.com/rss/latest.xml",
    "https://www.livemint.com/rss/markets",
    "https://www.livemint.com/rss/companies",
    "https://www.thehindubusinessline.com/markets/feeder/default.rss",
    "https://www.thehindubusinessline.com/economy/feeder/default.rss",
    "https://feeds.reuters.com/reuters/businessNews",
]


def fetch_news_headlines():
    print("Fetching news headlines...")

    headlines = []
    seen = set()

    for feed_url in RSS_FEEDS:

        try:
            feed = feedparser.parse(feed_url)

            for entry in feed.entries:

                title = clean_text(
                    entry.get("title", "")
                )

                if not title:
                    continue

                normalized = title.lower()

                if normalized in seen:
                    continue

                seen.add(normalized)

                published = clean_text(entry.get("published", ""))
                if published:
                    title = f"{title} (published: {published})"

                headlines.append(title)

        except Exception as e:
            print(
                f"⚠️ RSS error for {feed_url}: {e}"
            )

    print(
        f"Collected {len(headlines)} unique headlines."
    )

    # Keep prompt size reasonable
    return headlines[:113]


# ============================================================
# AI GENERATION - GEMINI + GROQ FALLBACK
# ============================================================

def generate_with_gemini(prompt):
    """Try all configured Gemini API keys/models."""

    if not GEMINI_API_KEYS:
        print("⚠️ No Gemini API keys configured.")
        return None

    last_error = None

    for key_index, api_key in enumerate(GEMINI_API_KEYS, start=1):

        print("=" * 60)
        print(
            f"Trying Gemini API key "
            f"{key_index}/{len(GEMINI_API_KEYS)}"
        )
        print("=" * 60)

        try:
            client = genai.Client(api_key=api_key)
        except Exception as e:
            last_error = e
            print(f"❌ Could not initialize Gemini client: {e}")
            continue

        for model_name in GEMINI_MODELS:

            print("-" * 60)
            print(f"Trying Gemini model: {model_name}")

            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt
                )

                if response is None or not response.text:
                    raise RuntimeError(
                        "Gemini returned an empty response."
                    )

                print(
                    f"✅ Gemini success: "
                    f"key {key_index} / {model_name}"
                )

                return response.text

            except Exception as e:

                last_error = e
                error_text = str(e)

                print(
                    f"❌ Key {key_index} / {model_name} failed: "
                    f"{error_text}"
                )

                if (
                    "429" in error_text
                    or "RESOURCE_EXHAUSTED" in error_text
                    or "quota" in error_text.lower()
                    or "rate limit" in error_text.lower()
                ):
                    print(
                        "⚠️ Gemini quota/rate limit. "
                        "Trying next model/key."
                    )
                    continue

                if (
                    "503" in error_text
                    or "UNAVAILABLE" in error_text
                    or "high demand" in error_text.lower()
                ):
                    print(
                        "⚠️ Gemini temporarily unavailable. "
                        "Trying next model/key."
                    )
                    continue

                if (
                    "401" in error_text
                    or "403" in error_text
                    or "PERMISSION_DENIED" in error_text
                    or "UNAUTHENTICATED" in error_text
                ):
                    print(
                        f"⚠️ Gemini key {key_index} was rejected. "
                        "Trying next key."
                    )
                    break

                print(
                    "⚠️ Unknown Gemini error. "
                    "Trying next model/key."
                )

        if key_index < len(GEMINI_API_KEYS):
            print("=" * 60)
            print(
                f"Switching from Gemini key {key_index} "
                f"to key {key_index + 1}"
            )
            print("=" * 60)

    print("=" * 60)
    print("⚠️ ALL GEMINI ATTEMPTS FAILED")
    print("=" * 60)

    if last_error is not None:
        print(f"Last Gemini error: {last_error}")

    return None


def generate_with_groq(prompt):
    """Try configured Groq production models."""

    if not GROQ_API_KEY:
        print("⚠️ GROQ_API_KEY is not configured.")
        return None

    try:
        client = Groq(api_key=GROQ_API_KEY)
    except Exception as e:
        print(f"❌ Could not initialize Groq client: {e}")
        return None

    last_error = None

    for model_name in GROQ_MODELS:

        print("-" * 60)
        print(f"Trying Groq model: {model_name}")

        try:
            response = client.chat.completions.create(
                model=model_name,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are an expert Indian stock market "
                            "researcher and Hindi YouTube financial "
                            "content writer. Follow the user's instructions "
                            "strictly. Use only supplied factual inputs "
                            "and never invent financial facts."
                        ),
                    },
                    {
                        "role": "user",
                        "content": prompt,
                    },
                ],
                temperature=0.4,
                max_tokens=8192,
            )

            if (
                response is None
                or not response.choices
                or not response.choices[0].message
                or not response.choices[0].message.content
            ):
                raise RuntimeError(
                    "Groq returned an empty response."
                )

            result = response.choices[0].message.content.strip()

            if not result:
                raise RuntimeError(
                    "Groq returned an empty text response."
                )

            print(
                f"✅ Groq success: {model_name}"
            )

            return result

        except Exception as e:

            last_error = e
            error_text = str(e)

            print(
                f"❌ Groq model {model_name} failed: "
                f"{error_text}"
            )

            if (
                "429" in error_text
                or "rate limit" in error_text.lower()
                or "quota" in error_text.lower()
            ):
                print(
                    "⚠️ Groq rate limit/quota. "
                    "Trying next Groq model."
                )
                continue

            if (
                "401" in error_text
                or "403" in error_text
                or "authentication" in error_text.lower()
                or "invalid api key" in error_text.lower()
            ):
                print("❌ Groq API key appears invalid.")
                break

            if (
                "503" in error_text
                or "502" in error_text
                or "504" in error_text
                or "unavailable" in error_text.lower()
                or "timeout" in error_text.lower()
            ):
                print(
                    "⚠️ Temporary Groq service error. "
                    "Trying next Groq model."
                )
                continue

            print(
                "⚠️ Unknown Groq error. "
                "Trying next Groq model."
            )

    print("=" * 60)
    print("❌ ALL GROQ MODELS FAILED")
    print("=" * 60)

    if last_error is not None:
        print(f"Last Groq error: {last_error}")

    return None


def generate_ai_script(prompt):
    """
    Generate the script with provider failover.

    Order:
        1. Gemini keys/models
        2. Groq production models
    """

    print("=" * 60)
    print("GENERATING AI SCRIPT")
    print("=" * 60)

    # --------------------------------------------------------
    # 1. Gemini
    # --------------------------------------------------------

    print("🤖 Primary provider: Gemini")

    gemini_result = generate_with_gemini(prompt)

    if gemini_result:
        print("✅ Script generated using Gemini.")
        return gemini_result

    # --------------------------------------------------------
    # 2. Groq
    # --------------------------------------------------------

    print("=" * 60)
    print("🔄 Switching to Groq fallback...")
    print("=" * 60)

    groq_result = generate_with_groq(prompt)

    if groq_result:
        print("✅ Script generated using Groq.")
        return groq_result

    # --------------------------------------------------------
    # 3. All providers failed
    # --------------------------------------------------------

    raise RuntimeError(
        "ALL AI PROVIDERS FAILED: "
        "Gemini and Groq were both unavailable."
    )


# ============================================================
# TELEGRAM
# ============================================================

def send_to_telegram(message):

    if not BOT_TOKEN or not CHAT_ID:

        print(
            "Telegram credentials missing. "
            "Skipping Telegram."
        )

        return

    telegram_url = (
        f"https://api.telegram.org/bot"
        f"{BOT_TOKEN}/sendMessage"
    )

    # Telegram message limit
    chunk_size = 3500

    chunks = [
        message[i:i + chunk_size]
        for i in range(
            0,
            len(message),
            chunk_size
        )
    ]

    for index, chunk in enumerate(chunks, 1):

        try:

            response = requests.post(
                telegram_url,
                data={
                    "chat_id": CHAT_ID,
                    "text": chunk,
                },
                timeout=30,
            )

            response.raise_for_status()

            print(
                f"Telegram message "
                f"{index}/{len(chunks)} sent."
            )

        except Exception as e:

            print(
                f"⚠️ Telegram error: {e}"
            )


# ============================================================
# SAVE HTML REPORT
# ============================================================

def save_post(script_text, market_data, content_type, script_mode="regular"):
    date = datetime.now(SCRIPT_TIMEZONE).strftime("%Y-%m-%d")
    filepath = os.path.join(POSTS_DIR, f"{date}.html")
    safe_title = f"Stock Samvad AI - {date}"
    safe_content = escape_html(script_text)
    weekend_title = {
        "commodities": "Saturday — Weekly Commodity Wrap",
        "weekly": "Sunday — Weekly Recap and Outlook",
    }.get(script_mode)
    weekend_heading = f'<h2 class="tagline">{weekend_title}</h2>' if weekend_title else ""
    nifty = escape_html(market_data.get("nifty") or "N/A")
    sensex = escape_html(market_data.get("sensex") or "N/A")
    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{safe_title}</title>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap" rel="stylesheet">
<style>
:root {{
    --bg: #020617;
    --card: #0f172a;
    --border: #1e293b;
    --text: #e2e8f0;
    --muted: #94a3b8;
}}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{
    font-family: 'Inter', sans-serif;
    background: radial-gradient(circle at top left, #1e3a8a33, transparent 40%),
                radial-gradient(circle at top right, #06b6d433, transparent 40%),
                var(--bg);
    color: var(--text);
    min-height: 100vh;
}}
.container {{ max-width: 1200px; margin: auto; padding: 30px; }}
.header {{
    text-align: center;
    padding: 40px;
    border-radius: 24px;
    margin-bottom: 25px;
    background: rgba(255,255,255,0.05);
    backdrop-filter: blur(20px);
    border: 1px solid rgba(255,255,255,0.08);
}}
.badge {{
    display: inline-block;
    padding: 8px 16px;
    border-radius: 999px;
    background: #0ea5e920;
    border: 1px solid #38bdf830;
    color: #38bdf8;
    margin-bottom: 15px;
    font-size: 14px;
}}
.header h1 {{
    font-size: 48px;
    font-weight: 700;
    background: linear-gradient(90deg, #38bdf8, #22c55e, #facc15);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    line-height: 1.2;
}}
.tagline {{ font-size: 18px; color: #38bdf8; margin-top: 10px; }}
.toolbar {{ display: flex; justify-content: flex-end; margin-bottom: 20px; }}
.copy-btn {{
    background: linear-gradient(135deg, #2563eb, #06b6d4);
    color: white;
    border: none;
    padding: 14px 24px;
    border-radius: 14px;
    cursor: pointer;
    font-weight: 600;
}}
.copy-btn:hover {{ transform: translateY(-2px); }}
.card {{
    background: rgba(15,23,42,0.85);
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 24px;
    overflow: hidden;
    backdrop-filter: blur(20px);
    box-shadow: 0 25px 60px rgba(0,0,0,0.45);
}}
.card-top {{
    display: flex;
    align-items: center;
    padding: 15px 20px;
    border-bottom: 1px solid rgba(255,255,255,0.08);
}}
.dots {{ display: flex; gap: 8px; }}
.dot {{ width: 14px; height: 14px; border-radius: 50%; }}
.red {{ background: #ff5f57; }}
.yellow {{ background: #ffbd2e; }}
.green {{ background: #28c840; }}
.file-name {{ margin-left: 15px; color: #94a3b8; font-size: 14px; }}
pre {{
    white-space: pre-wrap;
    word-wrap: break-word;
    padding: 30px;
    line-height: 1.8;
    font-size: 16px;
    color: #e2e8f0;
    font-family: 'Inter', sans-serif;
}}
.footer {{ text-align: center; margin-top: 30px; color: #64748b; font-size: 14px; padding-bottom: 20px; }}
.toast {{
    position: fixed;
    bottom: 25px;
    right: 25px;
    background: #22c55e;
    color: white;
    padding: 12px 20px;
    border-radius: 12px;
    display: none;
}}
@media (max-width: 768px) {{
    .container {{ padding: 15px; }}
    .header {{ padding: 25px 15px; }}
    .header h1 {{ font-size: 32px; }}
    .tagline {{ font-size: 15px; }}
    .toolbar {{ justify-content: center; }}
    .copy-btn {{ width: 100%; padding: 16px; }}
    .card {{ border-radius: 16px; }}
    .file-name {{ margin-left: 10px; font-size: 12px; }}
    pre {{ padding: 20px 15px; font-size: 15px; }}
    .toast {{ left: 50%; right: auto; transform: translateX(-50%); width: 90%; text-align: center; }}
}}
</style>
</head>
<body>
<div class="container">
    <div class="header">
        <div class="badge">Indian Market Report • {date}</div>
        <h1>Stock Samvad AI</h1>
        {weekend_heading}
        <p class="tagline">Nifty 50 {nifty} · Sensex {sensex}</p>
    </div>
    <div class="toolbar">
        <button class="copy-btn" onclick="copyScript()">📋 Copy Full Script</button>
    </div>
    <div class="card">
        <div class="card-top">
            <div class="dots">
                <span class="dot red"></span>
                <span class="dot yellow"></span>
                <span class="dot green"></span>
            </div>
            <div class="file-name">{escape_html(content_type.title())} Script</div>
        </div>
        <pre id="report">{safe_content}</pre>
    </div>
    <div class="footer">
        Stock Samvad AI | Indian Stock Market Reports
    </div>
</div>
<div id="toast" class="toast">Script Copied Successfully ✅</div>
<script>
function copyScript() {{
    const text = document.getElementById("report").textContent;
    navigator.clipboard.writeText(text).then(() => {{
        const toast = document.getElementById("toast");
        toast.style.display = "block";
        setTimeout(() => {{ toast.style.display = "none"; }}, 2500);
    }}).catch(err => {{
        console.error("Failed to copy script text:", err);
    }});
}}
</script>
</body>
</html>
"""

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(html_content)
    return filepath


def generate_index():
    """
    Builds and updates posts/index.html with a live India clock.
    """

    os.makedirs(POSTS_DIR, exist_ok=True)

    # ========================================================
    # FIND REPORTS
    # ========================================================

    files = [
        f
        for f in os.listdir(POSTS_DIR)
        if f.endswith(".html") and f != "index.html"
    ]

    files.sort(reverse=True)

    cards = ""

    for file in files:

        date_str = file.replace(".html", "")

        try:
            date_obj = datetime.strptime(
                date_str,
                "%Y-%m-%d"
            )

            display_date = date_obj.strftime(
                "%B %d, %Y"
            )

            weekday = date_obj.strftime(
                "%A"
            )

        except Exception:
            display_date = date_str
            weekday = ""

        cards += f"""
        <article class="report-card">

            <div class="report-info">

                <a
                    href="{escape_html(file)}"
                    class="report-link"
                >
                    📄 Indian Market Report - {escape_html(date_str)}
                </a>

                <div class="date">
                    📅 {weekday}, {escape_html(display_date)}
                </div>

                <div class="market-tags">
                    Nifty 50 • Sensex • Indian Stocks
                </div>

            </div>

        </article>
        """

    if not cards:
        cards = """
        <p class="no-reports">
            No reports available yet.
        </p>
        """

    # ========================================================
    # HTML
    # ========================================================

    html_content = f"""<!DOCTYPE html>

<html lang="en">

<head>

<meta charset="UTF-8">

<meta
    name="viewport"
    content="width=device-width, initial-scale=1.0"
>

<meta
    name="theme-color"
    content="#020617"
>

<title>Stock Samvad AI - Daily Reports</title>


<style>

/* ==========================================================
   GLOBAL
========================================================== */

* {{
    box-sizing: border-box;
}}

html {{
    scroll-behavior: smooth;
}}

body {{

    margin: 0;

    min-height: 100vh;

    font-family:
        Inter,
        Arial,
        sans-serif;

    background:

        radial-gradient(
            circle at top left,
            #123b6d55,
            transparent 40%
        ),

        radial-gradient(
            circle at top right,
            #07598544,
            transparent 40%
        ),

        #020617;

    color: #e2e8f0;

    -webkit-text-size-adjust: 100%;
}}


/* ==========================================================
   CONTAINER
========================================================== */

.container {{

    width: 100%;

    max-width: 1100px;

    margin: 0 auto;

    padding:
        30px 25px 60px;
}}


/* ==========================================================
   HEADER
========================================================== */

.header {{

    text-align: center;

    padding:
        50px 25px 35px;

    margin-bottom: 25px;

    border-radius: 30px;

    background:
        linear-gradient(
            135deg,
            rgba(15,38,70,0.75),
            rgba(8,47,73,0.55)
        );

    border:
        1px solid
        rgba(56,189,248,0.18);

    box-shadow:
        0 25px 70px
        rgba(0,0,0,0.35);
}}


/* ==========================================================
   BADGE
========================================================== */

.badge {{

    display: inline-flex;

    align-items: center;

    justify-content: center;

    gap: 7px;

    padding:
        10px 20px;

    border-radius: 999px;

    color: #38bdf8;

    background:
        rgba(14,165,233,0.08);

    border:
        1px solid
        rgba(56,189,248,0.25);

    font-size: 14px;
}}


/* ==========================================================
   TITLE
========================================================== */

h1 {{

    margin:
        25px 0 12px;

    font-size:
        clamp(42px, 7vw, 72px);

    line-height: 1.05;

    font-weight: 800;

    background:
        linear-gradient(
            90deg,
            #22d3ee,
            #22c55e,
            #a3e635
        );

    -webkit-background-clip: text;

    -webkit-text-fill-color: transparent;
}}


/* ==========================================================
   SUBTITLE
========================================================== */

.subtitle {{

    color: #94a3b8;

    font-size:
        clamp(16px, 2vw, 21px);

    line-height: 1.5;
}}


/* ==========================================================
   US CLOCK
========================================================== */

.clock-panel {{

    width: 100%;

    margin-top: 35px;

    border-radius: 25px;

    overflow: hidden;

    border:
        1px solid
        rgba(14,165,233,0.5);

    background:
        rgba(2,6,23,0.65);

    box-shadow:
        0 15px 40px
        rgba(0,0,0,0.25);

    text-align: left;
}}


.clock-box {{

    width: 100%;

    padding: 30px;
}}


/* ==========================================================
   US CLOCK TITLE
========================================================== */

.clock-title {{

    display: flex;

    align-items: center;

    gap: 9px;

    font-size: 18px;

    font-weight: 800;

    margin-bottom: 15px;

    letter-spacing: 0.02em;
}}


.us-title {{

    color: #22c55e;
}}


/* LIVE DOT */

.live-dot {{

    width: 11px;

    height: 11px;

    border-radius: 50%;

    background: #22c55e;

    box-shadow:
        0 0 12px
        rgba(34,197,94,0.9);

    flex-shrink: 0;
}}


/* FLAG */

.flag {{

    display: inline-flex;

    align-items: center;

    justify-content: center;

    font-size: 24px;

    line-height: 1;

    flex-shrink: 0;
}}


/* ==========================================================
   CLOCK TIME
========================================================== */

.clock-time {{

    font-size:
        clamp(34px, 5vw, 58px);

    font-weight: 800;

    color: #f8fafc;

    line-height: 1.1;

    margin:
        10px 0 12px;
}}


/* ==========================================================
   CLOCK DATE
========================================================== */

.clock-date {{

    color: #94a3b8;

    font-size:
        clamp(14px, 2vw, 17px);

    line-height: 1.5;

    margin-top: 10px;
}}


/* ==========================================================
   CLOCK LOCATION
========================================================== */

.clock-zone {{

    color: #64748b;

    font-size: 14px;

    margin-top: 9px;

    line-height: 1.5;
}}


/* ==========================================================
   ARCHIVE
========================================================== */

.section-label {{

    color: #38bdf8;

    font-size: 13px;

    font-weight: 800;

    letter-spacing: 0.15em;

    margin:
        35px 0 8px;
}}


.section-title {{

    font-size:
        clamp(30px, 5vw, 42px);

    line-height: 1.2;

    margin:
        0 0 20px;

    color: #f8fafc;
}} 
        .automation-box {{

    display: flex;

    align-items: center;

    justify-content: space-between;

    gap: 18px;

    margin-bottom: 25px;

    padding: 18px 20px;

    border-radius: 18px;

    background:
        rgba(15,23,42,0.85);

    border:
        1px solid rgba(56,189,248,0.18);
}}


.automation-title {{

    color: #f8fafc;

    font-size: 16px;

    font-weight: 700;
}}


.automation-text {{

    margin-top: 4px;

    color: #64748b;

    font-size: 12px;
}}


.run-button {{

    flex-shrink: 0;

    display: inline-flex;

    align-items: center;

    justify-content: center;

    padding: 10px 16px;

    border-radius: 10px;

    color: white;

    background: #238636;

    border: 1px solid #2ea043;

    text-decoration: none;

    font-size: 13px;

    font-weight: 700;

    transition: 0.2s ease;
}}


.run-button:hover {{

    background: #2ea043;
}}


@media (max-width: 600px) {{

    .automation-box {{

        flex-direction: column;

        align-items: stretch;

        gap: 12px;

        padding: 16px;
    }}


    .run-button {{

        width: 100%;

    }}

}}


/* ==========================================================
   REPORT CARD
========================================================== */

.report-card {{

    width: 100%;

    margin-bottom: 16px;

    padding: 24px;

    border-radius: 22px;

    background:
        rgba(15,23,42,0.82);

    border:
        1px solid
        rgba(56,189,248,0.15);

    transition:
        transform 0.2s ease,
        border-color 0.2s ease,
        background 0.2s ease;
}}


.report-card:hover {{

    transform:
        translateY(-2px);

    border-color:
        rgba(56,189,248,0.35);

    background:
        rgba(15,23,42,0.95);
}}


/* ==========================================================
   REPORT INFO
========================================================== */

.report-info {{

    width: 100%;

    min-width: 0;
}}


/* ==========================================================
   REPORT LINK
========================================================== */

.report-link {{

    display: block;

    color: #38bdf8;

    text-decoration: none;

    font-size:
        clamp(18px, 3vw, 25px);

    font-weight: 750;

    line-height: 1.35;

    overflow-wrap: anywhere;
}}


.report-link:hover {{

    color: #67e8f9;
}}


/* ==========================================================
   DATE
========================================================== */

.date {{

    margin-top: 9px;

    color: #94a3b8;

    font-size: 14px;

    line-height: 1.5;
}}


/* ==========================================================
   MARKET TAGS
========================================================== */

.market-tags {{

    margin-top: 10px;

    color: #64748b;

    font-size: 13px;

    line-height: 1.5;
}}


/* ==========================================================
   NO REPORTS
========================================================== */

.no-reports {{

    color: #64748b;

    text-align: center;

    padding: 30px;
}}


/* ==========================================================
   MOBILE
========================================================== */

@media (max-width: 700px) {{

    .container {{

        padding:
            15px 12px 40px;
    }}


    .header {{

        padding:
            35px 15px 22px;

        margin-bottom: 20px;

        border-radius: 22px;
    }}


    .badge {{

        max-width: 100%;

        padding:
            8px 13px;

        font-size: 11px;

        line-height: 1.4;
    }}


    h1 {{

        margin-top: 22px;

        font-size: 42px;

        line-height: 1.05;
    }}


    .subtitle {{

        font-size: 15px;

        line-height: 1.45;
    }}


    /* CLOCK */

    .clock-panel {{

        margin-top: 28px;

        border-radius: 20px;
    }}


    .clock-box {{

        padding:
            24px 18px;
    }}


    .clock-title {{

        font-size: 17px;

        gap: 7px;
    }}


    .live-dot {{

        width: 9px;

        height: 9px;
    }}


    .flag {{

        font-size: 21px;
    }}


    .clock-time {{

        font-size: 34px;

        white-space: nowrap;
    }}


    .clock-date {{

        font-size: 14px;

        line-height: 1.45;
    }}


    .clock-zone {{

        font-size: 13px;
    }}


    /* ARCHIVE */

    .section-label {{

        margin-top: 30px;

        font-size: 12px;
    }}


    .section-title {{

        font-size: 32px;

        line-height: 1.15;
    }}


    /* REPORT */

    .report-card {{

        padding:
            19px 18px;

        border-radius: 18px;
    }}


    .report-link {{

        font-size: 18px;

        line-height: 1.35;
    }}


    .date {{

        font-size: 13px;
    }}


    .market-tags {{

        font-size: 12px;
    }}

}}


/* ==========================================================
   SMALL PHONES
========================================================== */

@media (max-width: 380px) {{

    .container {{

        padding-left: 10px;

        padding-right: 10px;
    }}


    h1 {{

        font-size: 36px;
    }}


    .clock-box {{

        padding:
            22px 15px;
    }}


    .clock-time {{

        font-size: 29px;
    }}

}}


/* ==========================================================
   REDUCED MOTION
========================================================== */

@media (prefers-reduced-motion: reduce) {{

    html {{
        scroll-behavior: auto;
    }}

    .report-card {{
        transition: none;
    }}

}}

</style>

</head>


<body>


<div class="container">


    <!-- =====================================================
         HEADER
    ====================================================== -->

    <header class="header">


        <div class="badge">

            🇮🇳 AI-Powered Indian Market Intelligence

        </div>


        <h1>

            Stock Samvad AI

        </h1>


        <!-- =================================================
             US TIME ONLY
        ================================================== -->

        <div class="clock-panel">

            <div class="clock-box">

                <div class="clock-title us-title">

                    <span class="live-dot"></span>

                    <span class="flag">🇮🇳</span>

                    <span>INDIAN MARKET TIME</span>

                </div>


                <div
                    id="us-time"
                    class="clock-time"
                >
                    --:--:--
                </div>


                <div
                    id="us-date"
                    class="clock-date"
                >
                    Loading...
                </div>


                <div class="clock-zone">

                    India • IST

                </div>

            </div>

        </div>


    </header>


    <!-- =====================================================
         ARCHIVE
    ====================================================== -->

    <div class="section-label">

        ARCHIVE

    </div>


    <h2 class="section-title">

        Daily Indian Market Reports

    </h2>

    <div class="automation-box">

    <div class="automation-info">

        <div class="automation-title">
            ⚙️ Indian Market Automation
        </div>

        <div class="automation-text">
            Generate the latest US market report
        </div>

    </div>

    <a
        href="https://github.com/lalit-op/lalit-op/actions/workflows/market_news.yml"
        target="_blank"
        rel="noopener noreferrer"
        class="run-button"
    >
        ▶ Run Workflow
    </a>

</div>


    {cards}


</div>


<!-- ==========================================================
     US LIVE CLOCK JAVASCRIPT
=========================================================== -->

<script>

function updateUSClock() {{

    const now = new Date();


    const usTime =
        new Intl.DateTimeFormat(
            "en-US",
            {{

                timeZone:
                    "Asia/Kolkata",

                hour:
                    "2-digit",

                minute:
                    "2-digit",

                second:
                    "2-digit",

                hour12:
                    true

            }}
        );


    const usDate =
        new Intl.DateTimeFormat(
            "en-US",
            {{

                timeZone:
                    "Asia/Kolkata",

                weekday:
                    "long",

                month:
                    "long",

                day:
                    "numeric",

                year:
                    "numeric"

            }}
        );


    const timeElement =
        document.getElementById(
            "us-time"
        );


    const dateElement =
        document.getElementById(
            "us-date"
        );


    if (timeElement) {{

        timeElement.textContent =
            usTime.format(now);

    }}


    if (dateElement) {{

        dateElement.textContent =
            usDate.format(now);

    }}

}}


updateUSClock();


setInterval(
    updateUSClock,
    1000
);

</script>


</body>

</html>
"""


    # ========================================================
    # SAVE
    # ========================================================

    with open(
        os.path.join(POSTS_DIR, "index.html"),
        "w",
        encoding="utf-8"
    ) as f:

        f.write(html_content)


    print(
        "Updated posts/index.html successfully."
    )


# ============================================================
# PROMPT CREATION
# ============================================================

def get_mode_instructions(script_mode, commodity_data, market_data):
    """Add factual, theme-specific instructions for weekend reports."""
    if script_mode == "commodities":
        return f"""
WEEKLY COMMODITY WRAP — SATURDAY
================================
Create a weekly review of gold, silver, crude oil, and other supplied
commodities. Cover the available recent closes and calculated weekly change
for gold, silver, WTI crude, Brent crude, and natural gas. Explain the week's
movement using only the supplied headlines. Separate observed data from
possible explanations. If data or a headline is missing, say so clearly.
Do not invent prices, causes, forecasts, or events.

WEEKLY INDEX DATA (recent daily closes and calculated change):
{market_data}

COMMODITY FUTURES DATA (recent daily closes; USD quotes):
{commodity_data}

Organize the script around: opening; gold; silver; oil (WTI and Brent);
natural gas when data is available; important supplied news; what to watch
next week; educational takeaway; disclaimer; title, thumbnail text,
description, hashtags, pinned comment, and chapter timestamps.
"""

    if script_mode == "weekly":
        return f"""
WEEKLY MARKET RECAP AND NEXT-WEEK OUTLOOK — SUNDAY
=================================================
Summarize the supplied market data and headlines for the week, including
Nifty, Sensex, gold, silver, oil, and other supplied commodities where data
is available. Explain what moved during the week only when the supplied
headlines support the explanation. Then give a next-week watchlist of
catalysts based only on supplied headlines; do not invent dates, events,
prices, or predictions. Clearly separate confirmed information from
uncertainty and avoid guaranteed market calls.

WEEKLY INDEX DATA (recent daily closes and calculated change):
{market_data}

COMMODITY FUTURES DATA (recent daily closes; USD quotes):
{commodity_data}

Use sections for: week in review; equities; gold and silver; oil and energy;
key supplied news; next week's known catalysts and watchlist; investor
lesson; disclaimer; title, thumbnail text, description, hashtags, pinned
comment, and chapter timestamps.
"""

    return """

REGULAR DAILY MARKET SCRIPT
===========================
Follow the regular daily Indian stock-market script format.
"""


def build_prompt(
    market_data,
    headlines,
    content_type,
    script_mode="regular",
    commodity_data=None
):

    today = datetime.now(SCRIPT_TIMEZONE).strftime(
        "%d %B %Y"
    )

    nifty = market_data.get(
        "nifty",
        "N/A"
    )

    sensex = market_data.get(
        "sensex",
        "N/A"
    )

    news_text = "\n".join(
        f"{i + 1}. {headline}"
        for i, headline
        in enumerate(headlines)
    )

    # --------------------------------------------------------
    # SHORT VIDEO
    # --------------------------------------------------------

    if content_type == "short":

        prompt = f"""
You are an expert Indian stock market
content creator.

Today is {today}.

Create a Hindi YouTube Shorts script
of approximately 45–60 seconds.

IMPORTANT:
Use only the supplied market data
and supplied headlines as factual inputs.

Do not invent prices, events,
companies, statistics or announcements.

MARKET DATA:

Nifty 50:
{nifty}

Sensex:
{sensex}

NEWS HEADLINES:

{news_text}

STRUCTURE:

1. Powerful opening hook.
2. Nifty update.
3. Sensex update.
4. Most important market news.
5. One useful investor takeaway.
6. Strong closing.

Use natural spoken Hindi.

Also provide:

TITLE:
THUMBNAIL TEXT:
DESCRIPTION:
HASHTAGS:
"""

        return prompt + get_mode_instructions(script_mode, commodity_data or {}, market_data)

    # --------------------------------------------------------
    # LONG VIDEO
    # --------------------------------------------------------

    prompt = f"""
You are an expert Indian stock market
researcher and YouTube financial content
writer.

Today is {today}.

Create a detailed Hindi YouTube video
script of approximately 3000–3500 words.

The script should be suitable for an
18–20 minute video.

IMPORTANT:

Use the supplied market data and
news headlines as the factual basis.

Do NOT invent market prices,
company announcements, economic data,
FII/DII numbers or events.

If a specific fact is not present
in the supplied data, clearly say that
the information was not available
instead of fabricating it.

MARKET DATA
============

Nifty 50:
{nifty}

Sensex:
{sensex}


NEWS HEADLINES
==============

{news_text}


SCRIPT STRUCTURE
================

1. Opening hook

2. Today's Indian stock market overview

3. Nifty 50 analysis

4. Sensex analysis

5. Top important market news

6. Sector-wise discussion

7. Important companies mentioned
   in the news

8. Global market impact

9. FII/DII discussion

10. Corporate developments

11. Important factors for the
    next trading session

12. What investors should monitor

13. Educational market lesson

14. Conclusion

15. Financial disclaimer


STYLE
=====

Write in natural conversational Hindi.

Use some English financial terms
where naturally appropriate.

Make the script engaging but factual.

Do not provide personalized
investment advice.

Do not guarantee profits.

Do not use sensational claims.


AT THE END ALSO PROVIDE:

SEO TITLE:

THUMBNAIL TEXT:

VIDEO DESCRIPTION:

HASHTAGS:

PINNED COMMENT:

CHAPTER TIMESTAMPS:


DISCLAIMER:

"This video is for educational and
informational purposes only and is not
financial advice. Please conduct your
own research or consult a qualified
financial professional before making
investment decisions."
"""

    return prompt + get_mode_instructions(script_mode, commodity_data or {}, market_data)


# ============================================================
# MAIN
# ============================================================

def main():

    print("=" * 60)
    print(
        "STOCK SAMVAD AI - DAILY MARKET BOT"
    )
    print("=" * 60)

    run_date = datetime.now(SCRIPT_TIMEZONE).date()
    script_mode = resolve_script_mode(run_date)
    print(f"India-local report date: {run_date}; script mode: {script_mode}")

    # --------------------------------------------------------
    # Market data
    # --------------------------------------------------------

    market_data = get_market_data()
    commodity_data = (
        get_commodity_data()
        if script_mode in {"commodities", "weekly"}
        else {}
    )

    # --------------------------------------------------------
    # News
    # --------------------------------------------------------

    headlines = fetch_news_headlines()

    if not headlines:

        print(
            "⚠️ No news headlines found."
        )

    # --------------------------------------------------------
    # Content type
    # --------------------------------------------------------

    print(
        f"Content type {CONTENT_TYPE}"
    )

    # --------------------------------------------------------
    # Prompt
    # --------------------------------------------------------

    prompt = build_prompt(
        market_data,
        headlines,
        CONTENT_TYPE,
        script_mode,
        commodity_data
    )

    # --------------------------------------------------------
    # AI generation with Gemini + Groq fallback
    # --------------------------------------------------------

    print(
        "Generating AI Script with Gemini + Groq fallback..."
    )

    try:

        script_text = generate_ai_script(
            prompt
        )

        print(
            "✅ AI script generated successfully."
        )

    except Exception as e:

        error_msg = (
            f"❌ AI Generation Error\n\n"
            f"{e}"
        )

        print(error_msg)

        send_to_telegram(
            error_msg
        )

        # Keep GitHub Actions failed if every provider fails.
        raise

    # --------------------------------------------------------
    # Save report
    # --------------------------------------------------------

    save_post(
        script_text,
        market_data,
        CONTENT_TYPE,
        script_mode
    )

    # --------------------------------------------------------
    # Generate archive index
    # --------------------------------------------------------

    generate_index()

    # --------------------------------------------------------
    # Telegram
    # --------------------------------------------------------

    telegram_message = (
        "📈 STOCK SAMVAD AI\n\n"
        f"Date: "
        f"{datetime.now(SCRIPT_TIMEZONE).strftime('%d-%m-%Y')}\n"
        f"Type: {CONTENT_TYPE}\n"
        f"Mode: {script_mode}\n\n"
        f"{script_text}"
    )

    send_to_telegram(
        telegram_message
    )

    print(
        "Market report processed "
        "for Telegram."
    )

    print("=" * 60)
    print("✅ DAILY MARKET BOT COMPLETED")
    print("=" * 60)


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    main()
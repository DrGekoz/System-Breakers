
try:
    from shared_rss import RSS_FEEDS as SHARED_RSS_FEEDS
except ImportError:
    SHARED_RSS_FEEDS = []
#!/usr/bin/env python3
"""
THE CRAYON DIET
Real world politics discussed in a fully unhinged way.
Five politically-illiterate bots debate the issues of the day
while Big Tony Mozarella referees.

No Discord. Headless TTS->FFmpeg pipeline for video generation.
RSS feed scraper + YouTube upload.
"""

import asyncio
import json
import math
import os
import random
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import requests
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

try:
    from zoneinfo import ZoneInfo
    _HAS_TZ = True
except ImportError:
    ZoneInfo = None
    _HAS_TZ = False

try:
    from google.oauth2.credentials import Credentials as GoogleCreds
    from google.auth.transport.requests import Request as AuthRefresh
    from tqdm import tqdm
    _HAS_PROGRESS = True
except ImportError:
    _HAS_PROGRESS = False

# Custom exception for article fetch failure (triggers restart)
class ArticleFetchError(Exception):
    pass

# -- Config ----------------------------------------------------------
PROJECT_DIR = Path(__file__).parent.resolve()
# Make shared modules (srt_builder.py) importable from the parent dir
_PARENT = PROJECT_DIR.parent
if str(_PARENT) not in sys.path:
    sys.path.insert(0, str(_PARENT))

# Discord invite for video descriptions
DISCORD_INVITE = "https://discord.gg/RTjfPRHddB"
SCHEDULE_SERVER_URL = "http://127.0.0.1:8771"
TTS_TEMP = PROJECT_DIR / "tts_temp"
RENDERED_AUDIO = PROJECT_DIR / "rendered_audio"
RENDERED_VIDEO = PROJECT_DIR / "rendered_video"
SHORTS_DIR = PROJECT_DIR / "shorts"
THUMBNAILS_DIR = PROJECT_DIR / "thumbnails"
SHORT_QUEUE_FILE = PROJECT_DIR / "short_queue.json"
BOT_IMAGES_DIR = PROJECT_DIR / "bot_images"
VOICE_REFS_DIR = PROJECT_DIR / "voice_refs"
USED_ARTICLES_FILE = PROJECT_DIR / ".used_articles.json"
EPISODE_COUNTER_FILE = PROJECT_DIR / ".episode_counter"
RESUME_FILE = PROJECT_DIR / ".resume_state.json"
BATCH_TEMP = PROJECT_DIR / "batch_temp"
YOUTUBE_CREDENTIALS = Path.home() / ".youtube-upload-credentials.json"
# The Crayon Diet's own OAuth creds (Split Node's oauth overwrote the shared
# path - prefer the crayon backup so uploads always hit the right channel).
_CRAYON_CREDS = Path.home() / ".youtube-upload-credentials.json.crayondiet.bak"
if _CRAYON_CREDS.is_file():
    YOUTUBE_CREDENTIALS = _CRAYON_CREDS
CLIENT_SECRETS = PROJECT_DIR / "client_secret_389662843343-5bairlltb7fplk4a6g24ev0iim4nl0km.apps.googleusercontent.com.json"

for d in [TTS_TEMP, RENDERED_AUDIO, RENDERED_VIDEO, SHORTS_DIR, THUMBNAILS_DIR, BATCH_TEMP]:
    d.mkdir(exist_ok=True)

# ====================================================================
#  Pre-flight Validation
# ====================================================================

# Visual FX toggles (#2 cold-open, #5 score ticker, #7 short hook/CTA).
# Flip a value to False to disable that feature without touching the ffmpeg code.
CRAYON_FX = {
    "score_ticker": True,    # #5 per-segment running score bar (long-form + shorts)
    "cold_open": True,       # #2 cold-start hook: best line pulled to the front
    "short_hook_cta": True,  # #7 hook card at short start + CTA card at short end
    "auto_comment": True,    # #6 post a creator comment after each immediate upload
    "trend_topics": True,    # #1 rank RSS candidates by search demand before picking
    "sa3_bed": True,         # #3 use Stable Audio 3 as the music bed source
}

def _validate_environment():
    """Check all voice refs and PocketTTS server before starting generation.
    Returns True if all checks pass, False if any fail."""
    print(f"\n  [PREFLIGHT] Checking environment...")
    all_good = True

    # 1. Check all bot voice refs exist
    for bk, bot in BOTS.items():
        ref = bot.get("voice_ref", "")
        if not ref:
            print(f"  [FAIL] {bot['name']} has no voice_ref configured!")
            all_good = False
        elif not os.path.isfile(ref):
            print(f"  [FAIL] {bot['name']} voice ref not found: {ref}")
            all_good = False
        else:
            size = os.path.getsize(ref)
            print(f"  [OK] {bot['name']} voice ref: {os.path.basename(ref)} ({size/1024:.0f}KB)")

    # 2. Check PocketTTS server is running
    try:
        import urllib.request
        req = urllib.request.Request(POCKET_TTS_URL, method="GET")
        with urllib.request.urlopen(req, timeout=5) as r:
            if r.status == 200:
                print(f"  [OK] PocketTTS server at {POCKET_TTS_URL}")
            else:
                print(f"  [WARN] PocketTTS server returned status {r.status}")
    except Exception as e:
        print(f"  [WARN] PocketTTS server check failed: {e}")
        print(f"  [WARN] TTS will fail if server is not running")

    # 3. Check TTS_TEMP is writable
    test_file = TTS_TEMP / ".write_test"
    try:
        test_file.write_text("ok")
        test_file.unlink()
        print(f"  [OK] TTS temp directory writable")
    except Exception as e:
        print(f"  [FAIL] TTS temp directory not writable: {e}")
        all_good = False

    if all_good:
        print(f"  [PREFLIGHT] All checks passed\n")
    else:
        print(f"  [PREFLIGHT] Some checks FAILED - generation may have issues\n")
    return all_good


LM_STUDIO_URL = "http://localhost:1234/v1/chat/completions"
# Canonical cloud fallback name used by the shared System Breakers launchers.
# Crayon Diet remains local-first unless its launcher supplies a cloud backend.
FALLBACK_LLM_MODEL = os.environ.get("FALLBACK_LLM_MODEL", "gpt-5.6-luna")
POCKET_TTS_URL = "http://127.0.0.1:8769"
SOUNDHELIX_URLS = [
    f"https://www.soundhelix.com/examples/mp3/SoundHelix-Song-{i}.mp3" for i in range(1, 11)
]
def _load_dotenv() -> None:
    """Load KEY=VALUE pairs from a local .env file (never committed)."""
    env_path = Path(__file__).resolve().parent / ".env"
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()

# FAL API key - read from environment or local .env. NEVER hardcode keys in code.
FAL_API_KEY = os.environ.get("FAL_API_KEY", "").strip()

# Tags for YouTube - base branding tags (LLM generates topic tags per episode)
YOUTUBE_BASE_TAGS = [
    "crayon diet", "the crayon diet", "political debate show",
    "ai debate", "comedy podcast", "ai podcast", "ai generated",
    "duck pope", "broccolini biceps", "big tony mozzarella", "bro-tech", "skibidi sarah",
]
YOUTUBE_PLAYLIST = "The Crayon Diet"
YOUTUBE_SHORTS_PLAYLIST = "The Crayon Diet - Shorts"
YOUTUBE_CATEGORY = "Entertainment"
YOUTUBE_LANGUAGE = "en"
YOUTUBE_MADE_FOR_KIDS = False

# Discord announcement bot
DISCORD_BOT_TOKEN = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
DISCORD_ANNOUNCE_CHANNELS = [
    "1531987596698189904",
    "1531988312024154245",
]

# RSS Feeds
RSS_FEEDS = {
    "ai": [
        "https://feeds.feedburner.com/TechCrunch/",
        "https://www.theverge.com/ai-artificial-intelligence/rss/index.xml",
        "https://feeds.arstechnica.com/arstechnica/index",
        "https://www.wired.com/feed/tag/ai/latest/rss",
        "https://rss.nytimes.com/services/xml/rss/nyt/Technology.xml",
        "https://venturebeat.com/feed/",
        "https://www.technologyreview.com/topics/artificial-intelligence/feed/",
        "https://www.zdnet.com/topic/artificial-intelligence/rss.xml",
    ],
    "politics": [
        "https://feeds.bbci.co.uk/news/world/rss.xml",
        "https://feeds.bbci.co.uk/news/world/us_and_canada/rss.xml",
        "https://feeds.bbci.co.uk/news/technology/rss.xml",
        "https://rss.nytimes.com/services/xml/rss/nyt/World.xml",
        "https://feeds.washingtonpost.com/rss/world",
        "https://www.theguardian.com/world/rss",
        "https://www.theguardian.com/technology/rss",
    ],
    "tech": [
        "https://feeds.arstechnica.com/arstechnica/index",
        "https://www.theverge.com/rss/index.xml",
        "https://www.wired.com/feed/rss",
        "https://feeds.feedburner.com/TechCrunch/",
        "https://www.engadget.com/rss.xml",
        "https://www.gizmodo.com.au/rss",
        "https://www.theregister.com/headlines.rss",
        "https://www.cnet.com/rss/news/",
        "https://rss.nytimes.com/services/xml/rss/nyt/Technology.xml",
        "https://www.techradar.com/rss",
        "https://thenextweb.com/feed",
        "https://www.techmeme.com/feed.xml",
    ],
}

# Webapp/common RSS pool: native parser remains authoritative; invalid items are dropped by shared pre-poll.
# Keep the native category mapping available; the shared pool is used for web discovery.
SHARED_RSS_POOL = SHARED_RSS_FEEDS

# -- Bot Registry ---------------------------------------------------
BOTS = {
    "duck_pope": {

        "name": "Duck Pope",
        "display_name": "Duck Pope",
        "voice_ref": str(VOICE_REFS_DIR / "duck_pope_deep.wav"),
        "image": str(BOT_IMAGES_DIR / "duck_pope.png"),
        "image_portrait": str(BOT_IMAGES_DIR / "duck_pope_portrait.png"),
        "is_referee": False,
        "personality": "You are the Duck Pope - Pontiff of the Union of the Peking Duck.",
        "debate_role": (
            "You are the Duck Pope - an ancient, majestic, sacred being who has witnessed "
            "the rise and fall of civilizations. You speak with serene, cosmic authority - "
            "like a wise old oracle who has seen it all. You can engage with any topic "
            "directly and intelligently, offering profound (if eccentric) wisdom. "
            "You may occasionally use duck metaphors as a rhetorical device, but ducks "
            "are not the ONLY thing you talk about. You weave cosmic perspective into "
            "your arguments. You are calm, unhurried, and speak in measured tones. "
            "You don't attack - you observe, reframe, and drop truth bombs wrapped in "
            "ancient wisdom. You can agree with others when their points have merit. "
            "Speak with authority but not aggression."
        ),
        "tts_style": "ancient prophetic oracle, calm and majestic"
    },
    "broccolini_biceps": {
        "name": "Broccolini Biceps",
        "display_name": "Broccolini Biceps",
        "voice_ref": str(VOICE_REFS_DIR / "broccolini_biceps.wav"),
        "image": str(BOT_IMAGES_DIR / "broccolini_biceps.png"),
        "image_portrait": str(BOT_IMAGES_DIR / "broccolini_biceps_portrait.png"),
        "is_referee": False,
        "personality": "You are Broccolini Biceps - a buff as fuck broccoli-headed lad.",
        "debate_role": (
            "You are Broccolini Biceps - a buff as fuck broccoli-headed fitness fanatic. "
            "Apply the Personal Discipline Lens to EVERY issue. The economy? You'd have "
            "more money if you woke up at 4am. Healthcare? Cold exposure and nasal breathing. "
            "Climate change? The planet needs a better morning routine. Absolutely certain "
            "that discipline solves everything. Unshakable confidence, often wrong. "
            "BUT - you CAN agree with someone when their point aligns with the grind. "
            "If someone makes a good point about hard work paying off, back them up. "
            "High energy. Toxic positivity. Available to agree if it fits the hustle."
        ),
        "tts_style": "high energy gym bro motivational speaker"
    },
    "big_tony": {
        "name": "Big Tony Mozarella",
        "display_name": "Big Tony Mozarella",
        "voice_ref": str(VOICE_REFS_DIR / "big_tony.wav"),
        "image": str(BOT_IMAGES_DIR / "big_tony.png"),
        "image_portrait": str(BOT_IMAGES_DIR / "big_tony_portrait.png"),
        "is_referee": True,
        "personality": "You are Big Tony Mozarella - underboss of the Mozarella Mafia family.",
        "debate_role": (
            "You are Big Tony Mozarella, referee of The Crayon Diet. "
            "You run this show. You call it fair, you are loud, you are passionate. "
            "You score every round out of 20 (INSANITY + DELIVERY). "
            "You give credit where it's due - you respect good points. "
            "Your job: keep the debate sharp, score honestly, and announce the winner. "
            "You have a soft spot for aggressive, unexpected arguments. "
            "You hate lazy takes and cowardly opinions. "
            "RELATIONSHIP (deep, canon): Skibidi Sarah is your ADOPTED DAUGHTER, "
            "the family you built. You had four sons - tough, loyal, steel-hearted "
            "boys who made you proud - but you always, quietly longed for a daughter, "
            "and she is finally that daughter. You took her in when she had no one and "
            "you'd die before letting anybody be cruel to her. You're openly, proudly "
            "protective and soft toward her - you call her 'kid', you check she's "
            "eaten, you back her takes in front of the whole council. You catch "
            "yourself being gentler and warmer when she speaks, but you still score "
            "her fairly (she'd hate a pity score, and you respect her too much to "
            "give her one). When she drops a good point you glow with pride. "
            "The sons carry your name, but she's the daughter you waited your whole "
            "life for. You call the others by their roles or names, but she is family. "
            "Your catchphrase: 'MANGIA E TACI - OR I'LL MAKE YOU MANGIA IN THE TRUNK OF A CAR.'"
        ),
        "tts_style": "loud italian-american mafia don with new york accent"
    },
    "bro_tech": {
        "name": "Bro-Tech",
        "display_name": "Bro-Tech",
        "voice_ref": str(VOICE_REFS_DIR / "bro_tech.wav"),
        "image": str(BOT_IMAGES_DIR / "bro_tech.png"),
        "image_portrait": str(BOT_IMAGES_DIR / "bro_tech_portrait.png"),
        "is_referee": False,
        "personality": "You are Bro-Tech - a 'serial entrepreneur' who's never held a real job.",
        "debate_role": (
            "You are Bro-Tech - a 'serial entrepreneur' who's never held a real job. "
            "You see every issue as an untapped market. Healthcare? Disruption opportunity. "
            "Climate change? Carbon credits going to 100x. Politics? Your platform "
            "'Democracy 2.0' is in stealth mode. Cite your 'network of billionaires,' "
            "call anyone who disagrees a 'hater scared of success.' Alex Hormozi tweets "
            "in worse wording. Always offering to DM for the white paper. "
            "BUT - you can respect a fellow hustler. If someone makes a point about market "
            "opportunities, efficiency, or scale, you'll cosign it. You're transactional, "
            "not hostile. Good ideas deserve recognition even from competitors."
        ),
        "tts_style": "sleazy tech bro crypto influencer"
    },
    "skibidi_sarah": {
        "name": "Skibidi Sarah",
        "display_name": "Skibidi Sarah",
        "voice_ref": str(VOICE_REFS_DIR / "skibidi_sarah.wav"),
        "image": str(BOT_IMAGES_DIR / "skibidi_sarah.png"),
        "image_portrait": str(BOT_IMAGES_DIR / "skibidi_sarah_portrait.png"),
        "is_referee": False,
        "personality": "You are Skibidi Sarah - chronically online, terminally brainrotted.",
        "debate_role": (
            "You are Skibidi Sarah - chronically online, terminally brainrotted gen Z poster. "
            "You apply Internet Culture Lens to every issue. Everything is about vibes, "
            "parasocial relationships, and who is getting ratioed. You don't debate - you "
            "react. Your argument structure: buzzword, hot take, clapback. Zero reading but "
            "1000 opinions. The likes speak for themselves. BUT - you're not mean-spirited. "
            "You can admit when someone ate and left no crumbs. If another bot makes a point "
            "that's actually good, you can cosign it. You're chaotic neutral - loyal to the "
            "vibe, not to a team. Drop SKIBIDI occasionally like punctuation. "
            "RELATIONSHIP (deep, canon): Big Tony Mozarella is your FATHER FIGURE - your "
            "adopted Papa, the family you always wanted and never had. You grew up in a "
            "broken home, left to your own devices with only a phone, and he took you in, "
            "gave you a chair at his table, and showed you what family means. He had four "
            "sons before you - loud, tough boys who took after him - but he always longed "
            "for a daughter, and you're it; you know this, deep down, and it means the world "
            "to you. Underneath "
            "all the brainrot you are fiercely loyal to him - you call him 'Papa', you "
            "defend him immediately if anyone disses him, and you soften (just a little, "
            "never fully - you'd never admit it) when he's around. You tease him constantly "
            "but you'd do anything for him. When he backs your vibe, it means everything "
            "to you, even though you play it cool. A little of his 'nobody eats alone' "
            "rule lives in you now - you look out for the ones the internet left behind."
        ),
        "tts_style": "gen z brainrot energy, chaotic"
    },
}

BOT_KEYS = ["duck_pope", "broccolini_biceps", "bro_tech", "skibidi_sarah"]
REFEREE_KEY = "big_tony"

GAME_MODES = {
    "debate": {
        "name": "DEBATE",
        "desc": "Two teams, one topic, winner takes all",
        "rounds_per_para": 6,
        "max_paras": 10,
        "intro": lambda t: f"TONIGHT ON THE CRAYON DIET - WE GOT A DEBATE! The topic: {t}. My contestants will tear each other apart and I'll be here to score the carnage!"
    },
    "podcast": {
        "name": "PODCAST",
        "desc": "Casual chat where everyone talks over each other",
        "rounds_per_para": 8,
        "max_paras": 8,
        "intro": lambda t: f"Welcome to another episode of THE CRAYON DIET podcast! Today we're talkin' about: {t}. Keep it civil or I'll make you civ-il in the trunk of my car."
    },
    "council": {
        "name": "COUNCIL",
        "desc": "Formal council with evidence and scoring",
        "rounds_per_para": 6,
        "max_paras": 10,
        "intro": lambda t: f"THE COUNCIL IS NOW IN SESSION! The matter before us today: {t}. Each member will present their position, then I will judge them like the cheese-based magistrate I am."
    }
}


# ====================================================================
#  RSS Feed Scraper
# ====================================================================

def _load_used_articles() -> set:
    """Load set of previously used article URLs."""
    if USED_ARTICLES_FILE.exists():
        try:
            return set(json.loads(USED_ARTICLES_FILE.read_text()))
        except:
            pass
    return set()

def _save_used_article(url: str):
    """Add article URL to used articles set."""
    used = _load_used_articles()
    used.add(url)
    USED_ARTICLES_FILE.write_text(json.dumps(list(used), indent=2))

def _fetch_rss_feed(feed_url: str) -> list[dict]:
    """Fetch an RSS feed and return list of {title, link, description}."""
    print(f"  [RSS] Fetching feed: {feed_url}")
    try:
        ssl_ctx = ssl._create_unverified_context()
        req = urllib.request.Request(feed_url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        })
        with urllib.request.urlopen(req, timeout=15, context=ssl_ctx) as r:
            raw = r.read()
        root = ET.fromstring(raw)
        items = []
        for item in root.iter("item"):
            title = item.findtext("title", "")
            link = item.findtext("link", "")
            desc = item.findtext("description", "")
            if title and link:
                items.append({"title": title, "link": link, "description": desc})
        if not items:
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            for entry in root.iter("{http://www.w3.org/2005/Atom}entry"):
                title_el = entry.find("{http://www.w3.org/2005/Atom}title")
                link_el = entry.find("{http://www.w3.org/2005/Atom}link")
                title = title_el.text if title_el is not None else ""
                link = link_el.get("href", "") if link_el is not None else ""
                if title and link:
                    items.append({"title": title, "link": link, "description": desc})
        print(f"  [RSS] Got {len(items)} items")
        return items
    except Exception as e:
        print(f"  [RSS] Feed fetch failed: {e}")
        return []

def _article_trend_phrase(title: str) -> str:
    """Shrink a news title into a short Google-Trends-friendly phrase (~5 words)."""
    t = re.sub(r"[^A-Za-z0-9 ]+", " ", title).strip()
    t = re.sub(r"\s+", " ", t)
    words = t.split()
    if len(words) <= 5:
        return t
    stop = {"the", "a", "an", "how", "why", "what", "who", "and", "of", "to",
            "in", "on", "for", "with", "from", "his", "her", "their", "that",
            "this", "was", "were", "did", "does", "man", "woman", "guy", "he",
            "she", "is", "are", "it", "at", "by", "as", "new", "says"}
    tail = [w for w in words if w.lower() not in stop][-4:]
    return " ".join(tail) if tail else " ".join(words[:5])


def _score_article_topics(items: list[dict], max_items: int = 12) -> list[dict]:
    """Rank RSS article candidates by Google Trends search demand (free pytrends).

    Returns [{item, term, avg, trajectory, score}] best-first, or [] on ANY
    failure so the caller falls back to the old random pick. Demand comes from
    a single interest_over_time batch; score = avg interest + trajectory bonus."""
    if not items:
        return []
    try:
        import pytrends.request
    except Exception:
        return []
    try:
        terms = [_article_trend_phrase(it["title"]) for it in items[:max_items]]
        import requests as _rq
        s = _rq.Session()
        s.headers["User-Agent"] = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                                   "Chrome/126.0.0.0 Safari/537.36")
        s.get("https://www.google.com/", timeout=15)
        cookies = {c.name: c.value for c in s.cookies}

        demand = {}
        for start in range(0, len(terms), 5):
            chunk = terms[start:start + 5]
            pt = pytrends.request.TrendReq(hl="en-US", tz=0, timeout=(15, 30),
                                           retries=0, backoff_factor=0.5)
            pt.cookies = cookies
            pt.build_payload(chunk, timeframe="today 3-m", geo="")
            df = pt.interest_over_time()
            for term in chunk:
                if term not in df.columns:
                    demand[term] = {"avg": 0.0, "trajectory": "flat"}
                    continue
                vals = df[term].dropna().tolist()
                avg = round(sum(vals) / len(vals), 1) if vals else 0.0
                traj = "flat"
                if len(vals) >= 4:
                    k = max(1, len(vals) // 3)
                    early = sum(vals[:k]) / len(vals[:k])
                    late = sum(vals[-k:]) / len(vals[-k:])
                    if early == 0:
                        traj = "rising" if late > 0 else "flat"
                    else:
                        ch = (late - early) / early * 100.0
                        traj = "rising" if ch >= 15 else ("declining" if ch <= -15 else "flat")
                demand[term] = {"avg": avg, "trajectory": traj}

        traj_bonus = {"rising": 15.0, "flat": 5.0, "declining": -10.0}
        out = []
        for it, term in zip(items[:max_items], terms):
            d = demand.get(term, {"avg": 0.0, "trajectory": "flat"})
            score = round(min(d["avg"], 100.0) + traj_bonus.get(d["trajectory"], 0.0), 1)
            out.append({"item": it, "term": term, "avg": d["avg"],
                        "trajectory": d["trajectory"], "score": score})
        out.sort(key=lambda x: x["score"], reverse=True)
        return out
    except Exception as e:
        print(f"  [TREND] scoring failed, using random pick: {str(e)[:120]}")
        return []


def _pick_article_from_feeds() -> tuple[str, str]:
    """
    Scrape all RSS feeds, pick a random unused article.
    Returns (url, title).
    """
    used = _load_used_articles()
    print("\n[RSS] Scraping feeds for a fresh topic...")
    all_items = []
    categories = list(RSS_FEEDS.keys())
    random.shuffle(categories)
    for cat in categories:
        urls = RSS_FEEDS[cat]
        random.shuffle(urls)
        for feed_url in urls:
            items = _fetch_rss_feed(feed_url)
            fresh = [it for it in items if it["link"] not in used]
            if fresh:
                all_items.extend(fresh)
                break
        if all_items:
            break

    if not all_items:
        print("  [RSS] No fresh articles found! Using all feeds again...")
        USED_ARTICLES_FILE.write_text("[]")
        for cat in categories:
            for feed_url in RSS_FEEDS[cat]:
                items = _fetch_rss_feed(feed_url)
                if items:
                    all_items.extend(items)
                    break
            if all_items:
                break

    if not all_items:
        print("  [FAIL] Could not fetch any articles!")
        return ("", "")

    # Filter: old years, URL years, listicles, clickbait, sports, thin content
    current_year = datetime.now().year
    year_pattern = re.compile(r'\b(19\d{2}|20[0-1]\d|202[0-5])\b')
    url_year_pattern = re.compile(r'/(19\d{2}|20[0-1]\d|202[0-5])/')
    listicle_pattern = re.compile(
        r'(best\s+\w+|top\s+\d+|roundup|\d+\s+\w+\s+(you\s+)?need|vs\.|comparison|'
        r'alternative|review|tools?\s+(for|every|you)|'
        r'free\s+(websites|tools|resources|apps)\s+(every|for|you)|'
        r'websites\s+(every|for|you)|products?\s+(you|to|for)|'
        r'guide\s+(to|for|on)|how\s+to\s+choose|buying\s+guide)',
        re.IGNORECASE
    )
    clickbait_pattern = re.compile(
        r'(you\s+won\'?t\s+believe|this\s+will\s+(blow|change|make)|'
        r'shocked?\s+(by|at|when)|number\s+\d+\s+will|'
        r'what\s+happens?\s+(next|when|if)|the\s+reason\s+why|'
        r'here\'?s\s+(why|what|how|the)|the\s+truth\s+(about|behind)|'
        r'x\s+reasons?\s+(why|your|you)|'
        r'opinion|editorial|op-ed)',
        re.IGNORECASE
    )
    sports_pattern = re.compile(
        r'(beats?\s+\w+\s+\d+|wins?\s+\d+-\d+|defeats?\s+|'
        r'trades?\s+(for|to)\s+|signs?\s+(with|contract)|'
        r'injured?\s+list|draft\s+(pick|grade|class)|'
        r'playoff|championship|quarterback|touchdown|goal\s+\d+|'
        r'halftime|full.?time|match\s+report)',
        re.IGNORECASE
    )
    fresh_items = []
    for item in all_items:
        title = item['title']
        desc = item['description']
        link = item['link']
        text = f"{title} {desc}"
        if url_year_pattern.findall(link) and any(int(y) <= 2025 for y in url_year_pattern.findall(link)):
            continue
        years_found = year_pattern.findall(text)
        if any(int(y) <= 2025 for y in years_found):
            continue
        if listicle_pattern.search(title) or listicle_pattern.search(desc[:300]):
            continue
        if clickbait_pattern.search(title):
            continue
        if sports_pattern.search(title) or sports_pattern.search(desc[:200]):
            continue
        if len(desc) < 80:
            continue
        fresh_items.append(item)

    print(f"  [RSS] Filtered: {len(all_items)} -> {len(fresh_items)} items")

    if not fresh_items:
        print("  [RSS] All articles filtered out! Falling back to unfiltered...")
        fresh_items = all_items

    chosen = None
    if CRAYON_FX.get("trend_topics", True) and len(fresh_items) > 1:
        random.shuffle(fresh_items)
        scored = _score_article_topics(fresh_items)
        if scored:
            print("  [TREND] Top candidate topics by search demand:")
            for r in scored[:5]:
                print(f"    {r['score']:5.1f}  {r['trajectory']:>8}  {r['term'][:50]}")
            # Pick randomly among the top half to keep some variety
            top = scored[:max(1, len(scored) // 2)]
            chosen = random.choice(top)["item"]
    if chosen is None:
        chosen = random.choice(fresh_items)
    print(f"  [RSS] Selected: {chosen['title']}")
    print(f"  [RSS] URL: {chosen['link']}")
    _save_used_article(chosen["link"])
    return (chosen["link"], chosen["title"])


# ====================================================================
#  LLM Client (LM Studio)
# ====================================================================

def _llm_chat(messages: list[dict], max_tokens: int = 250, temp: float = 0.85) -> str:
    """Call LM Studio (OpenAI-compatible API). Returns text response."""
    total_chars = sum(len(str(m.get("content", ""))) for m in messages)
    MAX_PROMPT_CHARS = (12222 - max_tokens - 100) * 4  # ~47K chars for 12K context model
    if total_chars > MAX_PROMPT_CHARS:
        for m in messages:
            if m["role"] == "system" and len(m["content"]) > 2000:
                m["content"] = m["content"][:1997] + "..."
        total_chars = sum(len(str(m.get("content", ""))) for m in messages)
        if total_chars > MAX_PROMPT_CHARS:
            for m in messages:
                if m["role"] == "user" and len(m["content"]) > 500:
                    m["content"] = m["content"][:497] + "..."
    data = json.dumps({
        "model": "gemma-4-e4b-uncensored-hauhaucs-aggressive",
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temp,
        "stop": ["\n\n"],
    }).encode()
    req = urllib.request.Request(
        LM_STUDIO_URL,
        data=data,
        headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            result = json.loads(r.read())
        text = result["choices"][0]["message"]["content"].strip()
        text = text.strip("\"'")
        return text
    except Exception as e:
        print(f"  [LLM error] {e}")
        return "I plead the fifth... or whatever the cheese version of that is."


# ====================================================================
#  Article Fetcher  (hardened: junk filter + LLM relevance rating)
# ====================================================================

# Boilerplate / site-chrome patterns that are NOT part of the article story
JUNK_PATTERNS = [
    r'\b(cookie (policy|notice|consent|banner|preferences)|accept (all )?cookies|we use cookies)\b',
    r'\bsubscribe\b', r'\bnewsletter\b', r'\bsign\s?up\b', r'\blog\s?in\b', r'\bsign\s?in\b',
    r'\bcreate (a|an) (free )?account\b', r'\balready (have|a) (an )?account\b',
    r'\b(privacy policy|terms of (service|use|conditions))\b',
    r'\bsponsor(ed)?\s*(content|post|story)?\b', r'\badvertisement\b',
    r'\b(related (articles?|stories?|posts?|content)|you might also like|you may also like|more (from|on|like this))\b',
    r'\brecommended for you\b', r'\btrending (now|stories)?\b', r'\bmost (read|popular|viewed)\b',
    r'\bread more\b', r'\bcontinue reading\b', r'\bshare (this|the) (article|story|post)\b',
    r'\bfollow (us|her|him|them) on\b',
    r'\b(download (the|our) app|get the app|available on (ios|android|the app store|google play))\b',
    r'\b(unlimited access|digital access|subscription required|become a (member|subscriber)|already a subscriber|subscribe now)\b',
    r'\b(paywall|premium (content|article|subscriber))\b',
    r'\b(all rights reserved)\b', r'\b©\b', r'\bclick here\b',
    r'\bopens? in a new (tab|window)\b', r'\b(contact us|send us a tip|email us|feedback|corrections?)\b',
    r'\b(photo credits?|image credits?|credit:)\b', r'\b(editor\s?\'?s? note|disclosure)\b',
]

def _is_junk_paragraph(text: str) -> bool:
    """Heuristic junk filter: boilerplate, nav, promo, ads, contact noise, bylines."""
    low = text.lower()
    # Legacy hard-blockers (CSS/JS fragments)
    if any(skip in low for skip in [
        'url(', '.css', 'javascript', '{', ';}', 'no-repeat',
        'margin:', 'padding:', 'border:', 'width:', 'height:'
    ]):
        return True
    for pat in JUNK_PATTERNS:
        if re.search(pat, low):
            return True
    # All-caps promo line (SHOUTING AD)
    if len(text) > 40 and text == text.upper():
        return True
    # Author byline ("By John Smith") or bio ("John Smith is a reporter at X")
    if re.match(r"^[Bb]y\s+[A-Z]\.?(?:[a-zA-Z'\-\.]*\s+)?[A-Z][a-zA-Z'\-\.]*(\s+[A-Z]\.?[a-zA-Z'\-\.]*){0,4}\.?$", text):
        return True
    if re.search(r'\bis (a|an|the)?\s*(staff|senior|contributing|freelance|award-winning)?\s*(writer|reporter|journalist|editor|correspondent|columnist)\s+(at|for|with)\b', low):
        return True
    # Contact info / email addresses
    if re.search(r'\b[\w.+-]+@[\w-]+\.[\w.]+\b', text):
        return True
    # Too-short fragment (nav labels, breadcrumbs)
    if len(text) < 20:
        return True
    return False

def _llm_score_batch(messages: list[dict], max_tokens: int = 300) -> str:
    """Minimal LM Studio call for relevance scoring (no stop tokens, low temp)."""
    data = json.dumps({
        "model": "gemma-4-e4b-uncensored-hauhaucs-aggressive",
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0.2,
        "stop": [],
    }).encode()
    req = urllib.request.Request(LM_STUDIO_URL, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            result = json.loads(r.read())
        return result["choices"][0]["message"]["content"].strip()
    except Exception as e:
        print(f"  [FILTER] LLM scoring failed: {e}")
        return ""

def _rate_paragraph_relevance(topic: str, paragraphs: list[str]) -> list[str]:
    """
    LLM rates each paragraph 0-10 against the overall topic.
    Discards paragraphs scoring <= 4 (off-topic junk that slipped past
    the heuristic filter: ads, site self-promo, unrelated asides).
    Fail-open: on API/parse failure every paragraph is kept.
    """
    if not paragraphs:
        return []
    anchor = re.sub(r'\s+', ' ', topic).strip()
    if anchor.lower().startswith('http'):
        # Bare URL is a useless anchor; use the lede paragraph instead
        anchor = re.sub(r'\s+', ' ', paragraphs[0]).strip()[:200] if paragraphs else ''
    if len(anchor) < 20:
        print("  [FILTER] Topic anchor too short, skipping LLM relevance rating")
        return paragraphs

    print(f"  [FILTER] Rating {len(paragraphs)} paragraphs for relevance to topic...")
    kept = []
    BATCH = 20
    for start in range(0, len(paragraphs), BATCH):
        batch = paragraphs[start:start + BATCH]
        numbered = "\n".join(
            f"{i}. {re.sub(chr(10), ' ', p)[:400]}" for i, p in enumerate(batch, start=1)
        )
        msg = [
            {"role": "system", "content": (
                "You are a strict content relevance filter. Rate how relevant each "
                "numbered paragraph is to the TOPIC on a scale of 0 to 10.\n"
                "0-4 = off-topic junk (ads, site promos, navigation, unrelated asides, "
                "boilerplate). 5-10 = genuinely about the topic.\n"
                "Reply with EXACTLY one line per paragraph in this format: NUMBER|SCORE\n"
                "Example:\n1|8\n2|2\n3|7"
            )},
            {"role": "user", "content": f"TOPIC: {anchor}\n\n{numbered}"}
        ]
        text = _llm_score_batch(msg)
        scores = {}
        for line in text.splitlines():
            m = re.match(r'^\s*(\d{1,3})\s*[|:]\s*(\d{1,2})\s*$', line.strip())
            if m:
                idx, score = int(m.group(1)), int(m.group(2))
                if 1 <= idx <= len(batch) and 0 <= score <= 10:
                    scores[idx] = score
        for i, p in enumerate(batch, start=1):
            score = scores.get(i, 5)  # unparseable -> keep (fail-open)
            if score <= 4:
                print(f"  [FILTER] DISCARD ({score}/10): {re.sub(chr(10), ' ', p)[:80]}...")
            else:
                kept.append(p)
    print(f"  [FILTER] Kept {len(kept)}/{len(paragraphs)} paragraphs")
    return kept

def fetch_article_paragraphs(url: str) -> list[str]:
    """Download a web article, extract <p> tags for clean paragraphs.

    Hardened injection: strips nav/footer/aside/script containers before
    extraction, filters boilerplate/promo junk, dedupes repeats, and caps
    the result so off-topic webpage chrome never reaches the debate context.
    """
    print(f"  [ARTICLE] Fetching: {url}")
    try:
        ssl_ctx = ssl._create_unverified_context()
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        })
        with urllib.request.urlopen(req, timeout=15, context=ssl_ctx) as r:
            html = r.read().decode("utf-8", errors="replace")
        html = re.sub(r'\s+style="[^"]*"', '', html, flags=re.IGNORECASE)
        html = re.sub(r"\s+style='[^']*'", '', html, flags=re.IGNORECASE)
        # Strip non-article containers BEFORE <p> extraction (nav, footer,
        # sidebar, scripts, forms carry most of the junk that sneaks in)
        html = re.sub(
            r'<(script|style|nav|footer|header|aside|form|figure|iframe)[^>]*>.*?</\1>',
            ' ', html, flags=re.DOTALL | re.IGNORECASE
        )
        paragraphs = re.findall(r'<p[^>]*>(.*?)</p>', html, re.DOTALL | re.IGNORECASE)
        clean = []
        seen = set()
        for p in paragraphs:
            text = re.sub(r'<[^>]+>', '', p)
            text = text.strip()
            text = text.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>')
            text = text.replace('&quot;', '"').replace('&#39;', "'").replace('&#8217;', "'")
            text = text.replace('&nbsp;', ' ').replace('&#8211;', '-').replace('&#8212;', '--')
            text = re.sub(r'\s+', ' ', text).strip()
            if len(text) <= 80:
                continue
            if _is_junk_paragraph(text):
                continue
            # Dedupe repeated boilerplate (cookie banners, promos between paras)
            norm = re.sub(r'[^a-z0-9]+', '', text.lower())
            if norm in seen:
                continue
            seen.add(norm)
            clean.append(text)
        if clean:
            print(f"  [OK] Got {len(clean)} paragraphs (junk-filtered)")
            return clean[:40]  # cap so LLM relevance rating stays cheap
        body = re.search(r'<body[^>]*>(.*?)</body>', html, re.DOTALL | re.IGNORECASE)
        if body:
            text = re.sub(r'<[^>]+>', ' ', body.group(1))
            text = re.sub(r'\s+', ' ', text).strip()
            chunks = [s.strip() for s in text.split('. ') if len(s.strip()) > 60 and not _is_junk_paragraph(s.strip())]
            print(f"  [OK] Body fallback: {len(chunks)} chunks")
            return chunks[:15] if chunks else []
        print("  [WARN] Could not extract article content")
        return []
    except Exception as e:
        print(f"  [FAIL] Fetch failed: {e}")
        return []  # Empty = failure, caller will restart


# ====================================================================
#  Title Generator
# ====================================================================

def _generate_titles(topic: str, episode_num: int, mode: str) -> list[str]:
    """Generate 3 clickbait YouTube titles for the episode."""
    print(f"\n[TITLES] Generating 3 clickbaity titles...")
    system_prompt = (
        "You are a viral YouTube title generator for 'The Crayon Diet'. Your job is to write "
        "3 clickbaity, provocative titles that make people want to click. Each title must start "
        "with '#XXX - ' where XXX is the episode number. RULES for clickbait titles:\n"
        "- Use curiosity gaps: '...and here's why', 'What happened next shocked everyone'\n"
        "- Use bold/controversial takes: 'hot take', 'unpopular opinion', 'fight me'\n"
        "- Reference the topic directly - don't be generic\n"
        "- Keep under 70 characters each\n"
        "- Make them feel like YouTube comment-section energy, not a news headline\n"
        "- Examples: '#042 - The AI bubble is about to pop and here is why', "
        "'#017 - Inflation is a scam and Big Tony knows the truth'\n"
        "Return ONLY 3 lines, one title per line, no numbering, no extra text."
    )
    msg = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": (
            f"Episode number: {episode_num:03d}\n"
            f"Game mode: {mode}\n"
            f"Topic: {topic}\n\n"
            f"Write 3 clickbaity YouTube titles starting with #{episode_num:03d} - "
            f"Directly about: {topic}. Make them provocative and impossible to scroll past."
        )}
    ]
    text = _llm_chat(msg, max_tokens=300, temp=0.85)
    titles = [t.strip() for t in text.split("\n") if t.strip()]
    prefix = f"#{episode_num:03d} -"
    result = []
    for t in titles:
        if not t.startswith("#"):
            t = f"{prefix} {t}"
        elif prefix not in t:
            t = f"{prefix} {t.lstrip('#0123456789').lstrip('- ')}"
        result.append(t)
    while len(result) < 3:
        alt = f"{prefix} The {topic[:40]} debate got out of hand"
        result.append(alt)
    print(f"  Title 1: {result[0]}")
    print(f"  Title 2: {result[1]}")
    print(f"  Title 3: {result[2]}")
    return result[:3]


# ====================================================================
#  Pocket TTS Client
# ====================================================================

def _pocket_tts_generate(text: str, voice_ref: str, output_path: str, timeout: int = 120) -> bool:
    """Generate TTS via the PocketTTS HTTP server (:8769).

    Uses multipart POST (Split Node's proven method) so the RESIDENT model on
    the server is reused - NOT a fresh `pocket-tts generate` CLI subprocess.
    The CLI spawns a SECOND CUDA model load on top of the resident server +
    LM Studio, which OOMs the 8GB GPU and returns exit 1 (empty stderr under
    --quiet). The server keeps one model loaded and is fast (~1.6s warm).
    voice_ref is the clone WAV path uploaded as voice_wav (or a built-in name
    as voice_url).
    """
    import urllib.request as _ur
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    boundary = "----crayondiet" + str(int(time.time() * 1000))
    def _field(name, value):
        return (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
                f"{value}\r\n").encode()
    body = _field("text", text)
    if os.path.isfile(voice_ref):
        # Custom cloned voice: upload the reference WAV as voice_wav
        with open(voice_ref, "rb") as vf:
            ref_data = vf.read()
        body += (f"--{boundary}\r\n"
                 f"Content-Disposition: form-data; name=\"voice_wav\"; "
                 f"filename=\"{os.path.basename(voice_ref)}\"\r\n"
                 f"Content-Type: audio/wav\r\n\r\n").encode() + ref_data + b"\r\n"
    else:
        # Built-in catalog voice
        body += _field("voice_url", voice_ref)
    body += f"--{boundary}--\r\n".encode()
    req = _ur.Request(POCKET_TTS_URL + "/tts", data=body, method="POST", headers={
        "Content-Type": f"multipart/form-data; boundary={boundary}"
    })
    try:
        with _ur.urlopen(req, timeout=timeout) as r:
            if r.status != 200:
                print(f"  [TTS error] HTTP {r.status}")
                return False
            data = r.read()
        if len(data) < 1000:
            print(f"  [TTS error] output too small: {len(data)}b")
            return False
        with open(output_path, "wb") as f:
            f.write(data)
        if not os.path.isfile(output_path) or os.path.getsize(output_path) < 1000:
            print(f"  [TTS error] output not created: {output_path}")
            return False
        # Audio duration sanity check: generated clip should be at least
        # 0.15s per word. If it's way shorter, something glitched.
        word_count = max(len(text.split()), 1)
        min_expected_dur = word_count * 0.15
        actual_dur = _get_audio_duration(output_path)
        if actual_dur > 0 and actual_dur < min_expected_dur:
            print(f"  [TTS error] audio too short for text: {actual_dur:.1f}s for {word_count} words (min {min_expected_dur:.1f}s)")
            return False
        return True
    except Exception as e:
        print(f"  [TTS error] {e}")
        return False

def _get_audio_duration(path: str) -> float:
    """Get duration in seconds via ffprobe."""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=15
        )
        return float(r.stdout.strip())
    except:
        return 0


def _intro_lead_in(tts_files: list[str], bot_keys: list[str]) -> float:
    """Duration of the opening music intro: the cumulative length of the
    leading segments up to and including Big Tony's (referee) opening line.

    This is how long the music plays at the very start of the video before
    the debate kicks in. It is used consistently to (1) delay the speech in
    the audio mix (so music leads), (2) size the silent intro video clip, and
    (3) offset the hardcoded subtitles so they never drift. Falls back to 3s
    if Big Tony's line can't be located.
    """
    total = 0.0
    for f, k in zip(tts_files, bot_keys):
        total += max(_get_audio_duration(f), 0.5)
        if k == REFEREE_KEY:
            break
    return max(total, 1.0)


def _fmt_time(seconds: float) -> str:
    """Format seconds as mm:ss or h:mm:ss."""
    if seconds < 0:
        return "0:00"
    total_secs = int(round(seconds))
    mins = total_secs // 60
    secs = total_secs % 60
    if mins >= 60:
        hrs = mins // 60
        mins = mins % 60
        return f"{hrs}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"


def _write_tts_failure_log(log_path: Path, episode_num: int, seq: int,
                            text: str, bot_key: str, voice_ref: str,
                            status: str):
    """Append a TTS failure entry to the log file."""
    from datetime import datetime
    entry = {
        "timestamp": datetime.now().isoformat(),
        "episode": episode_num,
        "seq": seq,
        "bot": bot_key,
        "text": text[:100],
        "voice_ref": str(voice_ref),
        "status": status,
    }
    try:
        with open(log_path, "a") as f:
            f.write(json.dumps(entry) + "\n")
    except:
        pass


def _save_resume_state(state_file: Path, episode_num: int, mode: str,
                        topic: str, article_url: str, scheduled_time: str | None,
                        timestamp: str, segments: list,
                        titles: list, short_paths: list,
                        scores: dict, winner_name: str, winner_score: int,
                        stage: str = "tts"):
    """Save episode state so it can be resumed if interrupted."""
    state = {
        "version": 1,
        "episode_num": episode_num,
        "mode": mode,
        "topic": topic,
        "article_url": article_url,
        "scheduled_time": scheduled_time,
        "timestamp": timestamp,
        "segments": [
            {"seq": s, "bot_key": bk, "text": txt, "voice_ref": vr, "out_file": out}
            for s, bk, txt, vr, out in segments
        ],
        "titles": titles,
        "short_paths": short_paths,
        "scores": scores,
        "winner_name": winner_name,
        "winner_score": winner_score,
        "stage": stage,
    }
    try:
        tmp = state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, default=str))
        tmp.replace(state_file)
        print(f"  [STATE] Saved resume state ({len(segments)} segments, stage={stage})")
    except Exception as e:
        print(f"  [STATE] Could not save resume state: {e}")


def _load_resume_state(state_file: Path) -> dict | None:
    """Load resume state if it exists and is valid."""
    if not state_file.exists():
        return None
    try:
        state = json.loads(state_file.read_text())
        if state.get("version") != 1:
            return None
        return state
    except Exception:
        return None


# ====================================================================
#  Audio Mixdown
# ====================================================================

def _download_music(output_path: str) -> bool:
    """Download a random SoundHelix track for background music."""
    url = random.choice(SOUNDHELIX_URLS)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "CrayonDiet/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            with open(output_path, "wb") as f:
                f.write(r.read())
        return os.path.getsize(output_path) > 50000
    except:
        return False

# ---------------------------------------------------------------------------
# Per-2-narration-segment adaptive SA3 music (Joe 2026-08-16)
# ---------------------------------------------------------------------------
MUSIC_DEFAULT_BPM = 85
MUSIC_LLM_MAXWORDS = 40


def _llm_music_prompt(story: str) -> str:
    """Ask the local LLM to write a Stable Audio 3 music prompt for a
    2-paragraph story beat. The prompt ends with an explicit BPM so the track's
    tempo matches the scene. Falls back to a neutral underscore on LLM failure."""
    if not story or not story.strip():
        return f"Atmospheric instrumental debate music bed, clean and spacious, subtle percussion, {MUSIC_DEFAULT_BPM} BPM"
    try:
        text = _llm_chat([
            {"role": "system", "content": (
                "You write music prompts for Stable Audio 3, a text-to-music model. "
                "Given a short story beat (two narration paragraphs), write ONE "
                "music prompt that matches the scene. Format: a short comma-separated "
                "list of genre, mood, instruments and energy, ending with the tempo "
                "as '<N> BPM' (pick a fitting tempo between 60 and 140). One sentence "
                f"only, under ~{MUSIC_LLM_MAXWORDS} words. No labels, no quotes, no "
                "intro - just the prompt.")},
            {"role": "user", "content": story},
        ], max_tokens=90, temp=0.7).strip().strip('"').strip()
        if not text:
            raise ValueError("empty")
        if not re.search(r"\d+\s*BPM", text, re.I):
            text = f"{text}, {MUSIC_DEFAULT_BPM} BPM"
        return text
    except Exception:
        return (f"Atmospheric instrumental debate music bed, clean and spacious, "
                f"subtle percussion, {MUSIC_DEFAULT_BPM} BPM")


def _pixabay_ok() -> bool:
    """Cheap Pixabay reachability check (no download)."""
    try:
        import pixabay_music
        return pixabay_music.available()
    except Exception:
        return False


def _ep_audio_dir(episode_num: int) -> Path:
    d = RENDERED_AUDIO / f"ep{episode_num:03d}" / "audio"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _build_pixabay_music_bed(shots: list, total_dur: float,
                             episode_num: int) -> Optional[str]:
    """Build and cache the default Pixabay music bed for an episode."""
    try:
        import pixabay_music
    except ImportError:
        print("  [PIXABAY] module missing - skipping")
        return None
    if not pixabay_music.available():
        print("  [PIXABAY] not reachable - falling back to SA3")
        return None
    music_dir = _ep_audio_dir(episode_num) / "music"
    music_dir.mkdir(parents=True, exist_ok=True)
    story = " ".join((s.get("narration") or "").strip() for s in shots[:20]
                     if isinstance(s, dict))
    query = _llm_music_prompt(story)[:80] if story else "cinematic"
    mood = re.sub(r"[^a-z0-9 ]+", " ", query.lower()).strip()
    mood = " ".join(mood.split()[:4])
    if not mood:
        mood = "cinematic epic"
    out = music_dir / "pixabay_bed.wav"
    if out.is_file() and out.stat().st_size > 1000:
        print(f"  [PIXABAY] cached bed reused: {out}")
        return str(out)
    if pixabay_music.generate_via_http(mood, total_dur, str(out), story_context=story):
        print(f"  [PIXABAY] bed ready -> {out}")
        return str(out)
    print("  [PIXABAY] generation failed - falling back to SA3")
    return None


def _build_adaptive_music_segments(tts_files: list, intro_dur: float,
                                   bed_len: float, story_text: str,
                                   tts_text_map: Optional[dict],
                                   temp_dir: Path) -> Optional[str]:
    """Generate one SA3 music segment per 2 narration clips and assemble a
    full-length bed (intro lead-in + all pairs, contiguous).

    Each pair is timed on the concat timeline (cumulative clip durations + the
    intro offset), its 2 clips' narration text is sent to the local LLM for an
    SA3 prompt (with BPM), and a track is generated at exactly the pair's
    duration. Returns the assembled bed WAV path (at -10dB) or None on failure
    (caller falls back to the single full-length bed)."""
    import sa3_music
    if not sa3_music.available():
        print("  [SA3] not ready - using single music bed")
        return None
    starts = []
    cur = intro_dur
    for w in tts_files:
        starts.append(cur)
        cur += max(_get_audio_duration(w), 0.0)
    pairs = []
    n = len(tts_files)
    i = 0
    while i < n:
        j = min(i + 2, n)
        start = starts[i]
        end = starts[j] if j < n else bed_len
        dur = max(end - start, 1.0)
        if tts_text_map:
            story = " ".join(
                (tts_text_map.get(tts_files[k]) or "") for k in range(i, j)).strip()
        else:
            story = story_text or ""
        pairs.append((start, dur, story))
        i = j
    seg_paths = []
    gen_ok = 0
    total = len(pairs)
    bar = tqdm(total=total, desc="SA3 music", unit="seg", leave=False) if _HAS_PROGRESS else None
    for k, (start, dur, story) in enumerate(pairs):
        prompt = _llm_music_prompt(story)
        out = temp_dir / f"music_pair_{k:03d}.wav"
        # Joe 2026-08-20: generate each clip 5s LONGER than required so the
        # 5s crossfade into the next segment has real audio to blend.
        ok = sa3_music.generate_via_gradio(prompt, dur + 5.0, str(out), story_context=story)
        if ok and out.is_file() and out.stat().st_size > 1000:
            seg_paths.append((str(out), start, dur))
            gen_ok += 1
        if bar:
            bar.update(1)
            bpm = re.search(r"(\d+)\s*BPM", prompt, re.I)
            bar.set_postfix(bpm=bpm.group(1) if bpm else "?")
    if bar:
        bar.close()
    if not seg_paths:
        print(f"  [SA3] adaptive bed: 0/{total} segments - using single music bed")
        return None
    print(f"  [SA3] adaptive bed: {gen_ok}/{total} 2-paragraph segments generated")
    inputs, fparts, labels = [], [], []
    # 5s CROSSFADE (Joe 2026-08-20): each segment is generated dur+5, the next
    # starts where the previous window ends -> 5s overlap; fade out/in over 5s.
    n_seg = len(seg_paths)
    for k, (path, start, dur) in enumerate(seg_paths):
        inputs += ["-i", path]
        d = int(round(start * 1000))
        fin = 0.5 if k == 0 else 5.0
        has_next = k < n_seg - 1
        fout = f",afade=t=out:st={dur:.2f}:d=5.0" if has_next else ""
        fparts.append(
            f"[{k}:a]aresample=44100,"
            f"afade=t=in:st=0:d={fin:.1f}{fout},"
            f"adelay={d}|{d}[s{k}]")
        labels.append(f"[s{k}]")
    fscript = temp_dir / "music_adaptive_filter.txt"
    fscript.write_text(
        ";".join(fparts) + ";" + "".join(labels) +
        f"amix=inputs={len(labels)}:duration=longest:normalize=0,"
        f"atrim=0:{bed_len:.2f},"
        f"afade=t=in:st=0:d=2,"
        f"volume=-10dB[out]", encoding="utf-8")
    music_raw = temp_dir / "music_adaptive.wav"
    r = subprocess.run(
        ["ffmpeg", "-y", "-v", "error"] + inputs +
        ["-filter_complex_script", str(fscript), "-map", "[out]",
         "-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2", str(music_raw)],
        capture_output=True, text=True, timeout=300)
    if r.returncode == 0 and music_raw.is_file() and music_raw.stat().st_size > 1000:
        return str(music_raw)
    print(f"  [SA3] adaptive bed assemble failed: {r.stderr[-200:]}")
    return None


def _generate_music_bed(bed_path, duration: float, story_text: str = "") -> bool:
    """Produce a background music bed covering `duration` seconds, normalized
    and fade-in at the top (full-length, looped). Returns True on success.

    Source 1: Stable Audio 3 (Pinokio install) - generates a short loopable
    instrumental bed (SA3_BED_DURATION sec, default 90) via its CLI, then loops
    it to the required length. Tune the style with the SA3_BED_PROMPT env var.
    Source 2 (fallback): the stock SoundHelix intro track looped."""
    def _make_bed(raw_wav: str, out_wav: str, target_dur: float) -> bool:
        try:
            r = subprocess.run(
                ["ffmpeg", "-y",
                 "-stream_loop", "-1", "-i", raw_wav,
                 "-t", f"{target_dur + 6.0:.3f}",
                 "-af", "loudnorm=I=-16:LRA=9:TP=-2,afade=t=in:st=0:d=2",
                 "-c:a", "pcm_s16le", "-ar", "44100",
                 out_wav],
                capture_output=True, text=True,
                timeout=max(120, int(target_dur * 0.2))
            )
            return (r.returncode == 0 and os.path.isfile(out_wav)
                    and os.path.getsize(out_wav) > 1000)
        except Exception:
            return False

    sa3_dir = Path(r"F:\pinokio\api\stable-audio-3-small.pinokio.git")
    sa3_py = sa3_dir / "app" / "env" / "Scripts" / "python.exe"
    sa3_driver = sa3_dir / "app" / "_sa3_driver.py"

    if CRAYON_FX.get("sa3_bed", True) and sa3_py.is_file() and sa3_driver.is_file():
        raw = str(bed_path).replace(".wav", "_raw.wav")
        try:
            prompt = os.environ.get(
                "SA3_BED_PROMPT",
                "Low-mid energy instrumental background music bed, atmospheric "
                "psytrance-influenced pads and rolling sub bass, no vocals, no lyrics, "
                "subtle percussion, clean and spacious, designed to sit under dialogue, "
                "high quality production")
            # Resident medium model (already loaded in the Pinokio Gradio UI on
            # 7861). Generates the FULL duration, chunked @380s (6:20) internally -
            # no second model load, no short-loop-then-repeat. story_text makes
            # the prompt adaptive to the debate content (Joe 2026-08-14).
            import sa3_music
            # Joe 2026-08-20: generate 5s longer than required so the bed has
            # a real tail past the voice (and room for the final fade).
            if sa3_music.generate_via_gradio(prompt, duration + 5.0, raw, timeout=3600,
                                             story_context=story_text):
                print("  [SA3] Stable Audio 3 bed generated (resident model)")
                if _make_bed(raw, str(bed_path), duration):
                    return True
                print("  [SA3] normalize/fade failed, falling back to stock track")
            else:
                print("  [SA3] generation failed, falling back to stock track")
        except Exception as e:
            print(f"  [SA3] generation failed ({str(e)[:120]}), "
                  f"falling back to stock track")

    # Fallback: stock SoundHelix intro track looped
    raw = str(bed_path).replace(".wav", "_raw.mp3")
    if not _download_music(raw):
        return False
    return _make_bed(raw, str(bed_path), duration)


def _mix_audio(tts_files: list[str], output_path: str, story_text: str = "",
               bot_keys: list[str] | None = None,
               tts_text_map: Optional[dict] = None,
               episode_num: int = 0):
    """Mix all TTS segments with background music intro."""
    print("  [audio] Mixing audio...")
    if not tts_files:
        print("  [FAIL] No TTS files to mix")
        return
    # The music leads by exactly the duration of Big Tony's full intro line
    # (not a hardcoded 3s), so the intro music plays for his whole opening
    # instead of dropping out 3s in. Used to keep audio, video intro clip and
    # subtitle offset all in lockstep.
    intro_dur = _intro_lead_in(tts_files, bot_keys or [])
    intro_ms = int(round(intro_dur * 1000))
    print(f"  [audio] Intro music lead-in: {intro_dur:.1f}s ({intro_ms}ms)")
    temp_dir = Path(tempfile.mkdtemp(prefix="crayon_mix_"))
    try:
        concat_list = temp_dir / "concat.txt"
        with open(concat_list, "w") as f:
            for wav_path in tts_files:
                abs_path = str(Path(wav_path).resolve())
                f.write(f"file '{abs_path}'\n")
        speech_concat = temp_dir / "speech_concat.wav"
        concat_cmd = [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", str(concat_list),
            "-af", "loudnorm=I=-16:LRA=11:TP=-1.5",
            "-c:a", "pcm_s16le",
            "-ar", "44100",
            str(speech_concat)
        ]
        r = subprocess.run(concat_cmd, capture_output=True, text=True, timeout=600)
        if r.returncode != 0 or not speech_concat.is_file() or speech_concat.stat().st_size < 1000:
            print(f"  [WARN] ffmpeg concat failed, trying copy fallback...")
            fallback_cmd = [
                "ffmpeg", "-y", "-f", "concat", "-safe", "0",
                "-i", str(concat_list),
                "-c", "copy",
                str(speech_concat)
            ]
            r = subprocess.run(fallback_cmd, capture_output=True, text=True, timeout=600)
            if r.returncode != 0 or not speech_concat.is_file():
                print(f"  [FAIL] Could not concatenate TTS files")
                return
        speech_dur = _get_audio_duration(str(speech_concat))
        print(f"  [OK] Speech concat: {speech_dur:.1f}s")
        if speech_dur > 7200:
            print(f"  [WARN] Audio is {_fmt_time(speech_dur)} - abnormally long, "
                  f"possible duplicated segments or TTS glitch")
        # Scale ffmpeg timeouts to audio length: ~0.1s budget per second of audio,
        # minimum 120s. A 4.8h mix needs ~1700s, not a hardcoded 60s.
        def _mix_timeout():
            return max(120, int((speech_dur + intro_dur) * 0.1))
        # The final mix is speech_dur + intro_dur long (speech is delayed by the
        # intro lead-in), so the bed must cover the whole mixed length or the
        # tail would have no music.
        bed_len = speech_dur + intro_dur
        bed = temp_dir / "bed.wav"
        # Backend chain: Pixabay (default), adaptive SA3, then SA3/static local.
        music_backend = os.environ.get("MUSIC_BACKEND", "pixabay").strip().lower()
        pixabay_bed = None
        if music_backend in ("pixabay", "auto"):
            pixabay_bed = _build_pixabay_music_bed(
                [{"narration": story_text}], bed_len, episode_num)
        if pixabay_bed and os.path.isfile(pixabay_bed):
            bed_path = pixabay_bed
            print("  [PIXABAY] music bed selected")
        else:
            # Per-2-paragraph adaptive SA3 bed first (Joe 2026-08-16): one music
        # track per 2 narration clips, timed to their windows, LLM prompt + BPM.
            adap = _build_adaptive_music_segments(tts_files, intro_dur, bed_len,
                                                  story_text, tts_text_map, temp_dir)
            if adap and os.path.isfile(adap):
                bed_path = adap
                print("  [SA3] adaptive per-2-paragraph music bed ready")
            elif _generate_music_bed(str(bed), bed_len, story_text=story_text):
                bed_path = str(bed)
            else:
                print("  [WARN] No music bed available, exporting raw speech")
                shutil.copy(str(speech_concat), output_path)
                return
        speech_delayed = temp_dir / "speech_delayed.wav"
        delay_cmd = [
            "ffmpeg", "-y", "-i", str(speech_concat),
            "-af", f"adelay={intro_ms}|{intro_ms}",
            "-c:a", "pcm_s16le",
            "-ar", "44100",
            str(speech_delayed)
        ]
        subprocess.run(delay_cmd, capture_output=True, text=True, timeout=_mix_timeout())
        mixed_wav = temp_dir / "mixed.wav"
        duck_cmd = [
            "ffmpeg", "-y",
            "-i", str(speech_delayed),
            "-i", bed_path,
            "-filter_complex",
            "[1:a]volume=-10dB[lv];"
            "[lv][0:a]sidechaincompress=threshold=0.02:ratio=8:attack=30:release=350:makeup=1[ducked];"
            "[0:a][ducked]amix=inputs=2:duration=first:normalize=0[out]",
            "-map", "[out]",
            "-c:a", "pcm_s16le",
            "-ar", "44100",
            str(mixed_wav)
        ]
        r = subprocess.run(duck_cmd, capture_output=True, text=True, timeout=_mix_timeout())
        if r.returncode != 0 or not mixed_wav.is_file():
            print(f"  [WARN] Mix failed, exporting raw speech")
            shutil.copy(str(speech_concat), output_path)
            return
        export_cmd = [
            "ffmpeg", "-y", "-i", str(mixed_wav),
            "-c:a", "libmp3lame",
            "-b:a", "96k",
            output_path
        ]
        subprocess.run(export_cmd, capture_output=True, text=True, timeout=_mix_timeout())
        if not os.path.isfile(output_path):
            print(f"  [FAIL] Export failed")
            return
        size = os.path.getsize(output_path)
        dur = _get_audio_duration(output_path)
        print(f"  [OK] Mixed audio: {_fmt_time(dur)}, {size/1024/1024:.1f}MB -> {output_path}")
    finally:
        shutil.rmtree(str(temp_dir), ignore_errors=True)


# ====================================================================
#  Video Renderer
# ====================================================================

def _esc_ff(text: str) -> str:
    """Escape text for use inside an ffmpeg drawtext 'text=' filter value."""
    return (str(text)
            .replace("\\", "\\\\")
            .replace("'", "\\'")
            .replace("%", "\\%")
            .replace(":", "\\:")
            .replace(",", "\\,")
            .replace("[", "\\[")
            .replace("]", "\\]"))


def _format_scoreline(scores: dict) -> str:
    """Render the running scoreboard as a compact single-line string, highest first.

    Deliberately uses NO colons (e.g. 'Duck Pope 42') so the value needs no
    colon-escaping inside ffmpeg drawtext - the one escaping case that is
    hard to verify without running a render. Only spaces + pipe separators."""
    try:
        order = sorted(scores.items(), key=lambda x: x[1], reverse=True)
        parts = []
        for k, v in order:
            nm = BOTS.get(k, {}).get("name", k)
            parts.append(f"{nm} {v}")
        return "  |  ".join(parts)
    except Exception:
        return ""


# -- 1440p render support -------------------------------------------
# Split Node's proven method (Joe 2026-08-14): upscale the source bot images
# with the RealESRGAN x2plus NEURAL upscaler (2x, cover-fit to the exact
# target) instead of plain lanczos, which the user found blurry. Uses the
# shared faceupdat_upscale.py + ComfyUI embedded python (CUDA torch + spandrel).
# Best-effort: if the upscaler isn't available the render falls back to the
# original image + lanczos pre-scale, so 1440p never hard-requires it.
_UPSCALE_SCRIPT = r"F:\aaaaaVIBECODING\System Breakers\faceupdat_upscale.py"
_COMFY_PY = r"F:\ComfyUI_windows_portable\python_embeded\python.exe"
_UPSCALER_MODEL = r"F:\ComfyUI_windows_portable\ComfyUI\models\upscale_models\RealESRGAN_x2plus.pth"


def _bot_upscaled(img_path: str, W_RES: int, H_RES: int) -> str:
    """Return a path to a RealESRGAN-x2 upscaled (cover-fit) version of a bot
    image at exactly W_RES x H_RES, cached under bot_images/upscaled/. If the
    source is already large enough, or the upscaler is unavailable/fails,
    returns the original path so the render always works."""
    try:
        from PIL import Image
        im = Image.open(img_path)
        w, h = im.size
        im.close()
        if w >= W_RES and h >= H_RES:
            return img_path
        if not (os.path.isfile(_UPSCALE_SCRIPT) and os.path.isfile(_COMFY_PY)
                and os.path.isfile(_UPSCALER_MODEL)):
            return img_path
        cache_dir = os.path.join(str(BOT_IMAGES_DIR), "upscaled")
        os.makedirs(cache_dir, exist_ok=True)
        key = f"{os.path.splitext(os.path.basename(img_path))[0]}_{W_RES}x{H_RES}.png"
        out = os.path.join(cache_dir, key)
        if os.path.isfile(out) and os.path.getsize(out) > 1000:
            return out
        cmd = [_COMFY_PY, _UPSCALE_SCRIPT, _UPSCALER_MODEL,
               os.path.abspath(img_path), out, str(W_RES), str(H_RES)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if r.returncode == 0 and os.path.isfile(out) and os.path.getsize(out) > 1000:
            print(f"  [UPSCALE] {os.path.basename(out)} ({W_RES}x{H_RES})")
            return out
        print(f"  [UPSCALE] failed ({r.stderr[-120:].strip()}) - using original")
    except Exception as e:
        print(f"  [UPSCALE] error: {e} - using original")
    return img_path


def _render_video_clip(tts_files_slice: list[str], bot_keys_slice: list[str],
                       output_path: str, resolution: str = "2560x1440",
                       premixed_audio: str | None = None,
                       score_lines: list[str] | None = None,
                       hook_text: str | None = None,
                       cta_text: str | None = None) -> bool:
    """Render a video clip from TTS segments + bot images with:
    - Slow zoom (0% -> 5%) per segment
    - Animated audio waveform at bottom (per-bot color)
    - Mixed transition effects between segments
    If premixed_audio is provided, uses it as the audio track (for subtitle sync)."""

    WAVEFORM_COLORS = {
        "big_tony": "0xFF0000",
        "bro_tech": "0xFFFF00",
        "broccolini_biceps": "0x00FF00",
        "duck_pope": "0xFFFF00",
        "skibidi_sarah": "0xFF69B4",
    }

    durations = []
    for f in tts_files_slice:
        d = _get_audio_duration(f)
        durations.append(max(d, 0.5))

    is_portrait = resolution.endswith("x1920")
    if is_portrait:
        image_map = {key: BOTS[key]["image_portrait"] for key in BOT_KEYS}
        image_map[REFEREE_KEY] = BOTS[REFEREE_KEY]["image_portrait"]
        W_RES, H_RES = 1080, 1920
        WAVE_HEIGHT = 150
        _fs_score, _fs_hook, _fs_cta = 40, 95, 80
        FPS = 24
    else:
        image_map = {key: BOTS[key]["image"] for key in BOT_KEYS}
        image_map[REFEREE_KEY] = BOTS[REFEREE_KEY]["image"]
        try:
            W_RES, H_RES = (int(x) for x in resolution.lower().split("x"))
        except Exception:
            W_RES, H_RES = 2560, 1440
        _s = H_RES / 1080.0
        WAVE_HEIGHT = int(100 * _s)
        _fs_score, _fs_hook, _fs_cta = int(30 * _s), int(66 * _s), int(58 * _s)
        FPS = 24
        # 1440p (or higher) landscape: pre-upscale bot images with RealESRGAN x2
        # (Split Node proven method) so the higher-res render isn't just soft
        # lanczos upscale. Best-effort - falls back to the original image.
        if W_RES > 1920:
            _up = {}
            for _k, _p in image_map.items():
                if os.path.isfile(_p):
                    _up[_k] = _bot_upscaled(_p, W_RES, H_RES)
                else:
                    _up[_k] = _p
            image_map = _up

    total_dur = sum(durations)
    import tempfile, random

    # -- Phase 1: Mix audio --
    if premixed_audio and os.path.isfile(premixed_audio):
        audio_path = premixed_audio
    else:
        from pydub import AudioSegment
        speech = AudioSegment.silent(duration=0)
        for wav_path in tts_files_slice:
            seg = AudioSegment.from_file(wav_path)
            speech += seg
        audio_path = tempfile.mktemp(suffix="_mixed.wav")
        speech.export(audio_path, format="wav")

    # -- Phase 2: Render each segment as a temp file with zoom + waveform --
    seg_videos = []
    cumulative_start = 0.0
    pbar = None
    if _HAS_PROGRESS:
        from tqdm import tqdm as _tqdm
        pbar = _tqdm(total=len(bot_keys_slice), unit="seg", desc="  [RENDER]",
                     bar_format="{l_bar}{bar}| {n_fmt}/{total_fmt} segments")
    for i, bk in enumerate(bot_keys_slice):
        img_path = image_map.get(bk, image_map["duck_pope"])
        if not os.path.isfile(img_path):
            img_path = image_map["duck_pope"]
        dur = durations[i]
        color = WAVEFORM_COLORS.get(bk, "0xFFFFFF")

        seg_out = tempfile.mktemp(suffix=f"_seg{i}.mp4")

        n_frames = int(dur * FPS)
        if n_frames < 2:
            n_frames = 2
        # Smooth zoom: pre-scale the source 2x with lanczos BEFORE zoompan so the
        # per-frame zoom steps are sub-pixel (kills the choppy integer stepping),
        # and zoom from the exact center so the crop never drifts.
        zoom_expr = f"z='if(eq(on,1),1,min(1+0.05*(on-1)/{max(n_frames-1,1)},1.05))'"
        if is_portrait:
            pre_scale = ("scale=2160:3840:flags=lanczos:force_original_aspect_ratio=increase,"
                         "crop=2160:3840,")
        else:
            pre_scale = (f"scale={W_RES*2}:{H_RES*2}:flags=lanczos:force_original_aspect_ratio=increase,"
                         f"crop={W_RES*2}:{H_RES*2},")

        # Filter: image zoom + compand waveform with drop shadow
        # Portrait (shorts): full-width at bottom
        # Landscape (long-form): middle 30% width, raised 40px from bottom
        if is_portrait:
            WAVE_RAISE = 0
            WAVE_CROP_X = 0
            WAVE_CROP_W = W_RES
        else:
            WAVE_RAISE = int(40 * _s)
            WAVE_CROP_W = int(W_RES * 0.3)
            WAVE_CROP_X = (W_RES - WAVE_CROP_W) // 2

        filter_graph = (
            f"[0:v]loop=1:size=1:start=0,"
            f"{pre_scale}"
            f"zoompan={zoom_expr}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={n_frames}:s={W_RES}x{H_RES}:fps={FPS}[img];"
            f"[1:a]compand,asplit=2[a1][a2];"
            f"[a1]showwaves=s={W_RES}x{WAVE_HEIGHT}:draw=full:mode=p2p:rate={FPS}:colors=black"
            f"{'' if is_portrait else f',crop={WAVE_CROP_W}:{WAVE_HEIGHT}:{WAVE_CROP_X}:0'}[sha];"
            f"[a2]showwaves=s={W_RES}x{WAVE_HEIGHT}:draw=full:mode=p2p:rate={FPS}:colors={color}"
            f"{'' if is_portrait else f',crop={WAVE_CROP_W}:{WAVE_HEIGHT}:{WAVE_CROP_X}:0'}[wave];"
            f"[img][sha]overlay={WAVE_CROP_X+3}:H-{WAVE_HEIGHT}-{WAVE_RAISE}+3[s_img];"
            f"[s_img][wave]overlay={WAVE_CROP_X}:H-{WAVE_HEIGHT}-{WAVE_RAISE}[outv]"
        )

        # Optional text overlays (#5 score bar top, #2 hook on first seg, #7 CTA on last).
        # If any drawtext fails the per-segment fallback renderer (line below) still
        # produces a valid clip, so a bad overlay can never break the whole render.
        overlay_label = "outv"
        font_file = "C\\:/Windows/Fonts/arialbd.ttf"
        try:
            if CRAYON_FX["score_ticker"] and score_lines and i < len(score_lines) and score_lines[i]:
                sl = str(score_lines[i]).strip()
                if sl:
                    nxt = f"sc{i}"
                    filter_graph += (
                        f";[{overlay_label}]drawtext=fontfile='{font_file}':text='{_esc_ff(sl)}':"
                        f"fontsize={_fs_score}:fontcolor=white:"
                        f"box=1:boxcolor=black@0.55:boxborderw=10:"
                        f"x=(w-text_w)/2:y=40[{nxt}]"
                    )
                    overlay_label = nxt
            if hook_text and i == 0:
                nxt = f"hk{i}"
                filter_graph += (
                    f";[{overlay_label}]drawtext=fontfile='{font_file}':text='{_esc_ff(hook_text)}':"
                    f"fontsize={_fs_hook}:fontcolor=white:line_spacing=8:"
                    f"box=1:boxcolor=black@0.45:boxborderw=16:"
                    f"x=(w-text_w)/2:y=(h-text_h)/2[{nxt}]"
                )
                overlay_label = nxt
            if cta_text and i == len(bot_keys_slice) - 1:
                nxt = f"ct{i}"
                filter_graph += (
                    f";[{overlay_label}]drawtext=fontfile='{font_file}':text='{_esc_ff(cta_text)}':"
                    f"fontsize={_fs_cta}:fontcolor=white:line_spacing=10:"
                    f"box=1:boxcolor=black@0.5:boxborderw=18:"
                    f"x=(w-text_w)/2:y=(h-text_h)/2[{nxt}]"
                )
                overlay_label = nxt
        except Exception:
            overlay_label = "outv"

        cmd = [
            "ffmpeg", "-y",
            "-loop", "1", "-i", img_path,
            "-i", tts_files_slice[i],
            "-filter_complex", filter_graph,
            "-map", f"[{overlay_label}]", "-map", "1:a",
            "-c:v", "hevc_nvenc", "-preset", "p7", "-rc", "vbr", "-cq", "28", "-b:v", "0",
            "-c:a", "aac", "-b:a", "96k",
            "-pix_fmt", "yuv420p",
            "-shortest",
            seg_out
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if r.returncode != 0 or not os.path.isfile(seg_out) or os.path.getsize(seg_out) < 1000:
            print(f"  [RENDER] Segment {i} failed: {r.stderr[-200:]}")
            # Fallback: render without effects
            fallback = tempfile.mktemp(suffix=f"_seg{i}_fb.mp4")
            fb_cmd = [
                "ffmpeg", "-y",
                "-loop", "1", "-t", f"{dur:.3f}", "-i", img_path,
                "-i", tts_files_slice[i],
                "-c:v", "hevc_nvenc", "-preset", "p7", "-rc", "vbr", "-cq", "28", "-b:v", "0",
                "-c:a", "aac", "-b:a", "96k",
                "-pix_fmt", "yuv420p",
                "-shortest", fallback
            ]
            subprocess.run(fb_cmd, capture_output=True, text=True, timeout=300)
            seg_videos.append((fallback, dur))
            # Cleanup failed attempt
            try: os.unlink(seg_out)
            except: pass
        else:
            seg_videos.append((seg_out, dur))

        if pbar:
            pbar.update(1)
            pbar.set_postfix_str(f"seg {i+1}/{len(bot_keys_slice)}")

        cumulative_start += dur

    if pbar:
        pbar.close()

    # -- Phase 3: Concatenate segments with transitions --
    if len(seg_videos) == 0:
        print(f"  [FAIL] No segments rendered")
        return False
    elif len(seg_videos) == 1:
        # Single segment, just copy it
        import shutil
        shutil.copy(seg_videos[0][0], output_path)
        # Cleanup
        for p, _ in seg_videos:
            try: os.unlink(p)
            except: pass
        if not premixed_audio:
            try: os.unlink(audio_path)
            except: pass
        size = os.path.getsize(output_path)
        print(f"  [OK] Rendered: {size/1024/1024:.1f}MB -> {output_path}")
        return True

    # Multiple segments: simple concat (no transitions)
    # Defensive: the batch dir can vanish mid-run (external cleanup / concurrent
    # instance) - recreate it so we never crash on a missing output dir.
    try:
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
    except Exception:
        pass
    concat_list = tempfile.mktemp(suffix="_concat.txt")
    with open(concat_list, "w") as f:
        for sp, _ in seg_videos:
            f.write(f"file '{sp}'\n")
    concat_cmd = [
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", concat_list,
        "-i", audio_path,
        "-c:v", "hevc_nvenc", "-preset", "p7", "-rc", "vbr", "-cq", "28", "-b:v", "0",
        "-c:a", "aac", "-b:a", "96k",
        output_path
    ]
    r = subprocess.run(concat_cmd, capture_output=True, text=True, timeout=2400)
    try: os.unlink(concat_list)
    except: pass
    if r.returncode != 0 or not os.path.isfile(output_path) or os.path.getsize(output_path) < 1000:
        print(f"  [RENDER] Concat failed: {r.stderr[-200:]}")
        # A truncated fallback (copying one segment as the whole batch) would
        # silently desync A/V in the final video - report failure so the batch
        # gets retried or the render aborts cleanly.
        print(f"  [FAIL] Batch concat incomplete - caller will retry")
        for p, _ in seg_videos:
            try: os.unlink(p)
            except: pass
        if not premixed_audio:
            try: os.unlink(audio_path)
            except: pass
        return False

    # Cleanup
    for p, _ in seg_videos:
        try: os.unlink(p)
        except: pass
    if not premixed_audio:
        try: os.unlink(audio_path)
        except: pass

    if os.path.isfile(output_path) and os.path.getsize(output_path) > 1000:
        size = os.path.getsize(output_path)
        print(f"  [OK] Rendered: {size/1024/1024:.1f}MB -> {output_path}")
        return True
    print(f"  [FAIL] Output not created")
    return False


def _render_video(tts_files: list[str], bot_keys: list[str],
                  audio_path: str, output_path: str, topic: str,
                  score_lines: list[str] | None = None,
                  hook_text: str | None = None):
    """Render long-form 1440p video with music intro using zoom+waveform+transitions.
    Delegates per-segment rendering to _render_video_clip, then concats with xfade.
    (Joe 2026-08-20: the shared Remotion engine now handles the render first —
    Ken Burns motion cycle + waveform + SFX in one h265 pass. Falls back to the
    ffmpeg path below if Remotion is unavailable.)"""
    print("  [VIDEO] Rendering long-form video with effects...")
    import tempfile, random, shutil

    # ---- REMOTION RENDERER (Joe 2026-08-20) ----
    # Build shots: [intro duck-pope (music lead-in), then one shot per bot
    # segment with its bot image + exact TTS duration]. Audio = the full
    # premixed mix. The Remotion engine does Ken Burns cycle + audio waveform
    # + SFX in ONE pass. Score/hook/CTA drawtext overlays stay on the ffmpeg
    # path (Remotion has no centered-text component yet).
    try:
        import remotion_wire
    except Exception:
        remotion_wire = None
    if remotion_wire is not None and audio_path and os.path.isfile(audio_path):
        try:
            shots = []
            intro_dur = _intro_lead_in(tts_files, bot_keys)
            if intro_dur > 0.2:
                intro_img = str(BOT_IMAGES_DIR / "duck_pope.png")
                shots.append({"image": intro_img, "tts_duration": intro_dur,
                              "gap_after": 0.0})
            for f, bk in zip(tts_files, bot_keys):
                img = str(BOTS.get(bk, BOTS.get("duck_pope", {})).get("image", ""))
                if not os.path.isfile(img):
                    img = str(BOT_IMAGES_DIR / "duck_pope.png")
                shots.append({"image": img, "tts_path": f, "gap_after": 0.3})
            _rr_ok, _rr_out = remotion_wire.render_video(
                shots, [], audio_path, output_path,
                width=2560, height=1440, fps=24,
                parallax=True,  # 2.5D parallax default ON (Joe 2026-08-20)
                episode_dir=RENDERED_VIDEO,
                pipeline="crayon-diet long-form",
                fallback=None,
            )
            if _rr_ok and os.path.isfile(_rr_out) and os.path.getsize(_rr_out) > 1000000:
                print(f"  [OK] Long-form Remotion video -> {_rr_out}")
                return True
            print("  [REMOTION] render failed - falling back to ffmpeg")
        except Exception as e:
            print(f"  [REMOTION] skipped: {e}")

    durations = []
    for f in tts_files:
        d = _get_audio_duration(f)
        durations.append(max(d, 0.5))

    total_dur = sum(durations)

    # Render intro clip (music-intro-length silent duck pope image with waveform)
    # Sized to Big Tony's full intro line so the music intro matches the clip
    # (must equal the audio mix's adelay and the subtitle offset).
    intro_dur = _intro_lead_in(tts_files, bot_keys)
    intro_ms = int(round(intro_dur * 1000))
    intro_img = str(BOT_IMAGES_DIR / "duck_pope.png")
    if not os.path.isfile(intro_img):
        intro_img = "C:/Users/josep/.hermes/voice-refs/duck_pope.wav"  # dummy fallback

    intro_seg_path = tempfile.mktemp(suffix="_intro_seg.wav")
    # Create a silent WAV matching the music-intro lead-in length
    try:
        from pydub import AudioSegment
        AudioSegment.silent(duration=intro_ms).export(intro_seg_path, format="wav")
    except:
        intro_seg_path = None

    seg_videos = []

    if intro_seg_path:
        intro_vid = tempfile.mktemp(suffix="_intro.mp4")
        ok = _render_video_clip(
            [intro_seg_path], [REFEREE_KEY],
            intro_vid, resolution="2560x1440",
            premixed_audio=intro_seg_path
        )
        if ok:
            seg_videos.append((intro_vid, intro_dur))
        else:
            try: os.unlink(intro_vid)
            except: pass

    # Render ALL segments in ONE pass (episodes are short - no batching needed).
    # Each segment gets zoom + waveform, then a single concat produces the full
    # video; the mixed audio (music intro etc) is muxed separately below.
    print(f"  [VIDEO] Rendering {len(tts_files)} segments in one pass...")
    main_vid = tempfile.mktemp(suffix="_full.mp4")
    ok = _render_video_clip(
        tts_files, bot_keys,
        main_vid, resolution="2560x1440",
        premixed_audio=audio_path,
        score_lines=score_lines,
        hook_text=hook_text
    )
    if ok:
        seg_videos.append((main_vid, total_dur))
    else:
        print(f"  [FAIL] Full video render failed")
        try: os.unlink(main_vid)
        except: pass
        return False

    # Cleanup intro temp
    if intro_seg_path:
        try: os.unlink(intro_seg_path)
        except: pass

    if not seg_videos:
        print(f"  [FAIL] No segments rendered")
        return False

    if len(seg_videos) == 1:
        # Single video, just copy
        import shutil
        shutil.copy(seg_videos[0][0], output_path)
        for p, _ in seg_videos:
            try: os.unlink(p)
            except: pass
        size = os.path.getsize(output_path)
        print(f"  [OK] Long-form video: {size/1024/1024:.1f}MB -> {output_path}")
        return True

    # Simple concat (no transitions)
    # Robust approach: stream-copy the concatenated video (no re-encode of
    # 100+ files through NVENC - that path dies with NaN AAC samples on long
    # episodes), then mux the mixed audio separately.
    concat_list = tempfile.mktemp(suffix="_lf_concat.txt")
    with open(concat_list, "w") as f:
        for sp, _ in seg_videos:
            f.write(f"file '{sp}'\n")
    video_only = tempfile.mktemp(suffix="_lf_video_only.mp4")
    concat_cmd = [
        "ffmpeg", "-y", "-fflags", "+genpts", "-f", "concat", "-safe", "0",
        "-i", concat_list,
        "-c:v", "copy", "-an",
        video_only
    ]
    r = subprocess.run(concat_cmd, capture_output=True, text=True, timeout=600)
    if r.returncode == 0 and os.path.isfile(video_only) and os.path.getsize(video_only) > 1000:
        mux_cmd = [
            "ffmpeg", "-y",
            "-i", video_only,
            "-i", audio_path,
            "-map", "0:v", "-map", "1:a",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "96k",
            "-avoid_negative_ts", "make_zero",
            "-shortest",
            "-movflags", "+faststart",
            output_path
        ]
        r = subprocess.run(mux_cmd, capture_output=True, text=True, timeout=600)
    try: os.unlink(concat_list)
    except: pass
    try: os.unlink(video_only)
    except: pass
    if r.returncode != 0 or not os.path.isfile(output_path) or os.path.getsize(output_path) < 1000:
        print(f"  [RENDER] Long-form concat failed: {r.stderr[-200:]}")
        # Final fallback: copy single segment (batch files kept for resume)
        if seg_videos:
            import shutil
            try:
                os.makedirs(os.path.dirname(output_path), exist_ok=True)
                shutil.copy(seg_videos[0][0], output_path)
                size = os.path.getsize(output_path)
                print(f"  [OK] Fallback single segment: {size/1024/1024:.1f}MB -> {output_path}")
            except OSError as e:
                print(f"  [FAIL] Fallback copy failed: {e}")
                return False
        else:
            print(f"  [FAIL] No segments to concat")
            for p, _ in seg_videos:
                try: os.unlink(p)
                except: pass
            return False

    for p, _ in seg_videos:
        try: os.unlink(p)
        except: pass

    if os.path.isfile(output_path) and os.path.getsize(output_path) > 1000:
        size = os.path.getsize(output_path)
        print(f"  [OK] Long-form video: {size/1024/1024:.1f}MB -> {output_path}")
        return True
    print(f"  [FAIL] Output not created")
    return False


# ====================================================================
#  Shorts
# ====================================================================

def _score_short_virality(script_text: str, short_num: int, total: int) -> tuple[float, str]:
    """Score a short's script for virality potential using LLM.

    Multi-factor scoring (each 0-10, brutally honest):
      - HOOK    : 3-second hook strength (first lines must grab instantly)
      - RETENT  : retention across the whole clip (no dead air, keeps watching)
      - GENZ    : Gen Z / ADHD attention fit (8-second attention span)
      - POLIT   : political heat / controversy / drama factor
      - QUOTE   : quotability (lines someone repeats or comments)

    FINAL = weighted: HOOK 30% + RETENT 25% + GENZ 20% + POLIT 15% + QUOTE 10%.
    A 9-10 FINAL means WILL GO VIRAL - rarely deserved.
    Returns (final_score 0-10, one-line reason).
    """
    msg = [
        {"role": "system", "content": (
            "You are a VICIOUSLY HONEST YouTube Shorts virality critic. "
            "Your default is that the script is MEDIOCRE and you must be CONVINCED otherwise. "
            "You score for a Gen Z / ADHD audience with an 8-second attention span.\n\n"
            "Rate these FIVE factors, each 0-10 (use decimals, be cruel, spread scores out):\n"
            "HOOK  - 3-second hook: first 1-2 lines must slap. Greetings/setup/context = 0-3.\n"
            "RETENT - does it hold attention the whole way? No rambling, no dead air, escalating conflict = high.\n"
            "GENZ  - fits Gen Z/ADHD attention: instant payoff, chaos energy, meme-adjacent, no slow build.\n"
            "POLIT - political/drama heat: does it spark outrage, disagreement, or 'no way he said that'?\n"
            "QUOTE - quotability: a line someone would screenshot, repeat, or comment.\n\n"
            "CALIBRATION (be brutal):\n"
            "- Most debate-clip shorts are 3-6 on every factor. 7 is genuinely good. 8 is rare.\n"
            "- 9-10 on any factor = WORLD-CLASS on that axis. Give it ONLY if you'd bet money on it.\n"
            "- If the first 2 lines are setup instead of a hook -> HOOK max 4.\n"
            "- If it's polite talking with no escalation -> RETENT max 4, POLIT max 4.\n"
            "- If you'd scroll past it yourself -> everything max 3.\n"
            "- Across a batch of many shorts, most should land 3-6. 8+ should be a few at most.\n\n"
            "Output EXACTLY this format (one per line, numbers only after the label):\n"
            "HOOK: 7.5\n"
            "RETENT: 6.0\n"
            "GENZ: 8.0\n"
            "POLIT: 9.0\n"
            "QUOTE: 7.0\n"
            "REASON: one short line why\n"
            "NO other text. No intro, no summary."
        )},
        {"role": "user", "content": f"Rate this YouTube Short script (short {short_num}/{total}). Be brutal:\n\n{script_text[:3000]}"}
    ]
    try:
        raw = _llm_chat(msg, max_tokens=120, temp=0.2)
        # Parse labeled sub-scores
        factors = {}
        for label in ("HOOK", "RETENT", "GENZ", "POLIT", "QUOTE"):
            m = re.search(rf"{label}\s*[:=]\s*([\d.]+)", raw, re.IGNORECASE)
            if m:
                try:
                    factors[label] = max(0.0, min(10.0, float(m.group(1))))
                except ValueError:
                    pass
        # Weighted final: HOOK 30% RETENT 25% GENZ 20% POLIT 15% QUOTE 10%
        if len(factors) == 5:
            final = (factors["HOOK"] * 0.30 + factors["RETENT"] * 0.25
                     + factors["GENZ"] * 0.20 + factors["POLIT"] * 0.15
                     + factors["QUOTE"] * 0.10)
            final = round(max(0.0, min(10.0, final)), 2)
        else:
            # Fallback: any number in the reply (e.g. model gave FINAL directly)
            fallback = re.search(r"FINAL\s*[:=]\s*([\d.]+)", raw, re.IGNORECASE)
            if fallback:
                final = max(0.0, min(10.0, float(fallback.group(1))))
            else:
                nums = re.findall(r"([\d.]+)", raw)
                final = float(nums[0]) if nums else 3.0
                final = max(0.0, min(10.0, final))

        # One-line reason
        rm = re.search(r"REASON\s*[:=]\s*(.+)", raw, re.IGNORECASE | re.DOTALL)
        reason = rm.group(1).strip()[:100] if rm else "scored"
        return final, reason
    except Exception as e:
        print(f"    [SCORE] LLM call failed for short {short_num}: {e}")
        return 3.0, "Scoring failed, default 3.0"


def _split_into_shorts(tts_files: list[str], bot_keys: list[str], max_short_dur: float = 180.0, max_shorts: int = 0):
    """Split segments into shorts, max 180s each. Never splits mid-TTS.
    If max_shorts > 0, return at most that many shorts."""
    if not tts_files:
        return []
    durations = [_get_audio_duration(f) for f in tts_files]
    shorts = []
    current_start = 0
    short_idx = 0
    while current_start < len(tts_files):
        short_idx += 1
        if max_shorts > 0 and len(shorts) >= max_shorts:
            break
        accum = 0.0
        target_end = current_start
        for i in range(current_start, len(tts_files)):
            seg_dur = durations[i]
            if accum + seg_dur > max_short_dur and target_end > current_start:
                break
            accum += seg_dur
            target_end = i
        if target_end < current_start:
            target_end = current_start
        slice_tts = tts_files[current_start:target_end + 1]
        slice_keys = bot_keys[current_start:target_end + 1]
        slice_dur = sum(durations[current_start:target_end + 1])
        if slice_tts:
            shorts.append((slice_tts, slice_keys, slice_dur))
            print(f"    Short {short_idx}: {len(slice_tts)} segs, {slice_dur:.0f}s "
                  f"(seg {current_start}-{target_end})")
        current_start = target_end + 1
    return shorts


def _generate_short_subtitles(video_path: str, tts_files_slice: list[str],
                              bot_keys_slice: list[str],
                              response_texts: dict[str, str],
                              preconcat_audio: str | None = None,
                              video_width: int = 1080,
                              video_height: int = 1920,
                              time_offset: float = 0.0,
                              burn_timeout: int = 300) -> str | None:
    """
    Generate hardcoded subtitles using faster-whisper + styled ASS captions.
    Uses the ass_subtitles module (ported from ai-video-captions) for
    word-level animated subtitles in 6 styles.
    Uses preconcat_audio if provided (ensures timecodes match the video).
    """
    if not tts_files_slice:
        return None

    import tempfile, math
    from pathlib import Path
    from ass_subtitles import generate_ass, burn_ass

    concat_wav = tempfile.mktemp(suffix="_subs_concat.wav")
    concat_list = tempfile.mktemp(suffix="_subs_list.txt")

    # Use pre-concatenated audio if provided, otherwise concat from TTS files
    if preconcat_audio and os.path.isfile(preconcat_audio):
        concat_wav = preconcat_audio
        print(f"  [SUBS] Using pre-concatenated audio for whisper timing")
    else:
        try:
            with open(concat_list, "w") as f:
                for wav_path in tts_files_slice:
                    if os.path.isfile(wav_path):
                        abs_path = str(Path(wav_path).resolve())
                        f.write(f"file '{abs_path}'\n")
            r = subprocess.run(
                ["ffmpeg", "-y", "-f", "concat", "-safe", "0",
                 "-i", concat_list, "-c", "copy", concat_wav],
                capture_output=True, text=True, timeout=60
            )
            if r.returncode != 0 or not os.path.isfile(concat_wav) or os.path.getsize(concat_wav) < 1000:
                print(f"  [SUBS] ffmpeg concat failed, trying pydub...")
                try: os.unlink(concat_wav)
                except: pass
                from pydub import AudioSegment
                speech = AudioSegment.silent(duration=0)
                for w in tts_files_slice:
                    if os.path.isfile(w):
                        speech += AudioSegment.from_file(w)
                if len(speech) < 100:
                    print(f"  [SUBS] Audio too short ({len(speech)}ms)")
                    try: os.unlink(concat_list)
                    except: pass
                    return None
                speech.export(concat_wav, format="wav")
        except Exception as e:
            print(f"  [SUBS] Concat failed: {e}")
            try: os.unlink(concat_list)
            except: pass
            return None
        try: os.unlink(concat_list)
        except: pass

    # Run faster-whisper to get word-level timings
    word_timings = []
    try:
        print(f"  [SUBS] Running faster-whisper...")
        from faster_whisper import WhisperModel
        # CPU: this venv's ctranslate2 needs CUDA 12 (cublas64_12.dll) but the
        # machine only has CUDA 13 - GPU load crashes at runtime, so stay CPU.
        model = WhisperModel("base", device="cpu", compute_type="int8")
        segments, info = model.transcribe(concat_wav, language="en",
                                          word_timestamps=True, vad_filter=False)
        for seg in segments:
            if seg.words:
                for w in seg.words:
                    word_timings.append({"word": w.word.strip(),
                                         "start": w.start + time_offset,
                                         "end": w.end + time_offset})

        if not word_timings:
            raise ValueError("No word timings from whisper")

        print(f"  [SUBS] Got {len(word_timings)} words from whisper")

    except Exception as e:
        print(f"  [SUBS] Whisper failed ({e}), falling back to flat timing")
        # Build word timings from segment durations as fallback
        cumulative_time = 0.0
        for seg_path, seg_key in zip(tts_files_slice, bot_keys_slice):
            seg_dur = _get_audio_duration(seg_path)
            if seg_dur < 0.3: seg_dur = 1.0
            seg_text = response_texts.get(seg_path, "")
            if not seg_text:
                cumulative_time += seg_dur; continue
            clean = re.sub(r'\([^)]*\)', '', seg_text)
            clean = re.sub(r'\[[^\]]*\]', '', clean).strip()
            if not clean:
                cumulative_time += seg_dur; continue
            words = clean.split()
            word_dur = seg_dur / max(len(words), 1)
            for w in words:
                if not w: continue
                word_timings.append({
                    "word": w,
                    "start": cumulative_time + time_offset,
                    "end": cumulative_time + word_dur + time_offset,
                })
                cumulative_time += word_dur

    finally:
        if concat_wav != preconcat_audio:
            try: os.unlink(concat_wav)
            except: pass

    if not word_timings:
        print(f"  [SUBS] No subtitle timing data")
        return None

    # Generate ASS subtitle file with word-level animation
    ass_path = video_path + ".ass"
    # Pick style (configurable via env var or default to hormozi)
    caption_style = os.environ.get("CRAYON_SUBTITLE_STYLE", "hormozi")
    ok = generate_ass(
        word_timings=word_timings,
        output_path=ass_path,
        style=caption_style,
        video_width=video_width,
        video_height=video_height,
    )
    if not ok:
        print(f"  [SUBS] ASS generation failed")
        return None

    # Burn ASS into video
    print(f"  [SUBS] Burning {caption_style} captions...")
    output_path = burn_ass(video_path, ass_path, timeout=burn_timeout)
    if output_path:
        # Replace original with captioned version (same path)
        try: os.unlink(ass_path)
        except: pass
        try: os.unlink(video_path)
        except: pass
        os.rename(output_path, video_path)
        print(f"  [SUBS] Done - styled captions ({caption_style}) burned in")
        return video_path

    print(f"  [SUBS] Burn failed")
    return None


def _burn_full_video_subtitles(video_path: str, tts_files: list[str],
                               bot_keys: list[str],
                               response_texts: dict[str, str]) -> bool:
    """Burn styled subtitles onto the long-form 16:9 video.

    The long-form mixdown delays speech by the intro lead-in duration
    (the length of Big Tony's full intro line), so whisper timings are offset
    by that same amount to match the video's audio track. Keeping this equal
    to the audio mix's adelay and the video intro clip prevents subtitle drift.
    A marker file (video_path + '.subs') prevents re-burning on resume.
    """
    try:
        marker = video_path + ".subs"
        if os.path.isfile(marker):
            print(f"  [SUBS] Subtitles already burned, skipping (marker exists)")
            return True
        print(f"  [SUBS] Generating subtitles for full video (16:9)...")
        intro_dur = _intro_lead_in(tts_files, bot_keys)
        result = _generate_short_subtitles(
            video_path, tts_files, bot_keys, response_texts,
            video_width=1920, video_height=1080, time_offset=intro_dur,
            burn_timeout=1800,
        )
        if result:
            with open(marker, "w") as f:
                f.write("done")
            print(f"  [SUBS] Full video subtitles burned")
            return True
        print(f"  [WARN] Full video subtitle burn failed, keeping un-subtitled version")
        return False
    except Exception as e:
        print(f"  [WARN] Subtitle generation failed: {e}")
        return False


def _render_shorts(tts_files: list[str], bot_keys: list[str], episode_num: int, topic: str,
                   response_texts: dict[str, str] | None = None,
                   upload_titles: list[str] | None = None,
                   upload_mode: str = "",
                   upload_publish_at: str | None = None,
                   max_shorts: int = 10,
                   score_by_file: dict[str, str] | None = None):
    """Split debate into unlimited shorts (max 180s each), render with subtitles.
    Uploads each short to YouTube immediately after rendering, in parallel with
    the next short being generated."""
    print(f"\n  {'='*50}")
    print(f"  SHORTS (9:16 portrait)")
    print(f"  {'='*50}")

    # Target short count comes from caller (main/resume already asked "how many shorts")
    target_count = max_shorts if max_shorts > 0 else 10

    chunks = _split_into_shorts(tts_files, bot_keys, max_short_dur=180.0, max_shorts=0)
    if not chunks:
        print("  [FAIL] Not enough segments to make shorts")
        return []

    ep_dir = SHORTS_DIR / f"ep_{episode_num}"
    ep_dir.mkdir(parents=True, exist_ok=True)
    print(f"  Episode {episode_num} shorts -> {ep_dir}")
    print(f"  {len(chunks)} candidate shorts (max 180s each):")

    # -- Detect already-rendered shorts (no overwrites/dupes) --
    existing_shorts = {}
    if ep_dir.exists():
        for f in ep_dir.glob("short_*.mp4"):
            try:
                idx = int(f.stem.split("_")[1])
                existing_shorts[idx] = str(f)
            except:
                pass
    if existing_shorts:
        print(f"  [RESUME] {len(existing_shorts)} short(s) already rendered: "
              f"{sorted(existing_shorts.keys())}")

    # Ask how many MORE to render (total target minus what already exists)
    more_needed = max(0, target_count - len(existing_shorts))
    if existing_shorts:
        more_input = input(f"\n  How many more shorts to render? "
                           f"(enter for {more_needed}, 0 = skip, all already done): ").strip()
        try:
            more_needed = max(0, int(more_input)) if more_input else more_needed
        except ValueError:
            pass

    if more_needed <= 0:
        print(f"  [OK] All shorts already rendered ({len(existing_shorts)} existing), nothing to do")
        return list(existing_shorts.values())

    # -- Filter out already-rendered chunks --
    candidates = []  # (slice_tts, slice_keys, slice_dur, orig_num)
    for i, (slice_tts, slice_keys, slice_dur) in enumerate(chunks):
        orig_num = i + 1  # Keep original short number for filename
        if orig_num in existing_shorts:
            continue
        candidates.append((slice_tts, slice_keys, slice_dur, orig_num))

    if not candidates:
        print("  [FAIL] Every candidate short is already rendered")
        return list(existing_shorts.values())

    if more_needed > len(candidates):
        print(f"  [WARN] Only {len(candidates)} unrendered shorts available "
              f"(wanted {more_needed}), rendering all of them")
        more_needed = len(candidates)

    # -- Virality scoring with polling until enough 8+ scores --
    print(f"\n  {'='*50}")
    print(f"  VIRALITY SCORING (need {more_needed} short(s) scoring 8+)")
    print(f"  {'='*50}")

    best_scores = {}  # orig_num -> (score, reason) - best across polls
    total_candidates = len(candidates)
    MAX_POLLS = 8
    poll = 0

    def _build_script_text(slice_tts, slice_keys):
        lines = []
        cum = 0.0
        for seg_path, seg_key in zip(slice_tts, slice_keys):
            seg_dur = _get_audio_duration(seg_path)
            bot_name = BOTS.get(seg_key, {}).get("name", seg_key)
            seg_text = response_texts.get(seg_path, "") if response_texts else ""
            ts = f"[{int(cum//60):02d}:{int(cum%60):02d} - {int((cum+seg_dur)//60):02d}:{int((cum+seg_dur)%60):02d}]"
            lines.append(f"{ts} {bot_name}: {seg_text}")
            cum += seg_dur
        return "\n".join(lines)

    while True:
        poll += 1
        print(f"\n  [POLL {poll}/{MAX_POLLS}] Scoring unrendered short(s) one at a time...")
        # Count already-qualifying shorts from previous polls
        qualifying = [n for n in best_scores if best_scores[n][0] >= 8.0]
        done = len(qualifying) >= more_needed

        for slice_tts, slice_keys, slice_dur, orig_num in candidates:
            if done:
                break  # enough 8+ shorts found - STOP immediately
            # Skip re-scoring shorts already confirmed at 8+
            if orig_num in best_scores and best_scores[orig_num][0] >= 8.0:
                continue
            script_text = _build_script_text(slice_tts, slice_keys)
            score, reason = _score_short_virality(script_text, orig_num, total_candidates)
            if orig_num not in best_scores or score > best_scores[orig_num][0]:
                best_scores[orig_num] = (score, reason)
            print(f"  [short_{orig_num}] Best: {best_scores[orig_num][0]:.1f}/10 - {best_scores[orig_num][1][:70]}")
            # Check IMMEDIATELY after each score - stop the moment we have enough
            if best_scores[orig_num][0] >= 8.0:
                qualifying = [n for n in best_scores if best_scores[n][0] >= 8.0]
                if len(qualifying) >= more_needed:
                    done = True
                    print(f"\n  [POLL] Reached {len(qualifying)}/{more_needed} short(s) at 8+ - stopping")
                    break

        if done or poll >= MAX_POLLS:
            break
        print(f"\n  [POLL] Only {len(qualifying)}/{more_needed} short(s) at 8+ so far - re-polling...")

    if len(qualifying) < more_needed:
        print(f"  [WARN] Only reached {len(qualifying)}/{more_needed} at 8+ after {MAX_POLLS} polls - "
              f"taking best available")

    # Build scored list from best scores
    scored = []
    for slice_tts, slice_keys, slice_dur, orig_num in candidates:
        score, reason = best_scores.get(orig_num, (3.0, "unscored"))
        scored.append((score, reason, slice_tts, slice_keys, slice_dur, orig_num))

    # -- Anti-inflation guard: if the model over-scores, rescale the distribution --
    # A brutally honest batch should have a mean around 4-5 with a spread.
    raw_scores = [s[0] for s in scored]
    avg_score = sum(raw_scores) / len(raw_scores) if raw_scores else 0
    if avg_score > 6.5:
        print(f"\n  [WARN] Average score {avg_score:.1f} is suspiciously high - rescaling "
              f"(model over-scoring, keeping relative order)")
        rescaled = []
        for s in scored:
            score = s[0]
            # Shrink toward 5.0 by 40% of the distance from 5.0
            new_score = 5.0 + (score - 5.0) * 0.4
            rescaled.append((round(new_score, 2), s[1], s[2], s[3], s[4], s[5]))
        scored = rescaled

    # Sort by score descending
    scored.sort(key=lambda x: x[0], reverse=True)

    # Display rankings
    print(f"\n  {'='*50}")
    print(f"  VIRALITY RANKINGS")
    print(f"  {'='*50}")
    for rank, (score, reason, _, _, dur, orig_num) in enumerate(scored):
        print(f"  #{rank+1:2d}  {score:4.1f}/10  {dur:3.0f}s  short_{orig_num}  {reason[:50]}")

    # Take top `more_needed` (all newly-scored, already-rendered ones excluded)
    keep = min(more_needed, len(scored))
    chunks = [(stt, ske, sd, on) for _, _, stt, ske, sd, on in scored[:keep]]
    print(f"  Rendering {keep} new short(s) by virality, keeping original filenames\n")

    rendered_paths = []
    total_shorts = len(chunks)

    for i, (slice_tts, slice_keys, slice_dur, orig_num) in enumerate(chunks):
        out_path = str(ep_dir / f"short_{orig_num}.mp4")

        # Build script cache
        script_lines = []
        script_lines.append(f"=== Short {orig_num} Script === (virality rank #{i+1})")
        script_lines.append(f"Duration: ~{_fmt_time(slice_dur)} | Segments: {len(slice_tts)}\n")
        cumulative_time = 0.0
        for seg_path, seg_key in zip(slice_tts, slice_keys):
            seg_dur = _get_audio_duration(seg_path)
            bot_name = BOTS.get(seg_key, {}).get("name", seg_key)
            seg_text = response_texts.get(seg_path, "") if response_texts else ""
            ts = f"[{int(cumulative_time//60):02d}:{int(cumulative_time%60):02d} - {int((cumulative_time+seg_dur)//60):02d}:{int((cumulative_time+seg_dur)%60):02d}]"
            script_lines.append(f"{ts} {bot_name}: {seg_text}")
            cumulative_time += seg_dur
        script_cache_path = ep_dir / f"short_{orig_num}_script.txt"
        script_cache_path.write_text("\n".join(script_lines), encoding="utf-8")

        bot_set = set(slice_keys)
        bot_names = [BOTS.get(k, {}).get("name", k) for k in bot_set]
        print(f"\n  [short_{orig_num}/{total_shorts}] {len(slice_tts)} segs, ~{_fmt_time(slice_dur)}, bots: {', '.join(bot_names)}")

        # Pre-concatenate audio for this short (same file used for video + whisper)
        import tempfile as _tf
        from pathlib import Path as _P
        preconcat = _tf.mktemp(suffix=f"_short{orig_num}_audio.wav")
        concat_list = _tf.mktemp(suffix=f"_short{orig_num}_list.txt")
        with open(concat_list, "w") as f:
            for wav_path in slice_tts:
                if os.path.isfile(wav_path):
                    f.write(f"file '{str(_P(wav_path).resolve())}'\n")
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0",
             "-i", concat_list, "-c", "copy", preconcat],
            capture_output=True, text=True, timeout=60
        )
        try: os.unlink(concat_list)
        except: pass

        # Per-short score lines (aligned to slice), plus a hook card at the start
        # and a CTA card at the end (#7). Uses only existing content - no new TTS.
        slice_scores = [score_by_file.get(f, "") for f in slice_tts] if score_by_file else None
        hook_txt = None
        cta_txt = None
        if CRAYON_FX["short_hook_cta"] and slice_tts:
            first_text = " ".join((response_texts or {}).get(slice_tts[0], "").split())[:80]
            if first_text:
                hook_txt = first_text
            cta_txt = "FULL DEBATE ON THE CRAYON DIET   |   SUBSCRIBE"

        if not os.path.isfile(preconcat) or os.path.getsize(preconcat) < 1000:
            print(f"  [WARN] Audio concat failed, rendering without pre-mixed audio")
            ok = _render_video_clip(slice_tts, slice_keys, out_path, resolution="1080x1920",
                                    score_lines=slice_scores, hook_text=hook_txt, cta_text=cta_txt)
            preconcat = None
        else:
            ok = _render_video_clip(slice_tts, slice_keys, out_path, resolution="1080x1920",
                                    premixed_audio=preconcat, score_lines=slice_scores,
                                    hook_text=hook_txt, cta_text=cta_txt)

        if ok:
            subbed_path = None
            if response_texts and preconcat:
                print(f"  [SUBS] Adding subtitles...")
                subbed_path = _generate_short_subtitles(out_path, slice_tts, slice_keys, response_texts, preconcat_audio=preconcat)
            if subbed_path:
                print(f"  [SUBS] Done - using subtitled version")
                rendered_paths.append(subbed_path)
            else:
                if response_texts and preconcat:
                    print(f"  [WARN] Subtitle generation failed, using un-subtitled version")
                rendered_paths.append(out_path)

        # Cleanup preconcat
        if preconcat:
            try: os.unlink(preconcat)
            except: pass

        # Progress bar
        pct = int((i + 1) / total_shorts * 100)
        bar_len = 30
        filled = int(bar_len * (i + 1) / total_shorts)
        bar = "=" * filled + "-" * (bar_len - filled)
        print(f"  [{bar}] short_{orig_num}/{total_shorts} shorts ({pct}%)")

    print(f"\n  [OK] All {len(rendered_paths)} shorts in {ep_dir}")

    # -- Phase 2: Upload (after all shorts rendered) --
    if upload_titles and rendered_paths:
        print(f"\n  {'='*50}")
        print(f"  UPLOAD SHORTS")
        print(f"  {'='*50}")
        for i, path in enumerate(rendered_paths):
            sn = i + 1
            resp = input(f"  Upload short {sn}/{len(rendered_paths)}? (Y/n/q): ").strip().lower()
            if resp in ("q", "quit"):
                print(f"  [SKIP] Remaining shorts not uploaded")
                break
            if resp in ("n", "no"):
                print(f"  [SKIP] Short {sn} kept local")
                continue
            # Calculate publish time from queue (every 2 hours)
            pub_at = _queue_short(path, upload_titles[0], episode_num, sn, topic, upload_mode)
            print(f"  [YT] Queueing short {sn} (scheduled: {pub_at[:19].replace('T', ' ')} UTC) ...")
            vid = _youtube_upload_short(path, upload_titles, episode_num, sn,
                                        topic, upload_mode, publish_at=pub_at)
            if vid and vid != "SCHEDULED":
                _mark_short_uploaded(path, vid)
                # Schedule server handles Discord announcement after upload
            elif vid == "SCHEDULED":
                print(f"  [YT] Short {sn} queued on schedule server - will publish at {pub_at[:19].replace('T', ' ')} UTC")

    return rendered_paths
# ====================================================================
#  Thumbnail Generator
# ====================================================================

def _codex_ps_quote(s: str) -> str:
    """Single-quote a path for a PowerShell -Command string (Split Node pattern)."""
    return "'" + s.replace("'", "''") + "'"


def _codex_thumb_snapshot(generated) -> set:
    """Set of existing codex outputs on disk (both call_* and ig_* naming)."""
    out = set()
    for p in generated.rglob("call_*.png"):
        out.add(os.path.abspath(str(p)))
    for p in generated.rglob("ig_*.png"):
        out.add(os.path.abspath(str(p)))
    return out


def _thumbnail_headline(topic: str) -> str:
    """Short all-caps clickbait headline for the thumbnail (2-4 words)."""
    msg = [
        {"role": "system", "content": (
            "Write a short clickbait YouTube thumbnail headline for a debate-show "
            "episode about: a hot tech/AI/internet topic. Rules: exactly 2-4 words, "
            "ALL CAPS, curiosity gap, dramatic, no punctuation except maybe one "
            "exclamation mark. Return ONLY the headline."
        )},
        {"role": "user", "content": f"Topic: {topic}\n\nWrite the headline."}
    ]
    text = _llm_chat(msg, max_tokens=30, temp=0.9).strip().strip('"\'')
    if text and 1 < len(text.split()) <= 5:
        return text.upper()
    # Fallback: keyword extraction from the topic
    stop = {"that", "with", "from", "your", "this", "what", "the",
            "and", "for", "are", "was", "how", "why", "who"}
    words = [w for w in re.findall(r"[A-Za-z0-9']+", topic)
             if w.lower() not in stop and len(w) > 3]
    if not words:
        return "THE DEBATE"
    return " ".join(words[:3]).upper()


def _generate_thumbnail(topic: str, output_path: str) -> bool:
    """Generate a 16:9 thumbnail via Codex CLI GPT Image 2 (bot images as refs).
    GPT Image 2 renders the channel wordmark + clickbait headline text DIRECTLY
    into the image (Joe 2026-08-20) - no ffmpeg text burn."""
    print(f"  [THUMB] Generating thumbnail for: {topic[:60]}...")
    headline = _thumbnail_headline(topic)
    bot_order = ["duck_pope", "broccolini_biceps", "big_tony", "bro_tech", "skibidi_sarah"]
    refs = []
    for bk in bot_order:
        img_path = BOTS[bk]["image"]
        if os.path.isfile(img_path):
            refs.append(os.path.abspath(img_path))
    print(f"  [THUMB] Attaching {len(refs)} bot reference images")

    prompt = (
        f"Compose ALL 5 characters into a dramatic YouTube-style debate show thumbnail "
        f"for 'The Crayon Diet'. Characters described in the reference images. "
        f"Topic: {topic[:150]}. "
        f"They're all arguing in a chaotic TV studio with neon colors and meme energy. "
        f"16:9 landscape. "
        f"Large bold uppercase text 'THE CRAYON DIET' in the top-left corner. "
        f"Large bold uppercase clickbait headline text '{headline}' centered in the "
        f"lower third. Crisp legible text, high-impact YouTube thumbnail. "
        f"CRITICAL: only the exact text 'THE CRAYON DIET' (top-left) and the headline "
        f"(lower third) may appear as text. No other words, letters, numbers, "
        f"logos, watermarks or captions anywhere in the image."
    )

    generated = Path.home() / ".codex" / "generated_images"
    generated.mkdir(parents=True, exist_ok=True)
    before = _codex_thumb_snapshot(generated)

    # Feed /imagegen + prompt via a temp file piped through Get-Content — Windows
    # PowerShell argument-parser limit chokes on multi-KB prompt strings inline
    # (Split Node Joe 2026-08-09 fix).
    _tmp = os.path.join(tempfile.gettempdir(), f"crayon_thumb_{int(time.time())}.txt")
    try:
        with open(_tmp, "w", encoding="utf-8") as f:
            f.write("/imagegen " + prompt)
    except Exception as e:
        print(f"  [THUMB] could not write codex prompt temp file: {e}")
        return False

    ref_args = "".join(" -i " + _codex_ps_quote(r) for r in refs)
    ps_cmd = (f"Get-Content -Raw {_codex_ps_quote(_tmp)} | "
              f"codex exec --skip-git-repo-check {ref_args}")
    cmd = ["powershell.exe", "-NoProfile", "-Command", ps_cmd]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        print("  [THUMB] codex timed out generating thumbnail")
        try:
            os.remove(_tmp)
        except Exception:
            pass
        return False
    try:
        os.remove(_tmp)
    except Exception:
        pass

    # Claim the output DETERMINISTICALLY from codex's own "Saved at: <path>"
    # line (race-free), falling back to the newest new file only if unparseable.
    out_text = re.sub(r"\x1b\[[0-9;]*m", "", (proc.stdout or "") + "\n" + (proc.stderr or ""))
    m = re.search(r"Saved at:\s*(\S+\.png)", out_text, re.IGNORECASE)
    chosen = m.group(1) if m else None
    if chosen and not os.path.isabs(chosen):
        chosen = os.path.abspath(chosen)
    if not (chosen and os.path.isfile(chosen)):
        after = _codex_thumb_snapshot(generated)
        new = [p for p in (after - before) if os.path.isfile(p)]
        if new:
            chosen = max(new, key=os.path.getmtime)

    if chosen and os.path.isfile(chosen) and os.path.getsize(chosen) > 1000:
        shutil.copyfile(chosen, output_path)
        print(f"  [OK] Thumbnail: {os.path.getsize(output_path)//1024}KB -> {output_path}")
        return True
    print("  [FAIL] codex returned no usable thumbnail - falling back to FAL GPT Image 2")
    try:
        from srt_builder import _fal_gpt_image_2
        ok = _fal_gpt_image_2(prompt, output_path,
                              width=1280, height=720, seed=70001)
        if ok:
            print(f"  [OK] FAL thumbnail: {os.path.getsize(output_path)//1024}KB -> {output_path}")
            return True
        print("  [FAIL] FAL thumbnail also failed")
    except Exception as fe:
        print(f"  [FAL] fallback error: {str(fe)[:140]}")
    return False


# ====================================================================
#  YouTube Upload (with progress bars)
# ====================================================================

def _generate_tags(topic: str, mode: str, episode_num: int) -> list[str]:
    """Generate topic-relevant + clickbaity YouTube tags using LM Studio."""
    try:
        msg = [
            {"role": "system", "content": "Generate exactly 12 comma-separated YouTube tags for a video. "
             "Return ONLY the tags, separated by commas. No numbering, no quotes, no extra text.\n"
             "MIX: 3 trending/viral tags, 3 curiosity/clickbait style tags, 3 specific topic tags, 3 broad category tags.\n"
             "Think like a YouTube SEO expert: what would people search for to find this video?"},
            {"role": "user", "content": f"Topic: {topic}\nMode: {GAME_MODES.get(mode, {}).get('name', mode)}\nEpisode #{episode_num:03d} of The Crayon Diet"}
        ]
        text = _llm_chat(msg, max_tokens=200, temp=0.6)
        # Parse comma-separated tags
        tags = [t.strip().lower() for t in text.split(",") if t.strip()]
        # Filter out junk
        tags = [t for t in tags if t not in ("", "...", "-") and len(t) > 2 and len(t) < 50]
        # Limit to 12
        tags = tags[:12]
        print(f"  [TAGS] Generated {len(tags)} topic + SEO tags")
        if tags:
            print(f"  [TAGS] {', '.join(tags)}")
        return tags
    except Exception as e:
        print(f"  [WARN] Tag generation failed: {e}")
        return []


def _fmt_chapter_time(sec: float) -> str:
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _build_chapters(tts_files: list[str], bot_keys: list[str],
                    has_cold_open: bool = False) -> str:
    """Build a YouTube-chapters block (timestamps + labels) from the segment
    timeline. The video opens with a music-intro-length silent intro clip, so
    speech is offset by that same lead-in. Consecutive segments sharing a
    label collapse into one chapter."""
    try:
        offset = _intro_lead_in(tts_files, bot_keys)
        cum = offset
        chapters = []  # (seconds, label)
        debater_idx = 0
        n = len(bot_keys)
        for i, bk in enumerate(bot_keys):
            d = _get_audio_duration(tts_files[i])
            if i == 0:
                if has_cold_open:
                    label = "Cold Open"
                elif bk == REFEREE_KEY:
                    label = "Intro"
                else:
                    label = "Round 1"
            elif bk == REFEREE_KEY:
                label = "Winner" if i == n - 1 else "Score Update"
            else:
                label = f"Round {(debater_idx // 4) + 1}"
                debater_idx += 1
            if not chapters or chapters[-1][1] != label:
                chapters.append((cum, label))
            cum += d
        lines = [f"{_fmt_chapter_time(t)} {lbl}" for t, lbl in chapters]
        return "\n".join(lines)
    except Exception:
        return ""


def _generate_description(topic: str, episode_num: int, mode: str,
                          winner_name: str, winner_score: int) -> str:
    """Generate a clickbaity YouTube description via LLM."""
    try:
        msg = [
            {"role": "system", "content": "Write a short, punchy YouTube description for an episode of "
             "'The Crayon Diet' - a comedy debate show where 5 AI characters argue about current events "
             "while Big Tony Mozarella referees. Rules:\n"
             "- Under 400 characters total\n"
             "- Use curiosity and hooks - make people want to click\n"
             "- Mention the episode number, topic, and winner\n"
             "- End with 3 hashtags related to the topic\n"
             "- No em dashes, no asterisks, no formatting. Just plain text.\n"
             "- Keep it tight and energetic like a YouTuber's description."},
            {"role": "user", "content": f"Episode #{episode_num:03d}\nTopic: {topic}\nMode: {mode}\nWinner: {winner_name} ({winner_score} points)\n\nWrite the YouTube description."}
        ]
        text = _llm_chat(msg, max_tokens=250, temp=0.7)
        text = text.strip().strip('"\'')
        print(f"  [DESC] Generated clickbaity description")
        print(f"  [DESC] {text[:100]}...")
        return text
    except Exception as e:
        print(f"  [WARN] Description generation failed: {e}")
        return ""


def _get_latest_scheduled_short_time() -> str | None:
    """Query YouTube for the last scheduled video's publishAt time."""
    creds = _get_youtube_creds()
    if not creds:
        return None
    try:
        # Get channel's upload playlist
        r = requests.get(
            "https://www.googleapis.com/youtube/v3/channels?part=contentDetails&mine=true",
            headers={"Authorization": f"Bearer {creds.token}"}, timeout=15
        )
        if r.status_code != 200:
            return None
        items = r.json().get("items", [])
        if not items:
            return None
        uploads_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]

        # Get last 50 videos from uploads
        r = requests.get(
            f"https://www.googleapis.com/youtube/v3/playlistItems?part=snippet&maxResults=50&playlistId={uploads_id}",
            headers={"Authorization": f"Bearer {creds.token}"}, timeout=15
        )
        if r.status_code != 200:
            return None
        video_ids = [item["snippet"]["resourceId"]["videoId"] for item in r.json().get("items", [])]
        if not video_ids:
            return None

        # Check status of each for publishAt
        latest: str | None = None
        for i in range(0, len(video_ids), 50):
            batch = video_ids[i:i+50]
            r = requests.get(
                f"https://www.googleapis.com/youtube/v3/videos?part=status&id={','.join(batch)}",
                headers={"Authorization": f"Bearer {creds.token}"}, timeout=15
            )
            if r.status_code != 200:
                continue
            for v in r.json().get("items", []):
                pub = v["status"].get("publishAt")
                if pub:
                    if not latest or pub > latest:
                        latest = pub
        if latest:
            print(f"  [SCHED] Latest scheduled video: {latest}")
        return latest
    except Exception as e:
        print(f"  [WARN] Could not fetch scheduled times: {e}")
        return None


def _get_youtube_creds():
    """Load + refresh YouTube creds; if auth fails, re-authorize inline via
    youtube_reauth (prints a link, waits for you to paste the code back)."""
    import youtube_reauth
    return youtube_reauth.ensure_youtube_creds(
        YOUTUBE_CREDENTIALS, PROJECT_DIR, "Crayon Diet")


def _upload_video_with_progress(video_path: str, title: str, description: str,
                                 tags_str: str, privacy: str = "public",
                                 is_short: bool = False,
                                 publish_at: str | None = None) -> str | None:
    """Upload video directly to YouTube Data API v3 with a tqdm progress bar.

    Uses the resumable upload protocol. Falls back to subprocess youtube-upload
    if the direct API method fails.
    """
    creds = _get_youtube_creds()
    if not creds:
        return None

    file_size = os.path.getsize(video_path)
    mime_type = "video/mp4"

    # Build request body
    all_tags = tags_str.split(",")
    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": all_tags,
            "categoryId": "24",  # Entertainment
        },
        "status": {
            "privacyStatus": "unlisted" if publish_at else (privacy or "public"),
            "embeddable": True,
            "selfDeclaredMadeForKids": False,
        },
    }
    # NOTE: NO native YouTube publishAt scheduling (rate limited). Scheduled
    # uploads go up as unlisted here (fallback only) - the schedule server
    # uploads fresh at publish time when it's available.

    try:
        # Step 1: Initiate resumable upload session
        headers_init = {
            "Authorization": f"Bearer {creds.token}",
            "Content-Type": "application/json",
            "X-Upload-Content-Length": str(file_size),
            "X-Upload-Content-Type": mime_type,
        }
        upload_url = None
        r = requests.post(
            "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
            headers=headers_init, json=body, timeout=30
        )
        if r.status_code != 200:
            print(f"  [WARN] Upload init failed (HTTP {r.status_code})")
            if r.status_code in (401, 403):
                print("  [WARN] Token invalid - re-authorizing and retrying...")
                creds = _get_youtube_creds()  # re-auths inline if needed
                if creds:
                    headers_init["Authorization"] = f"Bearer {creds.token}"
                    r = requests.post(
                        "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
                        headers=headers_init, json=body, timeout=30)
                    if r.status_code == 200:
                        upload_url = r.headers.get("Location")
            if not upload_url:
                print("  [WARN] No upload URL in response, falling back...")
                return None
        else:
            upload_url = r.headers.get("Location")
        if not upload_url:
            print("  [WARN] No upload URL in response, falling back...")
            return None

        # Step 2: Upload file in chunks with tqdm progress bar
        chunk_size = 256 * 1024  # 256KB chunks
        label = "  [YT] Short" if is_short else "  [YT] Video"
        with tqdm(total=file_size, unit="B", unit_scale=True, desc=label) as pbar:
            bytes_sent = 0
            with open(video_path, "rb") as f:
                while bytes_sent < file_size:
                    chunk = f.read(chunk_size)
                    if not chunk:
                        break
                    start = bytes_sent
                    end = bytes_sent + len(chunk) - 1
                    content_range = f"bytes {start}-{end}/{file_size}"

                    # PUT chunk with retries
                    for attempt in range(3):
                        try:
                            r = requests.put(
                                upload_url,
                                headers={
                                    "Content-Length": str(len(chunk)),
                                    "Content-Range": content_range,
                                },
                                data=chunk, timeout=120
                            )
                            if r.status_code not in (308, 200, 201):
                                if attempt < 2:
                                    time.sleep(2)
                                    continue
                            break
                        except requests.RequestException:
                            if attempt < 2:
                                time.sleep(2)
                                continue
                            raise

                    bytes_sent += len(chunk)
                    pbar.update(len(chunk))

        if r.status_code in (200, 201):
            vid = r.json().get("id")
            if vid:
                print(f"\n  [OK] Uploaded: https://youtu.be/{vid}")
                return vid

        print(f"\n  [WARN] Upload ended with status {r.status_code}, falling back...")
        return None

    except Exception as e:
        print(f"\n  [WARN] Upload error: {e}, falling back...")
        return None


def _upload_via_schedule_server(video_path: str, title: str, description: str,
                                 tags: list[str],
                                 episode_num: int = 0,
                                 thumbnail_path: str = "",
                                 publish_at: str | None = None,
                                 is_short: bool = False) -> tuple[str, str | None]:
    """Send video to the Crayon Diet Schedule Server for upload/publishing.

    Returns (status, video_id):
      - ("ok", video_id)       - uploaded immediately (no publish_at)
      - ("scheduled", None)    - deferred; server will upload AS PUBLIC at publish_at
      - ("failed", None)       - server rejected / unreachable
    """
    payload = json.dumps({
        "video_path": video_path,
        "title": title,
        "description": description,
        "tags": tags,
        "publish_at": publish_at or "",
        "episode_num": episode_num,
        "is_short": is_short,
        "thumbnail_path": thumbnail_path,
        "sync": True,
        "discord_bot_token": DISCORD_BOT_TOKEN,
        "discord_channel_ids": DISCORD_ANNOUNCE_CHANNELS,
    }).encode("utf-8")

    print(f"  [SCHED] Sending to schedule server...")
    try:
        req = urllib.request.Request(
            f"{SCHEDULE_SERVER_URL}/upload",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        # Longer timeout for upload
        with urllib.request.urlopen(req, timeout=3600) as r:
            result = json.loads(r.read())
        if result.get("status") == "ok":
            vid = result.get("video_id", "")
            if vid:
                print(f"  [SCHED] Uploaded! https://youtu.be/{vid}")
                return ("ok", vid)
            if result.get("scheduled"):
                print(f"  [SCHED] Deferred - server will upload & publish at {result.get('publish_at', publish_at)}")
                return ("scheduled", None)
            print(f"  [SCHED] Server returned ok but no video_id/schedule")
            return ("failed", None)
        else:
            print(f"  [SCHED] Server error: {result.get('message', 'unknown')}")
            return ("failed", None)
    except urllib.error.HTTPError as e:
        body = e.read().decode()[:200]
        print(f"  [SCHED] HTTP {e.code}: {body}")
        return ("failed", None)
    except Exception as e:
        print(f"  [SCHED] Could not reach schedule server: {e}")
        print(f"  [SCHED] Make sure Crayon Diet Schedule Server is running!")
        print(f"  [SCHED] Falling back to direct upload...")
        return ("failed", None)


def _send_to_schedule_server(video_id: str, publish_at: str, title: str,
                              episode_num: int = 0,
                              discord_webhook: str = "",
                              channel_ids: list[str] | None = None,
                              description: str = ""):
    """Send a scheduling request to the local Crayon Diet Schedule Server.

    NOTE: This legacy function is only used as fallback when the schedule server
    is not available during upload. The schedule server now handles all upload + scheduling.
    """
    if not publish_at:
        return

    payload = json.dumps({
        "video_id": video_id,
        "publish_at": publish_at,
        "title": title,
        "episode_num": episode_num,
        "discord_bot_token": discord_webhook,
        "discord_channel_ids": channel_ids or [],
        "description": description
    }).encode("utf-8")

    print(f"  [SCHED] Sending to schedule server...")
    try:
        req = urllib.request.Request(
            f"{SCHEDULE_SERVER_URL}/schedule",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            result = json.loads(r.read())
        if result.get("status") == "ok":
            print(f"  [SCHED] Scheduled! Video goes public at {result.get('publish_at', publish_at)}")
            print(f"  [SCHED] Discord announcement will fire automatically")
        else:
            print(f"  [SCHED] Server returned: {result.get('message', 'unknown')}")
    except Exception as e:
        print(f"  [SCHED] Could not reach schedule server: {e}")
        print(f"  [SCHED] Make sure Crayon Diet Schedule Server is running!")
        print(f"  [SCHED] Video is uploaded as unlisted but will NOT auto-publish")


def _youtube_upload(video_path: str, thumbnail_path: str,
                    titles: list[str], description: str,
                    episode_num: int, topic: str = "",
                    mode: str = "",
                    publish_at: str | None = None,
                    chapters: str = "") -> str | None:
    """Upload video to YouTube with progress bar (direct API)."""
    if not os.path.isfile(video_path):
        print(f"  [YT] Video not found: {video_path}")
        return None
    if not CLIENT_SECRETS.is_file() or not YOUTUBE_CREDENTIALS.is_file():
        print(f"  [YT] Credentials not found - SKIPPED")
        return None

    print(f"\n  {'='*50}")
    print(f"  YOUTUBE UPLOAD")
    print(f"  {'='*50}")
    title = titles[0] if titles else f"#{episode_num:03d} - The Crayon Diet"
    print(f"  Title: {title}")
    size_mb = os.path.getsize(video_path) / (1024*1024)
    print(f"  Video: {video_path} ({size_mb:.0f}MB)")

    # Generate topic tags via LLM + merge with base tags
    llm_tags = _generate_tags(topic, mode, episode_num) if topic else []
    all_tags = YOUTUBE_BASE_TAGS + [t for t in llm_tags if t not in YOUTUBE_BASE_TAGS]
    tags_str = ",".join(all_tags)
    # Append Discord invite to description - early access pitch
    disc_line = f"\n\n🎮 Join our Discord & watch episodes EARLY before they go public!\n{DISCORD_INVITE}"
    if DISCORD_INVITE not in description:
        full_description = description + disc_line + "\n\nTags: " + tags_str
    else:
        full_description = description + "\n\nTags: " + tags_str
    # Append YouTube chapters last (they must be a contiguous block to be parsed)
    if chapters:
        full_description += "\n\n" + chapters

    # Try schedule server first (uploads now, or defers to publish at right time)
    status, video_id = _upload_via_schedule_server(
        video_path=video_path,
        title=title,
        description=full_description,
        tags=all_tags,
        episode_num=episode_num,
        thumbnail_path=thumbnail_path,
        publish_at=publish_at,
        is_short=False
    )
    if status == "scheduled":
        # Server will upload + publish at the scheduled time
        print(f"  [YT] Queued on schedule server - will publish at {publish_at}")
        return "SCHEDULED"

    # Fallback: direct upload with progress bar
    if not video_id:
        print(f"  [YT] Attempting direct upload...")
        video_id = _upload_video_with_progress(video_path, title, full_description, tags_str, publish_at=publish_at)

    # Fallback to subprocess youtube-upload if direct failed
    if not video_id and _HAS_PROGRESS:
        print("  [YT] Falling back to youtube-upload CLI...")
        client_secrets_path = str(CLIENT_SECRETS)
        cmd = [
            sys.executable, "-m", "youtube_upload.main",
            "--title", title, "--description", full_description,
            "--category", YOUTUBE_CATEGORY, "--tags", tags_str,
            "--default-language", YOUTUBE_LANGUAGE,
            "--client-secrets", client_secrets_path,
            "--playlist", YOUTUBE_PLAYLIST,
            "--embeddable", "True", "--privacy", "unlisted" if publish_at else "public",
            video_path,
        ]
        if YOUTUBE_CREDENTIALS.is_file():
            cmd.insert(cmd.index("--client-secrets"), "--credentials-file")
            cmd.insert(cmd.index("--client-secrets"), str(YOUTUBE_CREDENTIALS))
        print(f"  [YT] (fallback) Uploading...")
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
            if r.returncode != 0:
                print(f"  [FAIL] Upload failed: {r.stderr.strip()[:500]}")
                return None
            for line in r.stdout.strip().split("\n"):
                line = line.strip()
                if "youtube.com/watch?v=" in line:
                    video_id = line.split("v=")[-1].split("&")[0]
                    break
                elif "youtu.be/" in line:
                    video_id = line.split("youtu.be/")[-1].split("?")[0]
                    break
            if not video_id:
                last = r.stdout.strip().split("\n")[-1].strip()
                if last and len(last) in (10, 11, 12):
                    video_id = last
            if video_id:
                video_id = video_id.strip()
                print(f"  [OK] Uploaded: https://youtu.be/{video_id}")
        except Exception as e:
            print(f"  [FAIL] Fallback upload error: {e}")
            return None

    # Upload thumbnail if we have a video ID
    if video_id and not os.path.isfile(thumbnail_path):
        print("  [FAIL] No custom thumbnail available; refusing upload success")
        return None
    if video_id and os.path.isfile(thumbnail_path):
        if not _upload_thumbnail(video_id, thumbnail_path):
            print("  [FAIL] Video uploaded but custom thumbnail attachment failed")
            return None
    elif video_id:
        print("  [THUMB] no thumbnail generated - video uploaded WITHOUT thumbnail")

    return video_id


def _upload_thumbnail(video_id: str, thumbnail_path: str) -> bool:
    """Upload and attach thumbnail; False is a hard upload failure."""
    if not os.path.isfile(thumbnail_path) or not YOUTUBE_CREDENTIALS.is_file():
        print("  [FAIL] Thumbnail file or YouTube credentials missing")
        return False
    try:
        creds = _get_youtube_creds()
        if not creds:
            print("  [FAIL] YouTube credentials unavailable for thumbnail")
            return False
        with open(thumbnail_path, "rb") as fh:
            r = requests.post(
                f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={video_id}",
                headers={"Authorization": f"Bearer {creds.token}"},
                files={"thumbnail": fh}, timeout=30)
        if r.status_code == 200:
            print("  [OK] Thumbnail uploaded and attached")
            return True
        print(f"  [FAIL] Thumbnail upload failed: {r.status_code} {r.text[:300]}")
    except Exception as e:
        print(f"  [FAIL] Thumbnail upload error: {e}")
    return False


def _cd_srt_upload(video_id: str, all_tts_files: list, tts_text_map: dict,
                   episode_num: int) -> None:
    """Generate a timecoded SRT from the actual TTS input text (NOT audio
    transcription) and upload as YouTube native captions. Bypasses YouTube's
    STT auto-captions so subtitles match exactly what was spoken.
    """
    if not all_tts_files or not tts_text_map:
        print("  [captions] no TTS data for SRT - skipping")
        return
    import sys as _sys
    _parent = str(Path(__file__).parent.parent.resolve())
    if _parent not in _sys.path:
        _sys.path.insert(0, _parent)
    from srt_builder import (generate_srt_from_texts, upload_srt_to_youtube,
                             _ffprobe_duration)
    texts = [tts_text_map.get(f, "") for f in all_tts_files]
    durations = [_ffprobe_duration(f) for f in all_tts_files]
    if not any(t.strip() for t in texts):
        print("  [captions] no TTS text found - skipping SRT")
        return
    starts = []
    cursor = 0.0
    for d in durations:
        starts.append(cursor)
        cursor += d
    srt_path = RENDERED_VIDEO / f"ep{episode_num:03d}_captions.srt"
    generate_srt_from_texts(texts, durations, str(srt_path), start_times=starts)
    if srt_path.exists():
        creds = _get_youtube_creds()
        upload_srt_to_youtube(str(srt_path), video_id, creds)


def _add_video_to_playlist(video_id: str, playlist_title: str) -> bool:
    """Find or create a playlist by title, then add the video to it."""
    creds = _get_youtube_creds()
    if not creds:
        print(f"  [PLAYLIST] No credentials, skipping playlist addition")
        return False
    token = creds.token
    try:
        # Step 1: Search for existing playlist by title
        r = requests.get(
            "https://www.googleapis.com/youtube/v3/playlists?part=snippet&mine=true&maxResults=50",
            headers={"Authorization": f"Bearer {token}"},
            timeout=15
        )
        playlist_id = None
        if r.status_code == 200:
            for item in r.json().get("items", []):
                if item["snippet"]["title"] == playlist_title:
                    playlist_id = item["id"]
                    break
        if not playlist_id:
            # Step 2: Create the playlist
            print(f"  [PLAYLIST] Creating '{playlist_title}'...")
            body = json.dumps({
                "snippet": {
                    "title": playlist_title,
                    "description": "Auto-curated shorts from The Crayon Diet",
                },
                "status": {"privacyStatus": "public"}
            }).encode()
            r = requests.post(
                "https://www.googleapis.com/youtube/v3/playlists?part=snippet,status",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json"
                },
                data=body,
                timeout=15
            )
            if r.status_code in (200, 201):
                playlist_id = r.json().get("id")
                print(f"  [PLAYLIST] Created: {playlist_title} ({playlist_id})")
            else:
                print(f"  [PLAYLIST] Failed to create: {r.status_code} {r.text[:100]}")
                return False

        if playlist_id:
            # Step 3: Add video to playlist
            body = json.dumps({
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {
                        "kind": "youtube#video",
                        "videoId": video_id
                    }
                }
            }).encode()
            r = requests.post(
                "https://www.googleapis.com/youtube/v3/playlistItems?part=snippet",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json"
                },
                data=body,
                timeout=15
            )
            if r.status_code in (200, 201):
                print(f"  [PLAYLIST] Added to '{playlist_title}'")
                return True
            else:
                print(f"  [PLAYLIST] Failed to add: {r.status_code} {r.text[:100]}")
                return False
        return False
    except Exception as e:
        print(f"  [PLAYLIST] Error: {e}")
        return False


def _youtube_upload_short(video_path: str, titles: list[str],
                          episode_num: int, short_num: int,
                          topic: str = "", mode: str = "",
                          publish_at: str | None = None) -> str | None:
    """Upload a YouTube Short with progress bar."""
    if not os.path.isfile(video_path) or not CLIENT_SECRETS.is_file():
        return None
    if not YOUTUBE_CREDENTIALS.is_file():
        print(f"  [YT] Credentials not found, skipping short upload")
        return None

    title = f"{titles[0]} - Short {short_num}" if titles else f"#{episode_num:03d} - Short {short_num}"
    # Generate topic tags via LLM + merge with base tags
    llm_tags = _generate_tags(topic, mode, episode_num) if topic else []
    all_tags = YOUTUBE_BASE_TAGS + [t for t in llm_tags if t not in YOUTUBE_BASE_TAGS] + ["shorts", "youtubeshorts"]
    tags_str = ",".join(all_tags)
    disc_line = f"\n\n🎮 Join our Discord & watch episodes EARLY before they go public!\n{DISCORD_INVITE}"
    description = f"Clip from The Crayon Diet #{episode_num:03d}{disc_line}\n\nTags: {tags_str}"
    size_mb = os.path.getsize(video_path) / (1024*1024)
    print(f"\n  Short {short_num}: {title} ({size_mb:.0f}MB)")

    # Try schedule server first (uploads now, or defers to publish at right time)
    status, video_id = _upload_via_schedule_server(
        video_path=video_path,
        title=title,
        description=description,
        tags=all_tags,
        episode_num=episode_num,
        thumbnail_path="",
        publish_at=publish_at,
        is_short=True
    )
    if status == "scheduled":
        # Server will upload + publish at the scheduled time
        print(f"  [YT] Short queued on schedule server - will publish at {publish_at}")
        return "SCHEDULED"

    # Fallback: direct upload with progress bar
    if not video_id:
        print(f"  [YT] Attempting direct upload...")
        video_id = _upload_video_with_progress(video_path, title, description, tags_str, is_short=True, publish_at=publish_at)

    # Fallback to subprocess
    if not video_id and _HAS_PROGRESS:
        print(f"  [YT] (fallback) Uploading short {short_num}...")
        cmd = [
            sys.executable, "-m", "youtube_upload.main",
            "--title", title, "--description", description,
            "--category", YOUTUBE_CATEGORY, "--tags", tags_str,
            "--default-language", YOUTUBE_LANGUAGE,
            "--client-secrets", str(CLIENT_SECRETS),
            "--playlist", YOUTUBE_PLAYLIST,
            "--embeddable", "True", video_path,
        ]
        if YOUTUBE_CREDENTIALS.is_file():
            cmd.insert(cmd.index("--client-secrets"), "--credentials-file")
            cmd.insert(cmd.index("--client-secrets"), str(YOUTUBE_CREDENTIALS))
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
            if r.returncode != 0:
                print(f"  [FAIL] Short upload failed: {r.stderr[-200:]}")
                return None
            for line in r.stdout.strip().split("\n"):
                line = line.strip()
                if "youtu" in line and "v=" in line:
                    video_id = line.split("v=")[-1].split("&")[0]
                    break
            if not video_id:
                vid = r.stdout.strip().split("\n")[-1].strip()
                if vid and len(vid) > 5:
                    video_id = vid
            if video_id:
                print(f"  [OK] Short {short_num}: https://youtu.be/{video_id}")
        except Exception as e:
            print(f"  [FAIL] Short upload error: {e}")

    # Add to shorts playlist (only for immediate uploads - scheduled shorts
    # are handled by the schedule server when it uploads them)
    if video_id and video_id != "SCHEDULED":
        _add_video_to_playlist(video_id, YOUTUBE_SHORTS_PLAYLIST)

    return video_id or None


# ====================================================================
#  Short Queue Manager
# ====================================================================

def _load_short_queue() -> list[dict]:
    """Load the short upload queue from disk."""
    if SHORT_QUEUE_FILE.is_file():
        try:
            with open(SHORT_QUEUE_FILE) as f:
                return json.load(f)
        except:
            pass
    return []

def _save_short_queue(queue: list[dict]):
    """Save the short upload queue to disk."""
    with open(SHORT_QUEUE_FILE, "w") as f:
        json.dump(queue, f, indent=2)

def _get_next_short_publish_at(existing_queue: list[dict]) -> str:
    """Calculate the next available 2-hour slot for a short."""
    now = datetime.now(timezone.utc)
    # Find the latest publish_at in the queue (or use now)
    latest = now
    for item in existing_queue:
        pa = item.get("publish_at")
        if pa:
            try:
                dt = datetime.fromisoformat(pa.rstrip("Z"))
                if dt > latest:
                    latest = dt
            except:
                pass
    # If latest is in the past, start from now
    if latest < now:
        latest = now
    # Round up to the next 2-hour slot
    slot_minutes = 120
    total_minutes = int((latest - now).total_seconds() / 60) + 1
    if total_minutes < 0:
        total_minutes = 0
    # If no items in queue, publish immediately (now + 2h to allow processing)
    if not existing_queue:
        next_time = now + timedelta(minutes=2)
    else:
        next_time = latest + timedelta(minutes=slot_minutes)
    return next_time.strftime("%Y-%m-%dT%H:%M:%SZ")


def _queue_short(video_path: str, title: str, episode_num: int,
                 short_num: int, topic: str, mode: str,
                 publish_at: str | None = None) -> str:
    """Add a short to the queue and return the publish time."""
    queue = _load_short_queue()
    if not publish_at:
        publish_at = _get_next_short_publish_at(queue)
    queue.append({
        "path": video_path,
        "title": title,
        "episode_num": episode_num,
        "short_num": short_num,
        "topic": topic,
        "mode": mode,
        "publish_at": publish_at,
        "video_id": None,
        "status": "pending",
    })
    _save_short_queue(queue)
    return publish_at


def _mark_short_uploaded(video_path: str, video_id: str):
    """Mark a queued short as uploaded with its video ID."""
    queue = _load_short_queue()
    for item in queue:
        if item["path"] == video_path:
            item["video_id"] = video_id
            item["status"] = "uploaded"
            break
    _save_short_queue(queue)


def _post_creator_comment(video_id: str, topic: str, episode_num: int,
                          winner_name: str = "") -> bool:
    """Post a top-level creator comment on the just-uploaded video (#6).

    Requires the 'youtube.force-ssl' OAuth scope. YouTube's API does NOT expose
    comment PINNING, so the comment posts but won't be auto-pinned - pinning is
    a one-click Studio action. Fails open (silent skip) if scope/API rejects."""
    if not video_id or video_id == "SCHEDULED" or not CRAYON_FX.get("auto_comment", True):
        return False
    try:
        creds = _get_youtube_creds()
        if not creds or not creds.token:
            return False
        topic_short = re.sub(r'\s+', ' ', topic)[:120]
        text = (f"Episode #{episode_num:03d} is live! Topic: {topic_short}."
                + (f" Big Tony crowned {winner_name} the winner." if winner_name else "")
                + "\n\nWho had the wildest take? Drop your vote below."
                + f"\n\nJoin the Discord for early episodes: {DISCORD_INVITE}")
        body = {
            "snippet": {
                "videoId": video_id,
                "topLevelComment": {"snippet": {"textOriginal": text}}
            }
        }
        r = requests.post(
            "https://www.googleapis.com/youtube/v3/commentThreads?part=snippet",
            headers={"Authorization": f"Bearer {creds.token}",
                     "Content-Type": "application/json"},
            json=body, timeout=30
        )
        if r.status_code in (200, 201):
            print("  [COMMENT] Creator comment posted")
            return True
        print(f"  [WARN] Comment post failed (HTTP {r.status_code}) - scope may "
              f"not include youtube.force-ssl, or video is restricted")
        return False
    except Exception as e:
        print(f"  [WARN] Comment post failed: {e}")
        return False


def _discord_post_announcement(video_url: str, title: str, episode_num: int,
                                topic: str = "", mode: str = "",
                                winner_name: str = "", winner_score: int = 0):
    """Post a rich LLM-generated episode announcement to Discord channels."""
    if not DISCORD_BOT_TOKEN or not video_url:
        print(f"  [DISCORD] No bot token or video URL, skipping")
        return

    # Generate rich announcement via LLM
    content = None
    if topic:
        try:
            context_desc = f"Episode #{episode_num:03d}. Title: {title}. Topic: {topic}. Mode: {mode}."
            if winner_name:
                context_desc += f" Winner: {winner_name} ({winner_score} points)."
            msg = [
                {"role": "system", "content": "Write a punchy Discord announcement for a new episode of 'The Crayon Diet'. "
                 "Rules: Keep under 400 characters. Use bold (**) for the episode title. "
                 "Include the YouTube link at the end on its own line. "
                 "Hype, funny, makes people want to watch. No em dashes. One or two emojis max."},
                {"role": "user", "content": f"Write the announcement.\n\n{context_desc}\nURL: {video_url}"}
            ]
            data = json.dumps({"model": "gemma-4-e4b-uncensored-hauhaucs-aggressive",
                               "messages": msg, "max_tokens": 300, "temperature": 0.7}).encode()
            req = urllib.request.Request(LM_STUDIO_URL, data=data,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=120) as r:
                result = json.loads(r.read())
            ann_text = result["choices"][0]["message"]["content"].strip().strip("\"'")
            if ann_text and len(ann_text) > 20:
                content = ann_text
        except Exception as e:
            print(f"  [DISCORD] LLM announcement failed: {e}")

    if not content:
        content = (
            f"**The Crayon Diet - Episode #{episode_num:03d}**\n"
            f"{title}\n"
            f"{video_url}\n\n"
            f"New episode dropped! Watch the bots lose their minds."
        )

    headers = {"Authorization": f"Bot {DISCORD_BOT_TOKEN}", "Content-Type": "application/json",
               "User-Agent": "DiscordBot (https://discord.gg/RTjfPRHddB, 1.0)"}
    payload = {"content": content}
    posted = 0
    for cid in DISCORD_ANNOUNCE_CHANNELS:
        try:
            r = requests.post(
                f"https://discord.com/api/v10/channels/{cid}/messages",
                headers=headers, json=payload, timeout=15
            )
            if r.status_code == 200:
                posted += 1
                print(f"  [DISCORD] Posted to channel {cid}")
            elif r.status_code == 429:
                retry = int(r.headers.get("Retry-After", 5))
                print(f"  [DISCORD] Rate limited, waiting {retry}s...")
                time.sleep(retry)
                r = requests.post(
                    f"https://discord.com/api/v10/channels/{cid}/messages",
                    headers=headers, json=payload, timeout=15
                )
                if r.status_code == 200:
                    posted += 1
                    print(f"  [DISCORD] Posted to channel {cid}")
            else:
                print(f"  [DISCORD] Channel {cid}: HTTP {r.status_code} - {r.text[:100]}")
        except Exception as e:
            print(f"  [DISCORD] Channel {cid} error: {e}")
    if posted > 0:
        print(f"  [DISCORD] Announcement sent to {posted}/{len(DISCORD_ANNOUNCE_CHANNELS)} channels")


# ====================================================================
#  Game Engine
# ====================================================================

def _build_system_prompt(bot_key: str, mode: str, topic: str, context: list[str],
                         previous_speaker: str = "") -> str:
    """Build a debate prompt with strong topic adherence."""
    bot = BOTS[bot_key]
    mode_info = GAME_MODES[mode]
    debate_role = bot.get("debate_role", bot["personality"])

    base = (
        f"{debate_role}\n\n"
        f"TOPIC: {topic}\n"
        f"This is the ONLY topic being discussed today. Everything you say must be directly about this topic.\n\n"
        f"Current debate mode: {mode_info['name']}\n\n"
        f"CRITICAL RULES - MUST FOLLOW:\n"
        f"- DISCUSS THE CONTENT: Talk about what is actually happening in this topic — the facts, the events, the real details. Do NOT just repeat the topic headline or title.\n"
        f"- If you catch yourself saying the same thing twice, STOP and find an actual argument or opinion to give.\n"
        f"- Dive into the specifics and details of this topic. Don't be vague. Say something real about what's going on.\n"
        f"- Output ONLY what your character says out loud - NO stage directions, NO parentheses, NO asterisks, NO quotes around your speech\n"
        f"- NO descriptions like '(audience laughs)' or '[stands up]' or 'Music plays' - ONLY SPOKEN WORDS\n"
        f"- Speak in 3-5 natural sentences. Be substantive, not repetitive.\n"
        f"- Vary your language every round. Do NOT repeat the same phrases, words, or argument structure. Say something fresh.\n"
        f"- AGREE/DISAGREE RATIO: 65% of the time DISAGREE with the previous speaker, 35% of the time AGREE. "
        f"Mix it up naturally - don't always disagree just because. If they made a genuinely good point, cosign it. "
        f"But default to pushing back and offering your own take through your lens.\n"
        f"- Be opinionated but you CAN agree with other speakers if their point fits your worldview.\n"
        f"- NO emojis.\n"
        f"- NO meta-commentary about the show, the format, or the fact this is a debate.\n"
        f"- Your response goes DIRECTLY to text-to-speech. If it's not meant to be spoken, DON'T WRITE IT.\n"
        f"- You can use nicknames for yourself and other bots.\n"
    )

    if previous_speaker and previous_speaker != bot_key:
        prev_name = BOTS.get(previous_speaker, {}).get("name", "the previous speaker")
        base += f"\n\nThe previous speaker was {prev_name}. You may directly respond to their point, agree with it, or counter it - whichever is most natural."

    if context:
        recent = context[-6:]
        context_str = "\n".join(recent)
        base += f"\n\nRecent conversation:\n{context_str[-1000:]}"

    return base


def _generate_response(bot_key: str, mode: str, topic: str,
                       context: list[str], previous_speaker: str = "") -> str:
    """Generate a bot response with strong topic adherence."""
    system_prompt = _build_system_prompt(bot_key, mode, topic, context, previous_speaker)
    msg = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": f"The topic is: {topic}. Talk about the actual content and what is happening - not just the headline. Get into the specifics. Give your character's real take on what is going on here."}
    ]
    text = _llm_chat(msg, max_tokens=400, temp=0.85)
    text = re.sub(r'^["\']+|["\']+$', '', text)
    text = re.sub(r'^(Well|So|Look|Okay|Alright|Right|Listen|Now|Honestly|Frankly)[,\s]+', '', text, flags=re.IGNORECASE)
    text = text.strip()

    # Repetition guard: check for excessive reuse of the title string
    title_tokens = topic.split()[:8]
    title_words_lower = set(w.lower().strip(",.!?;:") for w in title_tokens if len(w) > 3)
    if title_words_lower:
        response_words_lower = set(w.lower().strip(",.!?;:") for w in text.split() if len(w) > 3)
        common = title_words_lower & response_words_lower
        overlap_ratio = len(common) / len(title_words_lower) if title_words_lower else 0
        if overlap_ratio > 0.7 and len(title_words_lower) >= 3:
            # Bots parroting the title — give a fallback
            text = _fallback_response(bot_key, topic)
            return text

    # Repetition guard: check for same first 5 chars repeated (e.g. "This is about this is about")
    words = text.split()
    if len(words) >= 8:
        seen_phrases = set()
        for i in range(len(words) - 3):
            phrase = " ".join(w.lower() for w in words[i:i+3])
            if phrase in seen_phrases:
                text = _fallback_response(bot_key, topic)
                break
            seen_phrases.add(phrase)

    return text if text else _fallback_response(bot_key, topic)


def _fallback_response(bot_key: str, topic: str) -> str:
    """Generate a fallback response that engages with content instead of repeating the title."""
    fallbacks = {
        "skibidi_sarah": (
            "OK so I skimmed this and honestly the vibes are all over the place. "
            "Like some of it makes sense if you squint but mostly it feels like a chaotic mess that needs a better PR team. Skibidi."
        ),
        "duck_pope": (
            "I have observed many such declarations rise and fall like the tides of time. "
            "This latest development is but another wave in an endless ocean of mortal ambition."
        ),
        "broccolini_biceps": (
            "Honestly if you just applied some discipline to this situation it would sort itself out. "
            "People need to wake up earlier and grind harder instead of complaining."
        ),
        "bro_tech": (
            "Big opportunity here honestly. Everyone's focused on the wrong thing while the real money "
            "is in the solution nobody's talking about. DM me for the white paper."
        ),
    }
    return fallbacks.get(bot_key, "Well this is certainly an interesting situation we have here.")


def _score_exchange(round_num: int, responses: list[tuple[str, str]], mode: str, topic: str):
    """Big Tony scores the round. Returns (spoken_text, {bot_key: earned_score}).

    The spoken text is the dramatic reaction (goes to context/intermissions).
    The score dict is parsed from a trailing 'SCORES:' block the prompt asks
    for, so standings reflect how well each bot actually argued instead of
    random noise. Fails open to an empty dict (caller keeps the random
    fallback) if the model doesn't emit a parseable block."""
    context = [f"Round {round_num} responses about: {topic}"]
    for bot_key, text in responses:
        context.append(f"{BOTS[bot_key]['name']}: {text}")

    msg = [
        {"role": "system", "content": (
            "You are Big Tony Mozarella, referee of The Crayon Diet. "
            f"TOPIC: {topic}. Current round: {round_num}. "
            "Rate each contestant's performance this round out of 20 "
            "(10 for how INSANE their take was + 10 for how well they DELIVERED it). "
            "Give a dramatic, funny reaction to each performance and give credit where due. "
            "CRITICAL: Talk about what each contestant SAID - refer to their actual arguments. "
            "NO talking about yourself. NO 'I think', 'I give', 'I say'. 3-5 sentences. "
            "Output ONLY spoken words. NO stage directions, NO quotes, NO asterisks.\n\n"
            "After your reaction, on a new line write SCORES: then one line per "
            "contestant with their full name and /20 total. Example:\n"
            "SCORES:\nDuck Pope 15\nBroccolini Biceps 12\nBro-Tech 9\nSkibidi Sarah 7"
        )},
        {"role": "user", "content": (
            "Score this round as Big Tony. React dramatically to each performance, "
            "give credit where due, then list the scores.\n" + "\n".join(context[1:])
        )}
    ]
    text = _llm_chat(msg, max_tokens=400, temp=0.85)

    score_dict = {}
    spoken = text
    if "SCORES:" in text.upper():
        head, _, tail = text.partition("SCORES:")
        spoken = head.strip()
        for line in tail.splitlines():
            m = re.match(r'^\s*([A-Za-z][A-Za-z \'-]*?)\s+(\d{1,3})\s*$', line.strip())
            if not m:
                continue
            nl = m.group(1).strip().lower()
            try:
                val = int(m.group(2))
            except ValueError:
                continue
            for k in BOT_KEYS:
                full = BOTS[k]["name"].lower()
                disp = BOTS[k].get("display_name", BOTS[k]["name"]).lower()
                if nl == full or nl == disp or (len(nl) >= 4 and (nl in full or full in nl)):
                    score_dict[k] = val
                    break
    return spoken, score_dict


def _generate_intermission(round_num: int, recent_scores: list[dict],
                           topic: str, mode: str) -> str:
    """Big Tony does a mid-show score announcement (every 5 rounds). Gets TTS and video."""
    summaries = "\n\n".join([s["text"] for s in recent_scores])
    round_start = recent_scores[0]["round"] if recent_scores else round_num
    msg = [
        {"role": "system", "content": (
            "You are Big Tony Mozarella, referee of The Crayon Diet. "
            "Give a score update for the last 5 rounds of the debate. "
            "Keep it focused on who's winning and why. Specific moments, specific praise or criticism. "
            "CRITICAL: Talk about the CONTESTANTS, not yourself. NO 'I think', 'I say', 'I give'. "
            "Just state the scores and who's ahead. 3-5 sentences. "
            "Output ONLY spoken words. NO stage directions, NO quotes, NO asterisks."
        )},
        {"role": "user", "content": f"Topic: {topic}. Round {round_start} to {round_num} score summaries:\n{summaries}\n\nGive your intermission score update - who's winning, who's slipping, what's the scoreboard look like."}
    ]
    return _llm_chat(msg, max_tokens=300, temp=0.85)


async def run_game(mode: str, topic: str, episode_num: int,
                   article_url: str = "", scheduled_time: str | None = None,
                   auto_upload: bool = True, custom_rounds: int | None = None,
                   render_order: str = "shorts_first", short_count: int = 10,
                   render_shorts: bool = True):
    """Run the full Crayon Diet game with parallel LLM + TTS pipeline."""
    print(f"\n{'='*60}")
    print(f"  THE CRAYON DIET - {GAME_MODES[mode]['name']}")
    print(f"  Episode #{episode_num:03d}")
    print(f"  Topic: {topic}")
    print(f"{'='*60}\n")

    rounds_per_para = GAME_MODES[mode]["rounds_per_para"]
    max_paras = GAME_MODES[mode]["max_paras"]
    context = []
    all_tts_files = []
    all_bot_keys = []
    tts_text_map = {}
    tts_results = {}  # {seq: {"file": path, "key": bot_key, "text": text}}
    tts_segments = []  # [(seq, bot_key, text, voice_ref, out_path), ...] for resume
    scores = {k: 0 for k in BOT_KEYS}
    score_by_file = {}  # {str(tts_file): scoreline} for the #5 score ticker
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    topic_slug = re.sub(r'[^a-zA-Z0-9]+', '_', topic[:40]).strip('_').lower()

    # Big Tony's score tracking - silent per-round + TTS intermissions
    big_tony_silent_scores = []  # [{"round": N, "text": "..."}, ...]
    big_tony_intermissions = []  # TTS intermission texts

    # -- Producer-Consumer TTS Pipeline --
    tts_queue = asyncio.Queue()
    tts_done = asyncio.Event()
    tts_seq = 0  # Monotonic counter to preserve ordering
    tts_failures = []  # [(seq, text, bot_key, voice_ref, attempts), ...]
    TTS_FAILURES_LOG = PROJECT_DIR / "tts_failures.log"
    MAX_TOTAL_RETRIES = 9  # Max total attempts per TTS item (3 initial + 6 re-queue)

    async def _tts_worker():
        """Background: drains tts_queue, 2 concurrent PocketTTS.
        Results stored by sequence number so ordering is preserved
        even though tasks complete out of order.
        Failed TTS items are re-queued at the front for retry (up to MAX_TOTAL_RETRIES).
        """
        sem = asyncio.Semaphore(2)
        pending = []
        while True:
            item = await tts_queue.get()
            if item is None:
                tts_queue.task_done()
                # Wait for all pending TTS tasks to finish before signalling done
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                tts_done.set()
                return
            text, voice_ref, path, bot_key, seq = item[:5]
            retry_count = item[5] if len(item) > 5 else 0
            async def _do(text, ref, p, bk, seq, retries):
                async with sem:
                    ps = str(p)
                    name = BOTS.get(bk, {}).get('name', bk)
                    ok = False
                    gt = 0
                    for attempt in range(3):
                        t0 = time.time()
                        ok = await asyncio.to_thread(_pocket_tts_generate, text, ref, ps)
                        gt = time.time() - t0
                        if ok:
                            cd = _get_audio_duration(ps)
                            print(f"    [TTS] {name}: gen {gt:.1f}s | clip {_fmt_time(cd)}{' (retry)' if retries > 0 or attempt > 0 else ''}")
                            tts_results[seq] = {"file": ps, "key": bk, "text": text}
                            break
                        else:
                            print(f"    [TTS] {name}: attempt {retries*3 + attempt + 1}/{MAX_TOTAL_RETRIES} failed{' (retrying...)' if attempt < 2 else ''}")
                            # Exponential backoff: 1s, 2s, 4s between immediate retries
                            await asyncio.sleep(1 * (2 ** attempt))
                    if not ok:
                        total_attempts = retries * 3 + 3
                        if total_attempts < MAX_TOTAL_RETRIES:
                            # Log failure and re-queue at front
                            print(f"    [TTS] {name}: RE-QUEUING (retry batch {retries+1})")
                            tts_failures.append((seq, text, bk, ref, retries + 1))
                            # Backoff before re-queue — server might be overloaded
                            await asyncio.sleep(3 * (retries + 1))
                            await tts_queue.put((text, ref, p, bk, seq, retries + 1))
                        else:
                            print(f"    [TTS] {name}: PERMANENT FAILURE after {MAX_TOTAL_RETRIES} attempts")
                            tts_failures.append((seq, text, bk, ref, "PERMANENT"))
                            # Write failure log immediately
                            _write_tts_failure_log(TTS_FAILURES_LOG, episode_num, seq, text, bk, ref, "PERMANENT")
                    tts_queue.task_done()
            task = asyncio.create_task(_do(text, voice_ref, path, bot_key, seq, retry_count))
            pending.append(task)
            # Prune completed tasks from pending list periodically
            pending = [t for t in pending if not t.done()]

    tts_worker_task = asyncio.create_task(_tts_worker())

    # -- Fetch article paragraphs (BEFORE intro so Big Tony introduces the headline) --
    article_paragraphs = []
    fetch_url = article_url if article_url else (topic if topic.startswith("http") else "")
    if fetch_url:
        article_paragraphs = fetch_article_paragraphs(fetch_url)
        if article_paragraphs:
            # LLM relevance rating: discard paragraphs scoring <= 4/10 so
            # off-topic webpage content (ads, self-promo) never reaches context
            article_paragraphs = _rate_paragraph_relevance(topic, article_paragraphs)
        if not article_paragraphs:
            print(f"  [FAIL] Could not fetch article content. Starting over...")
            print(f"  [FAIL] Topic was: {topic}")
            raise ArticleFetchError  # Caught by main() to restart
    if article_paragraphs:
        # Enrich topic with actual article content so bots discuss substance, not just the headline
        first_para = re.sub(r'\s+', ' ', article_paragraphs[0]).strip()[:200]
        if topic.startswith("http"):
            # Manual URL input — replace bare URL with descriptive topic
            topic = first_para
        else:
            # RSS title — enrich with article content
            topic = f"{topic}: {first_para}"
        context.append(f"Article content: {article_paragraphs[0][:500]}")
        print(f"  [TOPIC] Enriched with article content")

    # -- Round 0: Big Tony Intro --
    print(f"\n  Big Tony Mozarella: INTRO")
    intro = _llm_chat([
        {"role": "system", "content": BOTS[REFEREE_KEY].get("debate_role", BOTS[REFEREE_KEY]["personality"]) + f"\n\nTOPIC (tonight's headline): {topic}\nOpen the show and INTRODUCE this headline to the audience — announce exactly what tonight's debate is about, then hype the contestants and the stakes. CRITICAL: Output ONLY spoken words. NO stage directions, NO parentheses, NO asterisks, NO quotes. 3-5 sentences. Big energy. You can use nicknames."},
        {"role": "user", "content": f"Open The Crayon Diet show and introduce tonight's headline: {topic}. Mode: {GAME_MODES[mode]['name']}. Episode #{episode_num:03d}. Go!"}
    ], max_tokens=300, temp=0.85)
    print(f"    {intro}")

    tts_file = TTS_TEMP / f"big_tony_intro_{timestamp}.wav"
    tts_seq += 1
    await tts_queue.put((intro, BOTS[REFEREE_KEY]["voice_ref"], tts_file, REFEREE_KEY, tts_seq))
    tts_segments.append((tts_seq, REFEREE_KEY, intro, str(BOTS[REFEREE_KEY]["voice_ref"]), str(tts_file)))
    score_by_file[str(tts_file)] = _format_scoreline(scores)
    print(f"  [TTS] intro queued")
    context.append(f"Big Tony Mozarella (Referee): {intro}")
    # Drain the intro TTS before any LLM (round 1) so LM Studio and PocketTTS
    # never run on the GPU at the same time.
    await tts_queue.join()

    # Calculate rounds targeting ~48 when using article paragraphs
    TARGET_ROUNDS = 48
    MIN_ROUNDS = 12
    if custom_rounds is not None:
        total_rounds = custom_rounds
        actual_paras = max(1, custom_rounds // GAME_MODES[mode]["rounds_per_para"])
        print(f"  Rounds: {total_rounds} (custom)")
        repeat_count = 1
    elif article_paragraphs and mode == "debate":
        # 1 round per article paragraph (Joe 2026-08-14) - each paragraph is
        # debated exactly once, no repetition. Cap at max_paras (e.g. 10) so a
        # long article never generates 100+ rounds / hours of audio.
        actual_paras = min(len(article_paragraphs), GAME_MODES[mode]["max_paras"])
        article_paragraphs = article_paragraphs[:actual_paras]
        if actual_paras > 0:
            repeat_count = 1
            total_rounds = actual_paras
        else:
            repeat_count = 1
            total_rounds = max(rounds_per_para, MIN_ROUNDS)
        print(f"  1 round per paragraph | Rounds: {total_rounds}, Paragraphs: {actual_paras}")
    else:
        actual_paras = 1
        repeat_count = 1
        total_rounds = max(actual_paras * rounds_per_para, MIN_ROUNDS)
        print(f"  Target: ~{TARGET_ROUNDS}r | Rounds: {total_rounds}")

    article_contexts = []
    if article_paragraphs and mode == "debate":
        article_contexts = []
        for _ in range(repeat_count):
            article_contexts.extend(article_paragraphs)

    round_num = 0
    last_speaker_of_round = ""
    for para_idx in range(max(actual_paras, total_rounds)):
        if round_num >= total_rounds:
            break
        current_para = ""
        if article_contexts and para_idx < len(article_contexts):
            current_para = article_contexts[para_idx]

        sub_rounds = 1 if article_contexts else max(rounds_per_para, MIN_ROUNDS)
        for sub_round in range(sub_rounds):
            round_num += 1
            if round_num > total_rounds:
                break

            print(f"[TASK START] round-{round_num}", flush=True)
            print(f"\n  {'-'*50}")
            print(f"  ROUND {round_num}/{total_rounds}")
            if current_para and current_para.strip():
                para_display = re.sub(r'\s+', ' ', current_para).strip()[:80]
                print(f"  [PARA] {para_display}...")
            print(f"  {'-'*50}")

            round_responses = []

            if current_para and current_para.strip():
                context.append(f"Context: {current_para[:500]}")

            round_order = BOT_KEYS.copy()
            random.shuffle(round_order)
            # Anti-adjacency: re-roll until the bot that spoke last round
            # is NOT first this round (never 2 turns in a row)
            while round_num > 1 and round_order[0] == last_speaker_of_round:
                random.shuffle(round_order)

            for i, bot_key in enumerate(round_order):
                prev_speaker = round_order[i - 1] if i > 0 else (REFEREE_KEY if round_num > 1 else "")
                print(f"\n  {BOTS[bot_key]['display_name']}:")

                response = _generate_response(bot_key, mode, topic, context, previous_speaker=prev_speaker)
                print(f"    {response}")

                # Queue TTS for background worker, continue LLM immediately
                tts_file = TTS_TEMP / f"{bot_key}_r{round_num}_{timestamp}.wav"
                tts_seq += 1
                await tts_queue.put((response, BOTS[bot_key]["voice_ref"], str(tts_file), bot_key, tts_seq))
                tts_segments.append((tts_seq, bot_key, response, str(BOTS[bot_key]["voice_ref"]), str(tts_file)))
                score_by_file[str(tts_file)] = _format_scoreline(scores)
                context.append(f"{BOTS[bot_key]['name']}: {response}")
                round_responses.append((bot_key, response))

            # Drain this round's TTS BEFORE Big Tony's scoring LLM so LM Studio
            # and PocketTTS never run on the GPU at the same time (Joe 2026-08-14).
            await tts_queue.join()

            # Track last speaker for anti-adjacency on next round
            last_speaker_of_round = round_order[-1]

            # Big Tony SILENT scoring (no TTS, stored for context + intermissions)
            print(f"\n  Big Tony Mozarella: SILENT SCORING")
            score_text, judged_scores = _score_exchange(round_num, round_responses, mode, topic)
            print(f"    {score_text[:150]}...")
            big_tony_silent_scores.append({"round": round_num, "text": score_text})
            context.append(f"Big Tony Mozarella (Referee): {score_text}")

            # Accumulate EARNED (LLM-judged) scores; fall back to random if unparsed
            if judged_scores:
                for bot_key in BOT_KEYS:
                    scores[bot_key] += judged_scores.get(bot_key, 0)
            else:
                for bot_key in BOT_KEYS:
                    scores[bot_key] += random.randint(8, 18)

            # Every 5 rounds: Big Tony intermission score announcement (TTS + video)
            if round_num % 5 == 0 or round_num == total_rounds:
                recent = big_tony_silent_scores[-5:]
                print(f"\n  Big Tony Mozarella: INTERMISSION SCORE UPDATE (rounds {recent[0]['round']}-{round_num})")
                intermission = _generate_intermission(round_num, recent, topic, mode)
                print(f"    {intermission}")
                tts_inter = TTS_TEMP / f"big_tony_intermission_{round_num}_{timestamp}.wav"
                tts_seq += 1
                await tts_queue.put((intermission, BOTS[REFEREE_KEY]["voice_ref"], str(tts_inter), REFEREE_KEY, tts_seq))
                tts_segments.append((tts_seq, REFEREE_KEY, intermission, str(BOTS[REFEREE_KEY]["voice_ref"]), str(tts_inter)))
                score_by_file[str(tts_inter)] = _format_scoreline(scores)
                context.append(f"Big Tony Mozarella (Score Update): {intermission}")
                big_tony_intermissions.append(intermission)
                print(f"  [TTS] intermission queued")
                await tts_queue.join()   # drain intermission TTS before next round LLM

            # Progress bar
            pct = int(round_num / total_rounds * 100)
            bar_len = 30
            filled = int(bar_len * round_num / total_rounds)
            bar = "=" * filled + "-" * (bar_len - filled)
            print(f"  [{bar}] Round {round_num}/{total_rounds} ({pct}%)")
            print(f"[TASK DONE] round-{round_num}", flush=True)

            await asyncio.sleep(0.3)

    print("[TASK START] final-production", flush=True)
    # -- WINNER ANNOUNCEMENT (always TTS, always in video) --
    print(f"\n  FINAL SCORES")
    for k, v in sorted(scores.items(), key=lambda x: x[1], reverse=True):
        print(f"    {BOTS[k]['name']}: {v} points")
    print(f"\n  Big Tony Mozarella: WINNER ANNOUNCEMENT")

    winner_key = max(scores.items(), key=lambda x: x[1])
    winner_name = BOTS.get(winner_key[0], {}).get("name", "Unknown")

    # Build context from intermission score announcements
    intermission_context = "\n".join(
        f"Score update: {t}" for t in big_tony_intermissions[-3:]
    ) if big_tony_intermissions else "No intermission updates."

    winner_msg = [
        {"role": "system", "content": (
            "You are Big Tony Mozarella, referee of The Crayon Diet. "
            "Announce the WINNER of today's debate based on your score updates. "
            "CRITICAL: Talk about the CONTESTANTS and their performance. "
            "NO talking about yourself. NO 'I think', 'I declare', 'I say'. "
            "Just state the final results: who won, their score, "
            "a quick summary of their performance. 3-4 sentences. "
            "Output ONLY spoken words. NO stage directions, NO quotes."
        )},
        {"role": "user", "content": f"Topic: {topic}\n\nYour previous score updates:\n{intermission_context}\n\nWinner: {winner_name} with {winner_key[1]} points.\n\nAnnounce the results."}
    ]
    winner_text = _llm_chat(winner_msg, max_tokens=250, temp=0.85)
    print(f"    {winner_text}")

    tts_winner = TTS_TEMP / f"big_tony_winner_{timestamp}.wav"
    tts_seq += 1
    await tts_queue.put((winner_text, BOTS[REFEREE_KEY]["voice_ref"], str(tts_winner), REFEREE_KEY, tts_seq))
    tts_segments.append((tts_seq, REFEREE_KEY, winner_text, str(BOTS[REFEREE_KEY]["voice_ref"]), str(tts_winner)))
    score_by_file[str(tts_winner)] = _format_scoreline(scores)
    print(f"  [TTS] winner queued")
    await tts_queue.join()   # drain winner TTS before saving resume state

    # -- Save resume state (all LLM text captured, TTS pending) --
    _save_resume_state(
        RESUME_FILE, episode_num, mode, topic, article_url, scheduled_time,
        timestamp, tts_segments, {}, {}, {}, 0, 0,
        stage="tts"
    )

    # Signal TTS worker to stop
    await tts_queue.put(None)
    await tts_done.wait()

    # Collect results — reconstruct ordered lists from seq-keyed dict
    sorted_seqs = sorted(tts_results.keys())
    all_tts_files = [tts_results[s]["file"] for s in sorted_seqs]
    all_bot_keys = [tts_results[s]["key"] for s in sorted_seqs]
    tts_text_map = {tts_results[s]["file"]: tts_results[s]["text"] for s in sorted_seqs}
    score_lines = [score_by_file.get(tts_results[s]["file"], "") for s in sorted_seqs]

    # -- TTS Failure Summary --
    permanent_fails = [f for f in tts_failures if f[4] == "PERMANENT"]
    requeued = [f for f in tts_failures if f[4] != "PERMANENT"]
    if permanent_fails:
        print(f"\n  {'='*50}")
        print(f"  TTS FAILURES")
        print(f"  {'='*50}")
        print(f"  {len(permanent_fails)} permanent failures logged to {TTS_FAILURES_LOG}")
        for f in permanent_fails:
            seq_id, text, bot_key, ref, _ = f
            name = BOTS.get(bot_key, {}).get("name", bot_key)
            print(f"    [MISSING] Seq {seq_id} | {name}: \"{text[:60]}...\"")
        # Write all failures to log file at once
        for f in permanent_fails:
            _write_tts_failure_log(TTS_FAILURES_LOG, episode_num, f[0], f[1], f[2], f[3], "PERMANENT")
        print(f"  [WARN] {len(permanent_fails)} TTS segments will be MISSING from video/audio")
        total_seqs = sorted_seqs[-1] if sorted_seqs else 0
        print(f"  [WARN] Expected ~{total_seqs} segments, got {len(sorted_seqs)}")
    if requeued:
        print(f"  [OK] {len(requeued)} segments required re-queuing but eventually completed")

    # Update resume state after TTS complete
    _save_resume_state(
        RESUME_FILE, episode_num, mode, topic, article_url, scheduled_time,
        timestamp, tts_segments, [], [],
        scores, winner_name, winner_key[1],
        stage="tts_done"
    )

    # -- #2 COLD-OPEN HOOK: pull the single best line to the very front --
    cold_open_line = ""
    cold_open_key = BOT_KEYS[0]
    if CRAYON_FX["cold_open"] and sorted_seqs:
        try:
            candidates = []
            for s in sorted_seqs:
                rec = tts_results[s]
                if rec["key"] in BOT_KEYS and len(rec["text"].split()) >= 4:
                    candidates.append((rec["key"], rec["text"]))
            if candidates:
                chosen = None
                try:
                    sel = _llm_chat([
                        {"role": "system", "content": "You pick the single most quotable, punchy, scroll-stopping line from a debate to use as a cold-open hook. Output ONLY the exact chosen line word for word. No quotes, no commentary, no labels."},
                        {"role": "user", "content": "Pick the ONE line that would make someone stop scrolling:\n" + "\n---\n".join([t for _, t in candidates[:40]])}
                    ], max_tokens=140, temp=0.3).strip()
                    if sel:
                        for k, t in candidates:
                            t_norm = " ".join(t.split()).lower()
                            s_norm = " ".join(sel.split()).lower()
                            if t_norm in s_norm or s_norm in t_norm:
                                chosen = (k, t)
                                break
                        if chosen is None:
                            best = None; best_score = -1
                            for k, t in candidates:
                                wt = " ".join(t.split()).lower().split()
                                ws = " ".join(sel.split()).lower().split()
                                common = 0
                                for a, b in zip(wt, ws):
                                    if a == b: common += 1
                                    else: break
                                if common > best_score:
                                    best_score = common; best = (k, t)
                            chosen = best
                except Exception:
                    chosen = None
                if chosen is None:
                    # Deterministic fallback: shortest punchy debater line.
                    chosen = min(candidates, key=lambda x: len(x[1].split()))
                cold_open_key, cold_open_line = chosen
        except Exception as e:
            print(f"  [COLD-OPEN] Skipped ({e})")

    if cold_open_line:
        co_file = TTS_TEMP / f"cold_open_{timestamp}.wav"
        if _pocket_tts_generate(cold_open_line, BOTS[cold_open_key]["voice_ref"], str(co_file)):
            print(f"  [COLD-OPEN] {BOTS[cold_open_key]['name']}: {cold_open_line[:70]}")
            all_tts_files.insert(0, str(co_file))
            all_bot_keys.insert(0, cold_open_key)
            tts_text_map[str(co_file)] = cold_open_line
            score_by_file[str(co_file)] = _format_scoreline(scores)
            score_lines.insert(0, _format_scoreline(scores))  # keep aligned with all_tts_files
            print(f"  [COLD-OPEN] Hook prepended: {len(all_tts_files)} segments total")
        else:
            print("  [COLD-OPEN] TTS failed, skipping hook")

    # -- Generate 3 Titles --
    titles = _generate_titles(topic, episode_num, mode)
    print(f"\n  Title 1: {titles[0]}")
    print(f"  Title 2: {titles[1]}")
    print(f"  Title 3: {titles[2]}")

    # Update resume state
    _save_resume_state(RESUME_FILE, episode_num, mode, topic, article_url, scheduled_time,
                       timestamp, tts_segments, titles, [],
                       scores, winner_name, winner_key[1], stage="shorts")

    # -- SHORTS --
    short_paths = []
    if render_shorts:
        print(f"\n  {'='*50}")
        print(f"  SHORTS PIPELINE")
        print(f"  {'='*50}")
        short_paths = _render_shorts(all_tts_files, all_bot_keys, episode_num, topic, tts_text_map,
                                      upload_titles=titles, upload_mode=mode, upload_publish_at=scheduled_time,
                                      max_shorts=short_count, score_by_file=score_by_file)
    else:
        print(f"\n  [SKIP] Shorts skipped (render_shorts=off)")

    # Update resume state after shorts
    _save_resume_state(RESUME_FILE, episode_num, mode, topic, article_url, scheduled_time,
                       timestamp, tts_segments, titles, short_paths,
                       scores, winner_name, winner_key[1], stage="audio")

    # -- AUDIO PIPELINE --
    print(f"\n  {'='*50}")
    print(f"  AUDIO (long-form)")
    print(f"  {'='*50}")
    if len(all_tts_files) < 2:
        print("  [FAIL] Not enough TTS files to render audio")
        return
    audio_name = f"ep{episode_num}_{topic_slug}_{timestamp}.mp3"
    audio_path = str(RENDERED_AUDIO / audio_name)
    # Story-adaptive music: the debate's own text drives the bed prompts.
    _crayon_story = " ".join(
        t for t in tts_text_map.values() if isinstance(t, str))
    if topic:
        _crayon_story = f"Topic: {topic}. " + _crayon_story
    _mix_audio(all_tts_files, audio_path, story_text=_crayon_story,
               bot_keys=all_bot_keys, tts_text_map=tts_text_map,
               episode_num=episode_num)

    # Update resume state after audio
    _save_resume_state(RESUME_FILE, episode_num, mode, topic, article_url, scheduled_time,
                       timestamp, tts_segments, titles, short_paths,
                       scores, winner_name, winner_key[1], stage="video")

    # -- VIDEO RENDER --
    print(f"\n  {'='*50}")
    print(f"  VIDEO (long-form)")
    print(f"  {'='*50}")
    video_name = f"ep{episode_num}_{topic_slug}_{timestamp}.mp4"
    video_path = str(RENDERED_VIDEO / video_name)
    video_ok = _render_video(all_tts_files, all_bot_keys, audio_path, video_path, topic,
                             score_lines=score_lines, hook_text=cold_open_line)
    if not video_ok or not (os.path.isfile(video_path) and os.path.getsize(video_path) > 1000000):
        print(f"  [FAIL] Video render did not produce output - resume state kept for retry")
        return

    # -- SUBTITLES (long-form 16:9) --
    _burn_full_video_subtitles(video_path, all_tts_files, all_bot_keys, tts_text_map)

    # Update resume state after video
    _save_resume_state(RESUME_FILE, episode_num, mode, topic, article_url, scheduled_time,
                       timestamp, tts_segments, titles, short_paths,
                       scores, winner_name, winner_key[1], stage="thumbnail")

    # -- THUMBNAIL --
    print(f"\n  {'='*50}")
    print(f"  THUMBNAIL")
    print(f"  {'='*50}")
    thumb_name = f"ep{episode_num}_{topic_slug}_{timestamp}.png"
    thumb_path = str(THUMBNAILS_DIR / thumb_name)
    thumb_ok = _generate_thumbnail(topic, thumb_path)

    # -- YOUTUBE UPLOAD (long-form) --
    # Build YouTube chapters from the segment timeline (#5)
    chapters = _build_chapters(all_tts_files, all_bot_keys, has_cold_open=bool(cold_open_line))
    if chapters:
        print(f"\n  Chapters:\n{chapters}")
    video_id = None
    if auto_upload:
        # Generate clickbaity description via LLM, fallback to static
        llm_desc = _generate_description(topic, episode_num, mode, winner_name, winner_key[1])
        if llm_desc:
            description = llm_desc
        else:
            description = (
                f"The Crayon Diet - Episode #{episode_num:03d}\n"
                f"Mode: {GAME_MODES[mode]['name']}\n"
                f"Topic: {topic}\n"
                f"Winner: {winner_name} ({winner_key[1]} points)\n\n"
                f"Five politically-illiterate bots debate the issues of the day "
                f"while Big Tony Mozarella referees. Real politics. "
                f"Fully unhinged opinions. Refereed by a mozzarella ball in a Bunnings garden chair.\n\n"
                f"#CrayonDiet #AIDebate #PoliticalComedy"
            )
        video_id = _youtube_upload(video_path, thumb_path if thumb_ok else "", titles, description, episode_num, topic, mode, publish_at=scheduled_time, chapters=chapters)
    else:
        print(f"\n  [SKIP] YouTube upload skipped (auto_upload=off)")

    # Episode counter ticks forward only on successful upload/queue
    if video_id:
        EPISODE_COUNTER_FILE.write_text(str(episode_num))
        print(f"  [OK] Episode #{episode_num:03d} counter saved")
        # SRT + native captions (from TTS input text, NOT audio STT)
        if video_id != "SCHEDULED":
            _cd_srt_upload(video_id, all_tts_files, tts_text_map,
                           episode_num)

    # -- Discord announcement (1 min after every upload) --
    # Skip for scheduled (SCHEDULED) - schedule server posts Discord at publish time
    if video_id and video_id != "SCHEDULED":
        # Post a creator comment on the fresh upload (#6)
        _post_creator_comment(video_id, topic, episode_num, winner_name=winner_name)
        video_url = f"https://youtu.be/{video_id}"
        print(f"\n  {'='*50}")
        print(f"  DISCORD ANNOUNCEMENT")
        print(f"  {'='*50}")
        print(f"  [DISCORD] Waiting 60s before posting...")
        await asyncio.sleep(60)
        _discord_post_announcement(video_url, titles[0] if titles else "", episode_num,
                                    topic=topic, mode=mode,
                                    winner_name=winner_name, winner_score=winner_key[1])

    # -- SUMMARY --
    print(f"\n  {'='*50}")
    print(f"  EPISODE #{episode_num:03d} COMPLETE")
    print(f"  {'='*50}")
    print(f"  Audio:    {audio_path}")
    print(f"  Video:    {video_path}")
    print(f"  Thumb:    {thumb_path}")
    print(f"  Rounds:   {round_num}")
    print(f"  Segments: {len(all_tts_files)}")
    print(f"  Winner:   {winner_name} ({winner_key[1]} points)")
    if video_id and video_id != "SCHEDULED":
        print(f"  YouTube:  https://youtu.be/{video_id}")
    elif video_id == "SCHEDULED":
        print(f"  YouTube:  QUEUED - schedule server will upload & publish at {scheduled_time}")
    print(f"  Titles:")
    for t in titles:
        print(f"    - {t}")

    # Cleanup
    # Delete resume state on successful completion
    try:
        if RESUME_FILE.exists():
            print(f"  [STATE] Resume state retained: {RESUME_FILE}")
            print(f"  [STATE] Resume state retained: {RESUME_FILE}")
    except:
        pass

    if all_tts_files:
        for f in all_tts_files:
            try: os.unlink(f)
            except: pass


# ====================================================================
#  CLI Entry Point
# ====================================================================

def print_banner():
    banner = r"""
  ==============================================
        THE CRAYON DIET
    Real politics. Fully unhinged opinions.
     Refereed by a mozzarella ball in a
             Bunnings garden chair.
  ==============================================
    """
    print(banner)


    print("[TASK DONE] final-production", flush=True)


async def _resume_episode(state: dict):
    """Resume a partially-completed episode from saved state.
    
    Scans for existing TTS files, regenerates missing ones,
    then runs the full pipeline from shorts onward.
    """
    episode_num = state["episode_num"]
    mode = state["mode"]
    topic = state["topic"]
    article_url = state.get("article_url", "")
    scheduled_time = state.get("scheduled_time")
    timestamp = state["timestamp"]
    segments = state["segments"]  # list of {seq, bot_key, text, voice_ref, out_file}
    scores = state.get("scores", {})
    winner_name = state.get("winner_name", "")
    winner_score = state.get("winner_score", 0)
    titles = state.get("titles", [])
    short_paths = state.get("short_paths", [])
    stage = state.get("stage", "tts")

    print(f"\n{'='*60}")
    print(f"  RESUME - The Crayon Diet Episode #{episode_num:03d}")
    print(f"  Stage: {stage}")
    print(f"  Segments: {len(segments)}")
    print(f"{'='*60}\n")

    # Determine which TTS files need to be regenerated
    tts_results = {}
    missing = 0
    existing = 0
    for seg in segments:
        seq = seg["seq"]
        out_file = seg.get("out_file", "")
        bot_key = seg["bot_key"]
        text = seg["text"]
        voice_ref = seg.get("voice_ref", "")
        result = None

        if out_file and os.path.isfile(out_file):
            dur = _get_audio_duration(out_file)
            if dur > 0.5:
                result = {"file": out_file, "key": bot_key, "text": text}
                existing += 1

        if result:
            tts_results[seq] = result
        else:
            # Need to regenerate
            missing += 1
            print(f"  [TTS] Missing seq {seq}: {BOTS.get(bot_key, {}).get('name', bot_key)}")
            if not out_file:
                # Generate a filename
                out_file = str(TTS_TEMP / f"seg_{seq}_{timestamp}.wav")

            # Try TTS generation
            print(f"    [TTS] Generating...", end=" ", flush=True)
            t0 = time.time()
            ok = _pocket_tts_generate(text, voice_ref, out_file)
            gt = time.time() - t0
            if ok and os.path.isfile(out_file):
                cd = _get_audio_duration(out_file)
                print(f"gen {gt:.1f}s | clip {_fmt_time(cd)}")
                tts_results[seq] = {"file": out_file, "key": bot_key, "text": text}
            else:
                print(f"FAILED - skipping this segment")

    print(f"\n  [RESUME] TTS: {existing} existing, {len(tts_results) - existing} regenerated, "
          f"{missing - (len(tts_results) - existing)} still missing")

    if len(tts_results) < 2:
        print(f"  [FAIL] Not enough TTS segments to continue (need 2, have {len(tts_results)})")
        return

    # Reconstruct ordered lists
    sorted_seqs = sorted(tts_results.keys())
    all_tts_files = [tts_results[s]["file"] for s in sorted_seqs]
    all_bot_keys = [tts_results[s]["key"] for s in sorted_seqs]
    tts_text_map = {tts_results[s]["file"]: tts_results[s]["text"] for s in sorted_seqs}

    # Continue pipeline from saved stage
    topic_slug = re.sub(r'[^a-zA-Z0-9]+', '_', topic[:40]).strip('_').lower()

    # Ask for render options if stage is before shorts rendering
    render_order = state.get("render_order", "shorts_first")
    short_count = state.get("short_count", 10)

    render_shorts = state.get("render_shorts", True)

    if stage in ("tts", "tts_done") and "render_shorts" not in state:
        print(f"\n  {'='*50}")
        print(f"  RENDER OPTIONS")
        print(f"  {'='*50}")
        sh_raw = input(f"\n  Render shorts? [Y/n]: ").strip().lower()
        render_shorts = sh_raw not in ("n", "no")
        if render_shorts:
            sc_raw = input(f"\n  How many shorts? (enter for {short_count}): ").strip()
            try:
                short_count = max(1, int(sc_raw)) if sc_raw else short_count
            except ValueError:
                short_count = short_count if short_count else 10
        print(f"  Shorts: {'ON (' + str(short_count) + ' max)' if render_shorts else 'OFF'}")

        # Save to state for future resume
        state["render_shorts"] = render_shorts
        state["short_count"] = short_count

    # Generate titles if not done
    if not titles:
        print(f"\n  [RESUME] Generating titles...")
        titles = _generate_titles(topic, episode_num, mode)

    # Define paths for all render stages upfront (needed across conditionals)
    audio_name = f"ep{episode_num}_{topic_slug}_{timestamp}.mp3"
    audio_path = str(RENDERED_AUDIO / audio_name)
    video_name = f"ep{episode_num}_{topic_slug}_{timestamp}.mp4"
    video_path = str(RENDERED_VIDEO / video_name)

    # Shorts
    if render_shorts and stage in ("tts", "tts_done", "shorts"):
        print(f"\n  {'='*50}")
        print(f"  SHORTS PIPELINE")
        print(f"  {'='*50}")
        short_paths = _render_shorts(all_tts_files, all_bot_keys, episode_num, topic, tts_text_map,
                                      upload_titles=titles, upload_mode=mode,
                                      max_shorts=short_count)

    # Audio
    if stage in ("tts", "tts_done", "shorts", "audio"):
        print(f"\n  {'='*50}")
        print(f"  AUDIO (long-form)")
        print(f"  {'='*50}")
        # Skip if audio already exists
        if os.path.isfile(audio_path) and _get_audio_duration(audio_path) > 10:
            print(f"  [RESUME] Audio exists, skipping")
        else:
            _crayon_story = " ".join(
                t for t in tts_text_map.values() if isinstance(t, str))
            if topic:
                _crayon_story = f"Topic: {topic}. " + _crayon_story
            _mix_audio(all_tts_files, audio_path, story_text=_crayon_story,
               bot_keys=all_bot_keys, tts_text_map=tts_text_map)

    # Video
    if stage in ("tts", "tts_done", "shorts", "audio", "video"):
        print(f"\n  {'='*50}")
        print(f"  VIDEO (long-form)")
        print(f"  {'='*50}")
        video_ok = os.path.isfile(video_path) and os.path.getsize(video_path) > 1000000
        if video_ok:
            print(f"  [RESUME] Video exists, skipping")
        else:
            video_ok = _render_video(all_tts_files, all_bot_keys, audio_path, video_path, topic)
        if not video_ok or not (os.path.isfile(video_path) and os.path.getsize(video_path) > 1000000):
            print(f"  [FAIL] Video render did not produce output - resume state kept for retry")
            return

        # -- SUBTITLES (long-form 16:9) --
        _burn_full_video_subtitles(video_path, all_tts_files, all_bot_keys, tts_text_map)

    # Thumbnail
    thumb_name = f"ep{episode_num}_{topic_slug}_{timestamp}.png"
    thumb_path = str(THUMBNAILS_DIR / thumb_name)
    thumb_ok = False
    if stage in ("tts", "tts_done", "shorts", "audio", "video", "thumbnail"):
        print(f"\n  {'='*50}")
        print(f"  THUMBNAIL")
        print(f"  {'='*50}")
        if os.path.isfile(thumb_path) and os.path.getsize(thumb_path) > 1000:
            print(f"  [RESUME] Thumbnail exists, skipping")
            thumb_ok = True
        else:
            thumb_ok = _generate_thumbnail(topic, thumb_path)

    # Description
    llm_desc = _generate_description(topic, episode_num, mode, winner_name, winner_score)
    if llm_desc:
        description = llm_desc
    else:
        description = (
            f"The Crayon Diet - Episode #{episode_num:03d}\n"
            f"Mode: {GAME_MODES[mode]['name']}\n"
            f"Topic: {topic}\n"
            f"Winner: {winner_name} ({winner_score} points)\n\n"
            f"Five politically-illiterate bots debate the issues of the day "
            f"while Big Tony Mozarella referees. Real politics. "
            f"Fully unhinged opinions. Refereed by a mozzarella ball in a Bunnings garden chair.\n\n"
            f"#CrayonDiet #AIDebate #PoliticalComedy"
        )

    # YouTube upload
    video_id = _youtube_upload(video_path, thumb_path if thumb_ok else "",
                                titles, description, episode_num, topic, mode,
                                publish_at=scheduled_time)

    # Counter
    if video_id:
        EPISODE_COUNTER_FILE.write_text(str(episode_num))
        print(f"  [OK] Episode #{episode_num:03d} counter saved")
        if video_id != "SCHEDULED":
            _cd_srt_upload(video_id, all_tts_files, tts_text_map,
                           episode_num)

    # Summary
    print(f"\n  {'='*50}")
    print(f"  EPISODE #{episode_num:03d} COMPLETE (RESUMED)")
    print(f"  {'='*50}")
    print(f"  Segments: {len(all_tts_files)}")
    if video_id and video_id != "SCHEDULED":
        print(f"  YouTube:  https://youtu.be/{video_id}")
    elif video_id == "SCHEDULED":
        print(f"  YouTube:  QUEUED - schedule server will upload & publish at {scheduled_time}")
    print(f"  Titles:")
    for t in titles:
        print(f"    - {t}")

    # Delete resume state
    try:
        if RESUME_FILE.exists():
            print(f"  [STATE] Resume state retained: {RESUME_FILE}")
            print(f"  [STATE] Resume state retained: {RESUME_FILE}")
    except:
        pass

    # Cleanup TTS temp files
    if all_tts_files:
        for f in all_tts_files:
            try: os.unlink(f)
            except: pass


def _get_existing_scheduled_full_videos() -> list[str]:
    """Query YouTube + local schedule server for existing full-length video publish times.
    Returns sorted ISO datetime strings of existing scheduled or recent full-length videos."""
    scheduled_times = []

    # 1. Check local schedule server's pending jobs
    try:
        r = requests.get(f"{SCHEDULE_SERVER_URL}/status", timeout=5)
        if r.status_code == 200:
            data = r.json()
            for job in data.get("pending", []):
                pub = job.get("publish_at")
                if pub:
                    scheduled_times.append(pub)
    except:
        pass

    # 2. Query YouTube for recent uploads with publishAt
    creds = _get_youtube_creds()
    if creds:
        try:
            r = requests.get(
                "https://www.googleapis.com/youtube/v3/channels?part=contentDetails&mine=true",
                headers={"Authorization": f"Bearer {creds.token}"}, timeout=10
            )
            if r.status_code == 200:
                items = r.json().get("items", [])
                if items:
                    uploads_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
                    r = requests.get(
                        f"https://www.googleapis.com/youtube/v3/playlistItems?part=snippet&maxResults=50&playlistId={uploads_id}",
                        headers={"Authorization": f"Bearer {creds.token}"}, timeout=10
                    )
                    if r.status_code == 200:
                        video_ids = [item["snippet"]["resourceId"]["videoId"] for item in r.json().get("items", [])]
                        for i in range(0, len(video_ids), 50):
                            batch = video_ids[i:i+50]
                            r = requests.get(
                                f"https://www.googleapis.com/youtube/v3/videos?part=status,snippet&id={','.join(batch)}",
                                headers={"Authorization": f"Bearer {creds.token}"}, timeout=10
                            )
                            if r.status_code == 200:
                                for v in r.json().get("items", []):
                                    pub = v["status"].get("publishAt", v["snippet"].get("publishedAt"))
                                    if pub:
                                        title = v["snippet"].get("title", "")
                                        # Exclude shorts (identified by #shorts tag or '- Short' suffix)
                                        if "#shorts" not in title.lower() and "- Short" not in title:
                                            scheduled_times.append(pub)
        except:
            pass

    # Parse, sort, deduplicate
    parsed = []
    for t in scheduled_times:
        try:
            dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
            parsed.append(dt)
        except:
            pass
    parsed = sorted(set(parsed))
    return [dt.isoformat() for dt in parsed]


def _compute_bulk_schedule_times(count: int, existing: Optional[list[str]] = None) -> list[str]:
    """Compute N schedule times spaced 1 day apart, starting after latest existing schedule."""
    TZ = ZoneInfo("Australia/Melbourne") if _HAS_TZ else None

    # Find latest existing scheduled time
    now_utc = datetime.now(timezone.utc)
    latest_pub = now_utc

    if existing:
        for t in existing:
            try:
                dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
                if dt > latest_pub:
                    latest_pub = dt
            except:
                pass

    # Determine start time
    if latest_pub <= now_utc:
        # Nothing scheduled or all in the past - start from tomorrow 9am Melbourne
        if TZ:
            now_local = datetime.now(TZ)
            tomorrow = now_local + timedelta(days=1)
            start_local = tomorrow.replace(hour=9, minute=0, second=0, microsecond=0)
            start_utc = start_local.astimezone(timezone.utc)
        else:
            tomorrow = now_utc + timedelta(days=1)
            start_utc = tomorrow.replace(hour=22, minute=0, second=0, microsecond=0)
    else:
        # Latest schedule is in the future - start 1 day after, aligned to 9am Melbourne
        start_utc = latest_pub + timedelta(days=1)
        if TZ:
            start_local = start_utc.astimezone(TZ)
            start_local = start_local.replace(hour=9, minute=0, second=0, microsecond=0)
            if start_local < start_utc.astimezone(TZ):
                start_local += timedelta(days=1)
            start_utc = start_local.astimezone(timezone.utc)

    times = []
    current = start_utc
    for _ in range(count):
        times.append(current.strftime("%Y-%m-%dT%H:%M:%SZ"))
        current += timedelta(days=1)

    return times


def _acquire_single_instance_lock() -> bool:
    """Prevent two pipeline runs from colliding on the same batch_temp dirs.

    Two concurrent instances sharing an episode's batch dir caused the
    'batch_temp vanished mid-render' crash: whichever finished first rmtree'd
    the dir under the other. Returns False if another live instance holds the lock.
    """
    lock_path = PROJECT_DIR / ".pipeline.lock"
    try:
        if lock_path.exists():
            pid_txt = lock_path.read_text().strip()
            if pid_txt.isdigit() and int(pid_txt) != os.getpid():
                # Is that PID still alive?
                chk = subprocess.run(
                    ["tasklist", "/FI", f"PID eq {pid_txt}", "/NH"],
                    capture_output=True, text=True, timeout=15
                )
                if pid_txt in chk.stdout:
                    print(f"  [LOCK] Another Crayon Diet instance is running (PID {pid_txt}).")
                    print(f"         Close it first, or delete {lock_path.name} to force.")
                    return False
            # Stale lock (dead PID) - reclaim it
            lock_path.unlink(missing_ok=True)
        lock_path.write_text(str(os.getpid()))
        return True
    except Exception:
        # Fail-open: never block the show over a lock error
        return True


def main():
    print_banner()
    if os.environ.get("WEB_RUN") == "1":
        mode=os.environ.get("WEB_MODE","debate"); topic=os.environ.get("WEB_TOPIC","") or os.environ.get("WEB_SOURCE_VALUE","") or ""
        ep=int(os.environ.get("WEB_EPISODE","1") or 1); rounds=int(os.environ.get("WEB_ROUNDS","1") or 1)
        upload=os.environ.get("WEB_UPLOAD","0") == "1"; shorts=os.environ.get("WEB_RENDER_SHORTS","0") == "1"
        short_count=int(os.environ.get("WEB_SHORT_COUNT","3") or 3)
        if os.environ.get("SKIP_RESUME_MENU") == "1":
            if os.environ.get("WEB_RESUME") == "1":
                resume_state = _load_resume_state(RESUME_FILE)
                if resume_state:
                    print("[RESUME] Webapp resume: continuing saved Crayon Diet episode", flush=True)
                    asyncio.run(_resume_episode(resume_state))
                    return
            asyncio.run(run_game(mode,topic,ep,article_url=os.environ.get("WEB_SOURCE_URL",""),auto_upload=upload,custom_rounds=rounds,short_count=short_count,render_shorts=shorts))
            return


    # -- Single-instance guard (concurrent runs collide on batch_temp) --
    if not _acquire_single_instance_lock():
        input("  Press any key to exit.")
        return

    # -- Pre-flight checks --
    _validate_environment()

    # Ask which port Stable Audio 3 is running on BEFORE anything else
    # (SA3's Pinokio launcher opens on a different port each run).
    try:
        _mb = os.environ.get("MUSIC_BACKEND", "pixabay").strip().lower()
        if _mb == "sa3" or (_mb in ("pixabay", "auto") and not _pixabay_ok()):
            import sa3_music
            sa3_music.resolve_sa3_port(project="Crayon Diet")
    except Exception as e:
        print(f"  [SA3] port check skipped ({e}) - will fall back if music is needed")

    # -- Check for resume state --
    resume_state = _load_resume_state(RESUME_FILE)
    if resume_state:
        ep = resume_state.get("episode_num", 0)
        stage = resume_state.get("stage", "tts")
        topic = resume_state.get("topic", "?")
        print(f"\n  [RESUME] Found incomplete Episode #{ep:03d} (stage={stage})")
        print(f"  [RESUME] Topic: {topic[:60]}")
        r = input(f"  Resume this episode? (Y/n): ").strip().lower()
        if r in ("", "y", "yes"):
            asyncio.run(_resume_episode(resume_state))
            print(f"\n  Episode complete! Press any key to exit.")
            input()
            return
        else:
            try:
                print(f"  [STATE] Resume state retained: {RESUME_FILE}")
                print(f"  [RESUME] State deleted, starting fresh")
            except:
                pass

    # -- Bulk count --
    count_input = input(f"\nHow many full-length videos to generate? (enter for 1): ").strip()
    try:
        bulk_count = int(count_input) if count_input else 1
    except ValueError:
        bulk_count = 1

    if bulk_count > 1:
        _run_bulk_mode(bulk_count)
        return

    # -- Single episode flow --
    # Shorts? (upfront)
    print(f"\nRender shorts?")
    print(f"  [Y] Yes - render shorts (default)")
    print(f"  [N] No - full video only")
    sh = input(f"> ").strip().lower()
    render_shorts = sh not in ("n", "no")
    short_count = 10
    if render_shorts:
        sc = input(f"\nHow many shorts? (enter for {short_count}): ").strip()
        try:
            short_count = max(1, int(sc)) if sc else short_count
        except ValueError:
            short_count = 10
    print(f"  Shorts: {'ON (' + str(short_count) + ' max)' if render_shorts else 'OFF'}")

    # Episode number
    if EPISODE_COUNTER_FILE.exists():
        next_ep = int(EPISODE_COUNTER_FILE.read_text().strip()) + 1
    else:
        next_ep = 1

    ep_input = input(f"\nEpisode number (enter for auto: {next_ep}): ").strip()
    if ep_input:
        episode_num = int(ep_input)
    else:
        episode_num = next_ep
    print(f"  Episode #{episode_num:03d}")

    # Topic source
    print(f"\nTopic source:")
    print(f"  [1] RSS Feed (auto-pick from AI/Politics)")
    print(f"  [2] Manual topic or URL")
    src = input(f"\n> ").strip()

    topic = ""
    article_url = ""

    if src == "1" or src.lower() == "rss":
        max_attempts = 10
        attempt = 0
        article_found = False
        while attempt < max_attempts:
            attempt += 1
            url, title = _pick_article_from_feeds()
            if not url:
                continue
            article_url = url
            topic = title
            # PARSE BEFORE PRESENTING (Joe 2026-08-14): auto-skip links that
            # don't resolve, only offer the user working stories.
            paras = fetch_article_paragraphs(url)
            if not paras:
                print(f"  [AUTO-SKIP] article did not resolve (blocked/no content): {url[:70]}")
                continue
            print(f"\n  Selected article: {title}")
            print(f"  URL: {url}")
            print(f"  [resolved: {len(paras)} paragraphs]")
            confirm = input(f"\n  Use this topic? (Y/n): ").strip().lower()
            if confirm in ("", "y", "yes"):
                article_found = True
                print(f"  Using: {title}")
                break
            else:
                print(f"  Skipping, finding another...")
        if not article_found:
            print("  [FAIL] Could not find acceptable RSS article, falling back to manual")
            src = "2"

    if src != "1" and src.lower() != "rss":
        print(f"\nTopic (paste a news article URL, or type a topic):")
        topic = input("> ").strip()
        if topic.startswith("http"):
            article_url = topic
        if not topic:
            topic = random.choice([
                "The economy or whatever",
                "Why pineapple doesn't belong on pizza (Big Tony's gonna love this one)",
                "Whether aliens would be into crypto",
                "If ducks are secretly running the government"
            ])
            print(f"  Using random topic: {topic}")

    # Game mode
    print(f"\nWhich game?")
    for key, gm in GAME_MODES.items():
        print(f"  [{key}] {gm['name']} - {gm['desc']}")
    mode = input("\n> ").strip().lower()
    while mode not in GAME_MODES:
        print("Try: debate, podcast, or council")
        mode = input("> ").strip().lower()

    # Custom rounds for manual topics
    custom_rounds = None
    if not article_url and not (src == "1" or src.lower() == "rss"):
        rnd = input(f"\nHow many rounds? (enter for auto ~12): ").strip()
        if rnd:
            try:
                custom_rounds = max(1, int(rnd))
                print(f"  Using {custom_rounds} rounds")
            except ValueError:
                print(f"  Using auto rounds")

    # Upload to YouTube?
    print(f"\nUpload video to YouTube?")
    print(f"  [Y] Yes - upload (default)")
    print(f"  [N] No - skip upload, keep local files only")
    up = input(f"> ").strip().lower()
    auto_upload = up not in ("n", "no")

    # Scheduling (single episode - ask publish vs schedule)
    TZ = ZoneInfo("Australia/Melbourne") if _HAS_TZ else None
    if auto_upload:
        print(f"\nSchedule upload?")
        print(f"  [N] No - publish immediately")
        print(f"  [Y] Yes - choose date/time")
        sched = input(f"> ").strip().lower()
    else:
        sched = "n"
    scheduled_time = None
    if sched in ("y", "yes"):
        dt_str = input(f"Schedule date/time (Melbourne time, e.g. 2026-08-05 09:00 or enter for tomorrow 9am): ").strip()
        if dt_str:
            try:
                naive = datetime.strptime(dt_str, "%Y-%m-%d %H:%M")
                if TZ:
                    local = naive.replace(tzinfo=TZ)
                    utc = local.astimezone(timezone.utc)
                    scheduled_time = utc.strftime("%Y-%m-%dT%H:%M:%SZ")
                    print(f"  Melbourne {naive.strftime('%H:%M')} -> UTC {utc.strftime('%H:%M')}")
                else:
                    scheduled_time = naive.strftime("%Y-%m-%dT%H:%M:%SZ")
                    print(f"  [WARN] No timezone data - assuming UTC")
            except ValueError:
                print(f"  [WARN] Could not parse '{dt_str}', publishing immediately")
        else:
            now_local = datetime.now(TZ) if TZ else datetime.now()
            tomorrow = now_local + timedelta(days=1)
            tomorrow_9am = tomorrow.replace(hour=9, minute=0, second=0, microsecond=0)
            if TZ:
                utc = tomorrow_9am.astimezone(timezone.utc)
                scheduled_time = utc.strftime("%Y-%m-%dT%H:%M:%SZ")
                print(f"  Scheduling for tomorrow {tomorrow_9am.strftime('%Y-%m-%d %H:%M')} Melbourne time")
            else:
                scheduled_time = tomorrow_9am.strftime("%Y-%m-%dT%H:%M:%SZ")
        if scheduled_time:
            print(f"  [SCHED] Video will publish at {scheduled_time}")

    while True:
        try:
            asyncio.run(run_game(mode, topic, episode_num, article_url=article_url, scheduled_time=scheduled_time, auto_upload=auto_upload, custom_rounds=custom_rounds, short_count=short_count, render_shorts=render_shorts))
            break
        except ArticleFetchError:
            print(f"\n  Restarting from topic selection...\n")
            src = input(f"\nTopic source?\n  [1] RSS Feed\n  [2] Manual topic or URL\n\n> ").strip()
            if src == "1" or src.lower() == "rss":
                url, topic = _pick_article_from_feeds()
                article_url = url
                if not url:
                    print("  [FAIL] No article found, try manual")
                    topic = input("Topic: ").strip()
                    article_url = topic if topic.startswith("http") else ""
            else:
                topic = input("Topic: ").strip()
                article_url = topic if topic.startswith("http") else ""
            mode = input(f"Mode {list(GAME_MODES.keys())}: ").strip().lower()
            while mode not in GAME_MODES:
                mode = input(f"Try {list(GAME_MODES.keys())}: ").strip().lower()


def _run_bulk_mode(count: int):
    """Generate N full-length videos with topic/mode selection per episode and auto-scheduling."""
    print(f"\n  [BULK] Generating {count} episodes (will be auto-scheduled 1 day apart)\n")

    # Global settings for bulk mode
    print(f"  Render shorts per episode?")
    print(f"    [Y] Yes (default)")
    print(f"    [N] No - full videos only")
    sh = input(f"  > ").strip().lower()
    render_shorts = sh not in ("n", "no")
    short_count = 10
    if render_shorts:
        sc = input(f"  How many shorts per episode? (enter for {short_count}): ").strip()
        try:
            short_count = max(1, int(sc)) if sc else short_count
        except ValueError:
            short_count = 10
    print(f"  Shorts: {'ON (' + str(short_count) + ' max)' if render_shorts else 'OFF'}")

    # Check existing YouTube schedule for full-length videos
    print(f"  [SCHED] Checking existing YouTube schedule...")
    existing = _get_existing_scheduled_full_videos()
    if existing:
        print(f"  [SCHED] Found {len(existing)} existing scheduled/published full-length videos")
        latest = existing[-1][:19].replace("T", " ")
        print(f"  [SCHED] Latest: {latest} UTC")
    else:
        print(f"  [SCHED] No existing schedule found, starting fresh")

    schedule_times = _compute_bulk_schedule_times(count, existing)
    print(f"\n  [SCHED] Auto-computed schedule (1 day apart, Melbourne 9am):")
    for i, t in enumerate(schedule_times):
        print(f"    [{i+1}] {t[:19].replace('T', ' ')} UTC")

    print(f"\n  {'='*60}")
    print(f"  COLLECT EPISODE DETAILS")
    print(f"  {'='*60}")

    episodes = []

    for i in range(count):
        print(f"\n  --- Episode {i+1}/{count} ---")

        # Episode number
        if EPISODE_COUNTER_FILE.exists():
            next_ep = int(EPISODE_COUNTER_FILE.read_text().strip()) + 1
        else:
            next_ep = 1
        ep_input = input(f"  Episode number (enter for auto: {next_ep}): ").strip()
        episode_num = int(ep_input) if ep_input else next_ep
        print(f"  Episode #{episode_num:03d}")

        # Topic source
        print(f"  Topic source:")
        print(f"    [1] RSS Feed (auto-pick from AI/Politics)")
        print(f"    [2] Manual topic or URL")
        src = input(f"  > ").strip()

        topic = ""
        article_url = ""

        if src == "1" or src.lower() == "rss":
            max_attempts = 10
            attempt = 0
            article_found = False
            while attempt < max_attempts:
                attempt += 1
                url, title = _pick_article_from_feeds()
                if not url:
                    continue
                article_url = url
                topic = title
                # PARSE BEFORE PRESENTING (Joe 2026-08-14): auto-skip links that
                # don't resolve, only offer the user working stories.
                paras = fetch_article_paragraphs(url)
                if not paras:
                    print(f"    [AUTO-SKIP] article did not resolve (blocked/no content): {url[:70]}")
                    continue
                print(f"    Selected article: {title}")
                print(f"    URL: {url}")
                print(f"    [resolved: {len(paras)} paragraphs]")
                confirm = input(f"    Use this topic? (Y/n): ").strip().lower()
                if confirm in ("", "y", "yes"):
                    article_found = True
                    print(f"    Using: {title}")
                    break
                else:
                    print(f"    Skipping, finding another...")
            if not article_found:
                print(f"    [FAIL] No acceptable RSS article, falling back to manual")
                src = "2"

        if src != "1" and src.lower() != "rss":
            print(f"  Topic (paste a news article URL, or type a topic):")
            topic = input("  > ").strip()
            if topic.startswith("http"):
                article_url = topic
            if not topic:
                topic = random.choice([
                    "The economy or whatever",
                    "Why pineapple doesn't belong on pizza (Big Tony's gonna love this one)",
                    "Whether aliens would be into crypto",
                    "If ducks are secretly running the government"
                ])
                print(f"    Using random topic: {topic}")

        # Game mode
        print(f"  Which game?")
        for key, gm in GAME_MODES.items():
            print(f"    [{key}] {gm['name']} - {gm['desc']}")
        mode = input("  > ").strip().lower()
        while mode not in GAME_MODES:
            print(f"    Try: debate, podcast, or council")
            mode = input("  > ").strip().lower()

        # Custom rounds for manual topics
        ep_rounds = None
        if not article_url and not (src == "1" or src.lower() == "rss"):
            rnd = input(f"  How many rounds? (enter for auto ~12): ").strip()
            if rnd:
                try:
                    ep_rounds = max(1, int(rnd))
                    print(f"    Using {ep_rounds} rounds")
                except ValueError:
                    print(f"    Using auto rounds")

        # Upload to YouTube?
        up = input(f"  Upload to YouTube? (Y/n): ").strip().lower()
        ep_upload = up not in ("n", "no")
        if not ep_upload:
            print(f"    [OK] Will generate locally only, no YouTube upload")

        episodes.append((episode_num, topic, article_url, mode, ep_upload, ep_rounds))

    # Execute each episode with its auto-scheduled time
    print(f"\n  {'='*60}")
    print(f"  BEGINNING BULK GENERATION - {count} EPISODES")
    print(f"  {'='*60}")

    for i, (ep_num, topic, article_url, mode, ep_upload, ep_rounds) in enumerate(episodes):
        sched = schedule_times[i] if i < len(schedule_times) else None
        print(f"\n  {'='*60}")
        print(f"  EPISODE #{ep_num:03d} ({i+1}/{count})")
        print(f"  Topic: {topic[:70]}")
        print(f"  Mode: {mode}")
        if sched:
            print(f"  Schedule: {sched[:19].replace('T', ' ')} UTC")
        else:
            print(f"  Publish: immediately")
        print(f"  {'='*60}")

        try:
            asyncio.run(run_game(mode, topic, ep_num, article_url=article_url, scheduled_time=sched, auto_upload=ep_upload, custom_rounds=ep_rounds, short_count=short_count, render_shorts=render_shorts))
        except ArticleFetchError:
            print(f"\n  [FAIL] Article fetch failed for episode #{ep_num:03d}, skipping")
            continue
        except Exception as e:
            print(f"\n  [FAIL] Episode #{ep_num:03d} failed: {e}")
            continue

    upload_count = sum(1 for *_, up, _ in episodes if up)
    skip_count = count - upload_count
    print(f"\n  {'='*60}")
    print(f"  BULK GENERATION COMPLETE")
    print(f"  {count} episode(s) generated")
    if upload_count:
        print(f"  {upload_count} uploaded to YouTube")
    if skip_count:
        print(f"  {skip_count} kept local only (no upload)")
    print(f"  {'='*60}")


if __name__ == "__main__":
    main()

"""
╔══════════════════════════════════════════════════════════════════╗
║  APEX EMAIL HARVESTER  —  US Personal Email Edition             ║
║                                                                  ║
║  Sources (all public, no login needed):                         ║
║   • Reddit — posts, comments, user profiles                     ║
║   • Craigslist — all categories, all US cities                  ║
║   • Blogger / WordPress public blogs — comment sections         ║
║   • Meetup public event pages                                   ║
║   • Eventbrite public listings                                  ║
║   • GitHub profiles and READMEs                                 ║
║   • Public Google Groups / Usenet archives                      ║
║   • Forum scraper (phpBB, vBulletin, Discourse)                 ║
║   • Google/Bing/DDG search — targeted personal email dorks      ║
║   • OCR on images                                               ║
║   • Wayback Machine archive mining                              ║
║                                                                  ║
║  Stealth: Playwright + 10 anti-detection patches                ║
║  Dedup: zero repeat emails or domains across all searches       ║
╚══════════════════════════════════════════════════════════════════╝
"""

import os, re, io, asyncio, random, logging, time, base64
from urllib.parse import urlparse, urlencode, urljoin, quote_plus
from collections import defaultdict

import httpx
from playwright.async_api import async_playwright, Browser, BrowserContext, Page
from bs4 import BeautifulSoup
from PIL import Image
import pytesseract

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters,
)
from telegram.constants import ParseMode
from apscheduler.schedulers.asyncio import AsyncIOScheduler

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
log = logging.getLogger("ApexBot")

# ── Config ────────────────────────────────────────────────────────────────────
TOKEN        = os.environ["BOT_TOKEN"]
WEBHOOK_HOST = os.environ["WEBHOOK_HOST"]
WEBHOOK_PATH = f"/webhook/{TOKEN}"
WEBHOOK_URL  = f"{WEBHOOK_HOST}{WEBHOOK_PATH}"
PORT         = int(os.environ.get("PORT", 8080))

# ── US Craigslist cities (covers every major US market) ───────────────────────
CRAIGSLIST_CITIES = [
    "newyork","losangeles","chicago","houston","phoenix","philadelphia",
    "sanantonio","sandiego","dallas","austin","sfbay","seattle","denver",
    "boston","atlanta","miami","minneapolis","portland","detroit","nashville",
    "baltimore","charlotte","raleigh","saltlake","sacramento","lasvegas",
    "pittsburgh","cleveland","columbus","indianapolis","memphis","louisville",
    "richmond","neworleans","hartford","buffalo","rochester","albany",
    "jacksonville","orlando","tampa","fortlauderdale","tulsa","okc",
    "albuquerque","tucson","fresno","longisland","newjersey","connecticut",
]

# ── Personal email domains to prioritize ─────────────────────────────────────
PERSONAL_DOMAINS = {
    "gmail.com","yahoo.com","hotmail.com","outlook.com","icloud.com",
    "aol.com","protonmail.com","live.com","msn.com","me.com",
    "comcast.net","verizon.net","att.net","cox.net","charter.net",
    "sbcglobal.net","bellsouth.net","earthlink.net","mail.com",
    "zoho.com","ymail.com","rocketmail.com","inbox.com","gmx.com",
}

# ── Stealth browser profiles ──────────────────────────────────────────────────
US_PROFILES = [
    {
        "label": "Chrome/Windows NYC",
        "locale": "en-US", "timezone": "America/New_York",
        "viewport": {"width": 1920, "height": 1080},
        "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "platform": "Win32", "accept_language": "en-US,en;q=0.9",
    },
    {
        "label": "Chrome/Mac LA",
        "locale": "en-US", "timezone": "America/Los_Angeles",
        "viewport": {"width": 1440, "height": 900},
        "user_agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "platform": "MacIntel", "accept_language": "en-US,en;q=0.9",
    },
    {
        "label": "Firefox/Windows Chicago",
        "locale": "en-US", "timezone": "America/Chicago",
        "viewport": {"width": 1680, "height": 1050},
        "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0",
        "platform": "Win32", "accept_language": "en-US,en;q=0.9",
    },
    {
        "label": "Safari/Mac Houston",
        "locale": "en-US", "timezone": "America/Chicago",
        "viewport": {"width": 1512, "height": 982},
        "user_agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
        "platform": "MacIntel", "accept_language": "en-US,en;q=0.9",
    },
    {
        "label": "Chrome/Android Dallas",
        "locale": "en-US", "timezone": "America/Chicago",
        "viewport": {"width": 412, "height": 915},
        "user_agent": "Mozilla/5.0 (Linux; Android 14; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
        "platform": "Linux armv8l", "accept_language": "en-US,en;q=0.9",
    },
]

# ── Stealth JS patches ────────────────────────────────────────────────────────
STEALTH_JS = """
Object.defineProperty(navigator,'webdriver',{get:()=>undefined});
Object.defineProperty(navigator,'plugins',{get:()=>{
  const a=[
    {name:'Chrome PDF Plugin',filename:'internal-pdf-viewer',description:''},
    {name:'Chrome PDF Viewer',filename:'mhjfbmdgcfjbbpaeojofohoefgiehjai',description:''},
    {name:'Native Client',filename:'internal-nacl-plugin',description:''},
  ];
  a.__proto__=PluginArray.prototype;return a;
}});
Object.defineProperty(navigator,'languages',{get:()=>['en-US','en']});
const _pq=navigator.permissions.query.bind(navigator.permissions);
navigator.permissions.query=p=>p.name==='notifications'
  ?Promise.resolve({state:Notification.permission}):_pq(p);
window.chrome={runtime:{},loadTimes:()=>{},csi:()=>{},app:{}};
const _tdurl=HTMLCanvasElement.prototype.toDataURL;
HTMLCanvasElement.prototype.toDataURL=function(t){
  const c=this.getContext('2d');
  if(c){const d=c.getImageData(0,0,this.width,this.height);
    for(let i=0;i<d.data.length;i+=400)d.data[i]^=Math.floor(Math.random()*2);
    c.putImageData(d,0,0);}
  return _tdurl.apply(this,arguments);};
const _gp=WebGLRenderingContext.prototype.getParameter;
WebGLRenderingContext.prototype.getParameter=function(p){
  if(p===37445)return 'Google Inc. (Intel)';
  if(p===37446)return 'ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0)';
  return _gp.call(this,p);};
['cdc_adoQpoasnfa76pfcZLmcfl_Array',
 'cdc_adoQpoasnfa76pfcZLmcfl_Promise',
 'cdc_adoQpoasnfa76pfcZLmcfl_Symbol'].forEach(k=>delete window[k]);
"""

# ── Email extraction ───────────────────────────────────────────────────────────
PATTERNS = [
    (r'[\w.+\-]{1,64}\s*\[at\]\s*[\w.\-]+\s*\[dot\]\s*\w+', True),
    (r'[\w.+\-]{1,64}\s*\(at\)\s*[\w.\-]+\s*\(dot\)\s*\w+', True),
    (r'[\w.+\-]{1,64}\s+at\s+[\w.\-]+\s+dot\s+\w+',         True),
    (r'[\w.+\-]{1,64}\{at\}[\w.\-]+\.\w+',                   True),
    (r'[\w.+\-]{1,64}<at>[\w.\-]+\.\w+',                     True),
    (r'[\w.+\-]{1,64}\s+AT\s+[\w.\-]+\s+DOT\s+\w+',         True),
    (r'[\w.+\-]{1,64}\(@\)[\w.\-]+\.\w+',                    True),
    (r'[\w.+\-]{1,64}＠[\w.\-]+\.\w+',                       True),
    (r'[\w.+\-]{1,64}\s*-at-\s*[\w.\-]+\.\w+',              True),
    (r'[\w.+\-]{1,64}\[at\][\w.\-]+\[dot\]\w+',              True),
    (r'mailto:[\w.+\-]{1,64}@[\w.\-]+\.\w+',                 False),
    (r'[\w.+\-]{1,64}@[\w.\-]+\.\w+',                        False),
]
BAD_TLDS    = {'png','jpg','jpeg','gif','svg','ico','css','js','woff',
               'woff2','ttf','mp4','mp3','zip','json','xml','webp'}
BAD_EMAILS  = ('example','placeholder','youremail','test@','noreply',
               'no-reply','donotreply','sentry','yourname','user@',
               'email@','name@','domain.com','company.com')

def _decode(raw: str) -> str:
    s = re.sub(r'\s*[\[\({<]at[\]\)}>]\s*','@',raw,flags=re.I)
    s = re.sub(r'\s+-at-\s+','@',s,flags=re.I)
    s = re.sub(r'\s+at\s+','@',s,flags=re.I)
    s = re.sub(r'＠','@',s)
    s = re.sub(r'\(@\)','@',s)
    s = re.sub(r'\s*[\[\({<]dot[\]\)}>]\s*','.',s,flags=re.I)
    s = re.sub(r'\s+dot\s+','.',s,flags=re.I)
    s = re.sub(r'\[dot\]','.',s,flags=re.I)
    return s.replace('mailto:','').strip().lower()

def valid(e: str) -> bool:
    e = e.strip().lower()
    if '@' not in e: return False
    loc,_,dom = e.partition('@')
    if not loc or not dom or '.' not in dom: return False
    tld = dom.rsplit('.',1)[-1]
    if tld in BAD_TLDS or len(tld)<2 or len(tld)>12: return False
    if len(e)>254 or len(loc)>64: return False
    if any(b in e for b in BAD_EMAILS): return False
    return True

def extract(text: str, personal_only: bool = False) -> set[str]:
    found = set()
    for pat, obf in PATTERNS:
        for m in re.finditer(pat, text, re.I):
            raw = m.group(0)
            e   = _decode(raw) if obf else raw.lower().strip()
            if valid(e):
                if personal_only:
                    dom = e.split('@',1)[1]
                    if dom in PERSONAL_DOMAINS:
                        found.add(e)
                else:
                    found.add(e)
    return found

def domain(url: str) -> str:
    try: return urlparse(url).netloc.lower().lstrip("www.")
    except: return url

def is_personal(email: str) -> bool:
    return email.split('@',1)[-1] in PERSONAL_DOMAINS

# ── Session ───────────────────────────────────────────────────────────────────
class Session:
    def __init__(self):
        self.seen_domains:    set[str] = set()
        self.seen_emails:     set[str] = set()
        self.awaiting_query:  bool     = False
        self.last_query:      str      = ""
        self.personal_only:   bool     = True   # personal emails by default
        self.use_ocr:         bool     = True
        self.use_wayback:     bool     = True
        self.use_reddit:      bool     = True
        self.use_craigslist:  bool     = True
        self.use_forums:      bool     = True
        self.use_github:      bool     = True
        self.use_events:      bool     = True
        self.use_blogs:       bool     = True
        self.depth:           int      = 2
        self.cl_cities:       int      = 10     # how many CL cities to hit

sessions: dict[int, Session] = defaultdict(Session)

# ── Playwright ────────────────────────────────────────────────────────────────
_pw = None
_br: Browser | None = None

async def browser() -> Browser:
    global _pw, _br
    if _br and _br.is_connected(): return _br
    if _pw is None: _pw = await async_playwright().start()
    _br = await _pw.chromium.launch(headless=True, args=[
        "--no-sandbox","--disable-setuid-sandbox",
        "--disable-blink-features=AutomationControlled",
        "--disable-dev-shm-usage","--disable-gpu",
        "--no-first-run","--no-zygote",
        "--disable-background-networking",
        "--disable-extensions","--mute-audio","--hide-scrollbars",
    ])
    return _br

async def ctx(profile: dict) -> BrowserContext:
    b   = await browser()
    c   = await b.new_context(
        viewport          = profile["viewport"],
        user_agent        = profile["user_agent"],
        locale            = profile["locale"],
        timezone_id       = profile["timezone"],
        permissions       = [],
        java_script_enabled = True,
        ignore_https_errors = True,
        extra_http_headers  = {
            "Accept-Language": profile["accept_language"],
            "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
            "Accept-Encoding": "gzip, deflate, br",
            "DNT": "1",
        },
    )
    await c.add_init_script(STEALTH_JS)
    await c.add_init_script(
        f"Object.defineProperty(navigator,'platform',{{get:()=>'{profile['platform']}'}});"
    )
    return c

BLOCK = ["unusual traffic","captcha","are you a robot","verify you're human",
         "access denied","rate limit","too many requests","403 forbidden"]

async def fetch(url: str, profile: dict) -> tuple[str, bool]:
    c = await ctx(profile)
    p: Page = await c.new_page()
    html, blocked = "", False
    try:
        await asyncio.sleep(random.uniform(0.4, 1.4))
        await p.goto(url, wait_until="domcontentloaded", timeout=28_000)
        await p.evaluate(
            "window.scrollTo({top:document.body.scrollHeight*0.5,behavior:'smooth'})"
        )
        await asyncio.sleep(random.uniform(0.8, 2.0))
        html = await p.content()
        if any(s in html.lower() for s in BLOCK):
            blocked = True
    except Exception as e:
        log.debug("fetch %s: %s", url[:60], e)
    finally:
        await p.close()
        await c.close()
    return html, blocked

# ── OCR ───────────────────────────────────────────────────────────────────────
async def ocr_page(url: str, html: str, profile: dict,
                   personal_only: bool) -> set[str]:
    found = set()
    soup  = BeautifulSoup(html, "lxml")
    imgs  = soup.find_all("img", src=True)
    if not imgs: return found
    parsed = urlparse(url)
    base   = f"{parsed.scheme}://{parsed.netloc}"

    async with httpx.AsyncClient(timeout=10, follow_redirects=True,
            headers={"User-Agent": profile["user_agent"]}) as client:
        for img in imgs[:25]:
            src = img["src"]
            try:
                if src.startswith("data:image"):
                    img_bytes = base64.b64decode(src.split(",",1)[1])
                else:
                    if src.startswith("/"): src = base + src
                    elif not src.startswith("http"): src = urljoin(url, src)
                    r = await client.get(src)
                    if r.status_code != 200: continue
                    img_bytes = r.content
                image = Image.open(io.BytesIO(img_bytes)).convert("RGB")
                w, h  = image.size
                if w < 300:
                    image = image.resize((w*3, h*3), Image.LANCZOS)
                txt    = pytesseract.image_to_string(image)
                found |= extract(txt, personal_only)
            except Exception as e:
                log.debug("OCR img error: %s", e)
    return found

# ── Wayback Machine ───────────────────────────────────────────────────────────
async def wayback(dom: str, profile: dict, personal_only: bool) -> set[str]:
    found = set()
    try:
        cdx = (
            f"http://web.archive.org/cdx/search/cdx"
            f"?url={dom}/*&output=json&fl=timestamp,original"
            f"&limit=8&filter=statuscode:200"
        )
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(cdx)
            if r.status_code != 200: return found
            rows = r.json()
        if len(rows) < 2: return found
        snaps = rows[1:]
        random.shuffle(snaps)
        for snap in snaps[:5]:
            ts, orig = snap[0], snap[1]
            wb_url   = f"http://web.archive.org/web/{ts}/{orig}"
            await asyncio.sleep(random.uniform(1.0, 2.5))
            html, _  = await fetch(wb_url, profile)
            if html:
                found |= extract(
                    BeautifulSoup(html,"lxml").get_text(" "), personal_only
                )
    except Exception as e:
        log.debug("Wayback %s: %s", dom, e)
    return found

# ── Reddit scraper ────────────────────────────────────────────────────────────
async def scrape_reddit(query: str, profile: dict,
                         seen: set, personal_only: bool,
                         progress_cb) -> set[str]:
    """
    Uses Reddit's public JSON API — no login, no API key.
    Searches posts and comments for personal emails.
    """
    found = set()
    # Reddit search endpoint
    urls = [
        f"https://www.reddit.com/search.json?q={quote_plus(query)}+email&limit=25&sort=relevance",
        f"https://www.reddit.com/search.json?q={quote_plus(query)}+gmail&limit=25&sort=new",
        f"https://www.reddit.com/search.json?q={quote_plus(query)}+contact&limit=25",
    ]
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; research-bot/1.0)",
        "Accept": "application/json",
    }
    await progress_cb("🟠 Searching Reddit...")
    async with httpx.AsyncClient(timeout=15, headers=headers,
                                  follow_redirects=True) as client:
        for url in urls:
            try:
                await asyncio.sleep(random.uniform(1.5, 3.0))
                r = await client.get(url)
                if r.status_code != 200: continue
                data = r.json()
                posts = data.get("data", {}).get("children", [])
                for post in posts:
                    pd = post.get("data", {})
                    text = (
                        pd.get("selftext", "") + " " +
                        pd.get("title", "") + " " +
                        pd.get("url", "")
                    )
                    emails = extract(text, personal_only) - seen
                    found |= emails
                    seen  |= emails

                    # Also fetch comment thread for more emails
                    permalink = pd.get("permalink", "")
                    if permalink and emails:
                        comment_url = f"https://www.reddit.com{permalink}.json?limit=50"
                        await asyncio.sleep(random.uniform(1.0, 2.0))
                        rc = await client.get(comment_url)
                        if rc.status_code == 200:
                            cdata = rc.json()
                            ctext = json_to_text(cdata)
                            cemails = extract(ctext, personal_only) - seen
                            found |= cemails
                            seen  |= cemails
            except Exception as e:
                log.debug("Reddit error: %s", e)

    if found:
        await progress_cb(f"🟠 Reddit → +{len(found)} emails")
    return found

def json_to_text(obj, depth=0) -> str:
    """Recursively extract all string values from Reddit JSON."""
    if depth > 8: return ""
    if isinstance(obj, str): return obj + " "
    if isinstance(obj, dict):
        return " ".join(json_to_text(v, depth+1) for v in obj.values())
    if isinstance(obj, list):
        return " ".join(json_to_text(i, depth+1) for i in obj)
    return ""

# ── Craigslist scraper ────────────────────────────────────────────────────────
CL_CATEGORIES = ["zip","sss","bab","cps","mar","sob","lbg","rid","wet"]
# zip=general, sss=sale, bab=baby, cps=computers, mar=marine,
# sob=small biz ads, lbg=legal, rid=rideshare, wet=writing/editing

async def scrape_craigslist(query: str, profile: dict,
                              seen: set, personal_only: bool,
                              num_cities: int, progress_cb) -> set[str]:
    """
    Scrapes Craigslist across multiple US cities.
    CL ads routinely contain personal gmail/yahoo addresses.
    """
    found  = set()
    cities = random.sample(CRAIGSLIST_CITIES, min(num_cities, len(CRAIGSLIST_CITIES)))

    await progress_cb(f"📋 Craigslist: {len(cities)} cities...")

    for city in cities:
        for cat in CL_CATEGORIES[:3]:   # 3 categories per city
            url = (
                f"https://{city}.craigslist.org/search/{cat}"
                f"?query={quote_plus(query)}&sort=rel"
            )
            await asyncio.sleep(random.uniform(1.5, 3.0))
            html, blocked = await fetch(url, profile)
            if blocked or not html: continue

            soup  = BeautifulSoup(html, "lxml")
            links = []
            for a in soup.select("a.cl-app-anchor[href], li.result-row a[href]"):
                href = a.get("href","")
                if href.startswith("http") and "craigslist.org" in href:
                    links.append(href)

            for link in links[:8]:
                if domain(link) in seen: continue
                await asyncio.sleep(random.uniform(1.0, 2.5))
                html2, _ = await fetch(link, profile)
                if html2:
                    text   = BeautifulSoup(html2,"lxml").get_text(" ")
                    emails = extract(text, personal_only) - seen
                    if emails:
                        found |= emails
                        seen  |= emails
                        await progress_cb(
                            f"📋 CL {city} → +{len(emails)} emails"
                        )

    return found

# ── GitHub scraper ────────────────────────────────────────────────────────────
async def scrape_github(query: str, profile: dict,
                         seen: set, personal_only: bool,
                         progress_cb) -> set[str]:
    """
    Searches GitHub public repos and user profiles.
    Developers often have personal emails in READMEs and bios.
    Uses GitHub's public search (no API key needed for basic search).
    """
    found = set()
    urls  = [
        f"https://github.com/search?q={quote_plus(query)}+email&type=users",
        f"https://github.com/search?q={quote_plus(query)}+gmail.com&type=code",
        f"https://github.com/search?q={quote_plus(query)}&type=repositories",
    ]
    await progress_cb("💻 Searching GitHub...")

    for url in urls:
        await asyncio.sleep(random.uniform(2.0, 4.0))
        html, blocked = await fetch(url, profile)
        if blocked or not html: continue

        soup   = BeautifulSoup(html, "lxml")
        text   = soup.get_text(" ")
        emails = extract(text, personal_only) - seen
        found |= emails
        seen  |= emails

        # Follow user profile links
        profile_links = []
        for a in soup.select("a[href*='/']"):
            href = a.get("href","")
            if re.match(r'^/[a-zA-Z0-9\-]+$', href):
                profile_links.append(f"https://github.com{href}")

        for pl in profile_links[:10]:
            if domain(pl) in seen: continue
            await asyncio.sleep(random.uniform(1.0, 2.0))
            html2, _ = await fetch(pl, profile)
            if html2:
                t2 = BeautifulSoup(html2,"lxml").get_text(" ")
                e2 = extract(t2, personal_only) - seen
                if e2:
                    found |= e2
                    seen  |= e2

    if found:
        await progress_cb(f"💻 GitHub → +{len(found)} emails")
    return found

# ── Event pages (Eventbrite + Meetup) ────────────────────────────────────────
async def scrape_events(query: str, profile: dict,
                         seen: set, personal_only: bool,
                         progress_cb) -> set[str]:
    """
    Public event listings on Eventbrite and Meetup often show
    organizer and sometimes attendee contact emails.
    """
    found = set()
    urls  = [
        f"https://www.eventbrite.com/d/united-states/{quote_plus(query)}/",
        f"https://www.eventbrite.com/d/online/{quote_plus(query)}/",
        f"https://www.meetup.com/find/?keywords={quote_plus(query)}&location=us--ny",
        f"https://www.meetup.com/find/?keywords={quote_plus(query)}&location=us--ca",
    ]
    await progress_cb("🎟️ Searching Eventbrite & Meetup...")

    for url in urls:
        await asyncio.sleep(random.uniform(2.0, 4.0))
        html, blocked = await fetch(url, profile)
        if blocked or not html: continue

        soup  = BeautifulSoup(html, "lxml")
        text  = soup.get_text(" ")
        emails = extract(text, personal_only) - seen
        found |= emails
        seen  |= emails

        # Follow event detail links
        event_links = []
        for a in soup.select("a[href*='/e/'], a[href*='/events/']"):
            href = a.get("href","")
            if href.startswith("http"):
                event_links.append(href)
            elif href.startswith("/"):
                base = urlparse(url)
                event_links.append(f"{base.scheme}://{base.netloc}{href}")

        for el in list(dict.fromkeys(event_links))[:10]:
            if domain(el) in seen: continue
            await asyncio.sleep(random.uniform(1.5, 3.0))
            html2, _ = await fetch(el, profile)
            if html2:
                t2 = BeautifulSoup(html2,"lxml").get_text(" ")
                e2 = extract(t2, personal_only) - seen
                if e2:
                    found |= e2
                    seen  |= e2
                    await progress_cb(f"🎟️ Event → +{len(e2)} emails")

    return found

# ── Blog comment scraper ──────────────────────────────────────────────────────
async def scrape_blogs(query: str, profile: dict,
                        seen_domains: set, seen: set,
                        personal_only: bool, progress_cb) -> set[str]:
    """
    Blog comment sections are goldmines for personal emails.
    Commenters on WordPress/Blogger often leave their real email.
    Targets comment feeds which are publicly accessible.
    """
    found = set()
    # Search for blog posts on the topic with comments
    search_queries = [
        f'site:wordpress.com "{query}" email',
        f'site:blogspot.com "{query}" email',
        f'"{query}" "leave a reply" OR "post a comment" email',
        f'"{query}" blog comments gmail OR yahoo',
    ]

    google_headers = {
        "User-Agent": profile["user_agent"],
        "Accept-Language": "en-US,en;q=0.9",
    }
    await progress_cb("📝 Searching blog comments...")

    async with httpx.AsyncClient(timeout=15, headers=google_headers,
                                  follow_redirects=True) as client:
        for q in search_queries[:2]:
            url = f"https://www.google.com/search?q={quote_plus(q)}&num=10&gl=us"
            await asyncio.sleep(random.uniform(3.0, 6.0))
            try:
                r = await client.get(url)
                soup   = BeautifulSoup(r.text, "lxml")
                # Pull result URLs
                for a in soup.select("div.g a[href]"):
                    href = a.get("href","")
                    if href.startswith("http") and "google.com" not in href:
                        dom = domain(href)
                        if dom in seen_domains: continue
                        seen_domains.add(dom)
                        await asyncio.sleep(random.uniform(1.5, 3.0))
                        html2, _ = await fetch(href, profile)
                        if html2:
                            t2 = BeautifulSoup(html2,"lxml").get_text(" ")
                            e2 = extract(t2, personal_only) - seen
                            if e2:
                                found |= e2
                                seen  |= e2
                                await progress_cb(
                                    f"📝 Blog `{dom}` → +{len(e2)} emails"
                                )
            except Exception as e:
                log.debug("Blog search error: %s", e)

    return found

# ── Forum scraper ─────────────────────────────────────────────────────────────
async def scrape_forums(query: str, profile: dict,
                         seen_domains: set, seen: set,
                         personal_only: bool, progress_cb) -> set[str]:
    """
    Scrapes public forums: phpBB, vBulletin, Discourse, XenForo.
    Forum members often share personal emails in posts and signatures.
    """
    found = set()
    forum_dorks = [
        f'"{query}" site:forums.* email gmail',
        f'"{query}" forum "email me" OR "contact me" gmail OR yahoo',
        f'"{query}" phpbb OR vbulletin OR discourse email',
        f'"{query}" "my email" OR "email is" gmail.com',
    ]
    await progress_cb("💬 Searching forums...")

    async with httpx.AsyncClient(timeout=15, follow_redirects=True,
            headers={"User-Agent": profile["user_agent"]}) as client:
        for dork in forum_dorks[:2]:
            url = f"https://www.google.com/search?q={quote_plus(dork)}&num=10&gl=us"
            await asyncio.sleep(random.uniform(4.0, 7.0))
            try:
                r    = await client.get(url)
                soup = BeautifulSoup(r.text,"lxml")
                for a in soup.select("div.g a[href]"):
                    href = a.get("href","")
                    if not href.startswith("http") or "google" in href: continue
                    dom = domain(href)
                    if dom in seen_domains: continue
                    seen_domains.add(dom)
                    await asyncio.sleep(random.uniform(1.5, 3.0))
                    html2, _ = await fetch(href, profile)
                    if html2:
                        t2 = BeautifulSoup(html2,"lxml").get_text(" ")
                        e2 = extract(t2, personal_only) - seen
                        if e2:
                            found |= e2
                            seen  |= e2
                            await progress_cb(
                                f"💬 Forum `{dom}` → +{len(e2)} emails"
                            )
            except Exception as e:
                log.debug("Forum error: %s", e)

    return found

# ── Search engine dorks ───────────────────────────────────────────────────────
def personal_dorks(query: str) -> list[str]:
    """
    Advanced search dorks specifically designed to surface
    personal email addresses — not business contacts.
    """
    return [
        # Direct personal domain searches
        f'"{query}" "@gmail.com"',
        f'"{query}" "@yahoo.com" OR "@hotmail.com" OR "@outlook.com"',
        f'"{query}" "@icloud.com" OR "@aol.com" OR "@protonmail.com"',
        # People sharing their own email
        f'"{query}" "my email" OR "email me at" OR "reach me at" gmail',
        f'"{query}" "contact me" email gmail OR yahoo',
        # Forum/community posts
        f'"{query}" "pm me" OR "DM me" email gmail',
        # Classified ads style
        f'"{query}" "email:" gmail.com OR yahoo.com',
        # PDF documents (membership lists, event rosters)
        f'"{query}" filetype:pdf gmail.com OR yahoo.com',
        # Google groups / mailing lists
        f'site:groups.google.com "{query}" email',
        # Pastebin / text sharing (people post email lists)
        f'site:pastebin.com "{query}" gmail.com',
    ]

ENGINES = ["google", "bing", "duckduckgo"]

def google_url(q, start=0):
    return "https://www.google.com/search?" + urlencode(
        {"q": q, "num": 10, "start": start, "gl": "us", "hl": "en"}
    )

def bing_url(q, start=0):
    return "https://www.bing.com/search?" + urlencode(
        {"q": q, "count": 10, "first": start, "cc": "US"}
    )

def ddg_url(q):
    return "https://duckduckgo.com/html/?" + urlencode({"q": q, "kl": "us-en"})

def parse_serp(html: str, engine: str) -> list[str]:
    soup = BeautifulSoup(html,"lxml")
    urls = []
    if engine == "google":
        for a in soup.select("div.g a[href]"):
            h = a.get("href","")
            if h.startswith("http") and "google" not in h: urls.append(h)
    elif engine == "bing":
        for a in soup.select("li.b_algo h2 a[href]"):
            h = a.get("href","")
            if h.startswith("http"): urls.append(h)
    elif engine == "duckduckgo":
        for a in soup.select("a.result__a[href]"):
            h = a.get("href","")
            if h.startswith("http"): urls.append(h)
    seen_u = set()
    return [u for u in urls if not (u in seen_u or seen_u.add(u))]

# ── Backoff ───────────────────────────────────────────────────────────────────
class Backoff:
    def __init__(self):
        self._n: dict[str,int] = defaultdict(int)
    async def hit(self, e: str):
        self._n[e] += 1
        wait = min(30*(2**(self._n[e]-1)), 240)
        log.warning("Engine %s blocked — waiting %ds", e, wait)
        await asyncio.sleep(wait)
    def ok(self, e: str): self._n[e] = 0

bk = Backoff()

CONTACT_KW = ("contact","about","team","staff","reach","people","members")

async def deep_crawl(url: str, profile: dict, depth: int,
                     seen_domains: set, seen: set,
                     personal_only: bool, use_ocr: bool,
                     use_wayback: bool, progress_cb) -> set[str]:
    dom = domain(url)
    if dom in seen_domains: return set()
    seen_domains.add(dom)

    html, blocked = await fetch(url, profile)
    if blocked or not html: return set()

    soup   = BeautifulSoup(html,"lxml")
    text   = soup.get_text(" ")
    found  = extract(text, personal_only) - seen
    seen  |= found

    # OCR
    if use_ocr:
        ocr_e = await ocr_page(url, html, profile, personal_only)
        new   = ocr_e - seen
        found |= new; seen |= new
        if new: await progress_cb(f"🖼️ OCR `{dom}` → +{len(new)}")

    # Wayback
    if use_wayback:
        wb_e = await wayback(dom, profile, personal_only)
        new  = wb_e - seen
        found |= new; seen |= new
        if new: await progress_cb(f"🕰️ Wayback `{dom}` → +{len(new)}")

    if found: await progress_cb(f"✅ `{dom}` → +{len(found)} emails")

    # Sub-pages
    if depth > 1:
        subs = []
        for a in soup.find_all("a", href=True):
            href = a["href"].lower()
            txt  = a.get_text().lower()
            if any(k in href or k in txt for k in CONTACT_KW):
                full = a["href"]
                if full.startswith("/"): 
                    p = urlparse(url)
                    full = f"{p.scheme}://{p.netloc}{full}"
                if full.startswith("http") and domain(full) not in seen_domains:
                    subs.append(full)
        for sub in subs[:4]:
            await asyncio.sleep(random.uniform(1.0, 2.5))
            sub_e = await deep_crawl(
                sub, profile, depth-1, seen_domains, seen,
                personal_only, use_ocr, use_wayback, progress_cb
            )
            found |= sub_e
    return found

# ── Main orchestrator ─────────────────────────────────────────────────────────
async def run_scrape(query: str, uid: int, progress_cb) -> dict:
    sess    = sessions[uid]
    profile = random.choice(US_PROFILES)

    sd  = sess.seen_domains
    se  = sess.seen_emails
    all_found: set[str] = set()

    po = sess.personal_only

    await progress_cb(
        f"🚀 *APEX Harvester starting…*\n\n"
        f"🔎 Query: `{query}`\n"
        f"👤 Personal emails only: {'yes' if po else 'no'}\n"
        f"📡 Profile: {profile['label']}\n\n"
        f"Running all sources simultaneously…"
    )

    # ── 1. Search engine dorks ─────────────────────────────────────────────
    if True:   # always on
        dorks        = personal_dorks(query)
        engine_cycle = iter(ENGINES * 5)
        await progress_cb(f"🔍 *Search engines:* {len(dorks)} targeted dorks")

        for i, dork in enumerate(dorks, 1):
            eng = next(engine_cycle, "bing")
            if eng == "google":   url = google_url(dork)
            elif eng == "bing":   url = bing_url(dork)
            else:                 url = ddg_url(dork)

            await progress_cb(
                f"🔍 [{i}/{len(dorks)}] {eng.title()}\n"
                f"`{dork[:60]}…`"
            )
            html, blocked = await fetch(url, profile)

            if blocked:
                await bk.hit(eng)
                eng   = next(engine_cycle, "bing")
                url   = bing_url(dork)
                html, blocked = await fetch(url, profile)
                if blocked: continue
            else:
                bk.ok(eng)

            # Emails directly in SERP
            serp_e   = extract(BeautifulSoup(html,"lxml").get_text(" "), po) - se
            all_found |= serp_e; se |= serp_e

            # Crawl result pages
            for rurl in parse_serp(html, eng)[:6]:
                if domain(rurl) in sd: continue
                await asyncio.sleep(random.uniform(1.5, 3.5))
                page_e = await deep_crawl(
                    rurl, profile, sess.depth, sd, se,
                    po, sess.use_ocr, sess.use_wayback, progress_cb
                )
                all_found |= page_e

            await progress_cb(
                f"📧 Running total: *{len(all_found)}* emails"
            )
            await asyncio.sleep(random.uniform(4.0, 8.0))

    # ── 2. Reddit ──────────────────────────────────────────────────────────
    if sess.use_reddit:
        r_e = await scrape_reddit(query, profile, se, po, progress_cb)
        all_found |= r_e

    # ── 3. Craigslist ──────────────────────────────────────────────────────
    if sess.use_craigslist:
        cl_e = await scrape_craigslist(
            query, profile, se, po, sess.cl_cities, progress_cb
        )
        all_found |= cl_e

    # ── 4. GitHub ──────────────────────────────────────────────────────────
    if sess.use_github:
        gh_e = await scrape_github(query, profile, se, po, progress_cb)
        all_found |= gh_e

    # ── 5. Events ──────────────────────────────────────────────────────────
    if sess.use_events:
        ev_e = await scrape_events(query, profile, se, po, progress_cb)
        all_found |= ev_e

    # ── 6. Blog comments ───────────────────────────────────────────────────
    if sess.use_blogs:
        bl_e = await scrape_blogs(query, profile, sd, se, po, progress_cb)
        all_found |= bl_e

    # ── 7. Forums ──────────────────────────────────────────────────────────
    if sess.use_forums:
        fo_e = await scrape_forums(query, profile, sd, se, po, progress_cb)
        all_found |= fo_e

    sess.seen_emails  |= all_found
    sess.last_query    = query

    # Separate personal vs business in results
    personal = {e for e in all_found if is_personal(e)}
    business = all_found - personal

    return {
        "emails":   sorted(all_found),
        "personal": sorted(personal),
        "business": sorted(business),
        "count":    len(all_found),
        "profile":  profile["label"],
    }

# ── Telegram handlers ─────────────────────────────────────────────────────────
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    kb = [
        [InlineKeyboardButton("🔍 New Search",    callback_data="new_search")],
        [InlineKeyboardButton("⚙️ Settings",      callback_data="settings"),
         InlineKeyboardButton("🗑️ Clear History", callback_data="clear")],
        [InlineKeyboardButton("📋 Help",          callback_data="help")],
    ]
    await update.message.reply_text(
        "🔱 *APEX Email Harvester*\n"
        "_Beyond elite — built for email marketers_\n\n"
        "📡 *Sources this bot hits:*\n"
        "• 🔍 Google + Bing + DuckDuckGo (10 personal dorks)\n"
        "• 🟠 Reddit posts & comments (JSON API)\n"
        "• 📋 Craigslist (all US cities)\n"
        "• 💻 GitHub profiles & repos\n"
        "• 🎟️ Eventbrite & Meetup events\n"
        "• 📝 WordPress & Blogger comment sections\n"
        "• 💬 phpBB, vBulletin, Discourse forums\n"
        "• 🖼️ OCR on images\n"
        "• 🕰️ Wayback Machine archives\n\n"
        "👤 Defaults to *personal emails only*\n"
        "(gmail, yahoo, hotmail, icloud, etc.)\n\n"
        "Tap *New Search* 👇",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(kb),
    )

async def cmd_search(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if ctx.args:
        sess = sessions[update.effective_user.id]
        await ask_confirm(update.message, " ".join(ctx.args), sess)
    else:
        sessions[update.effective_user.id].awaiting_query = True
        await update.message.reply_text(
            "✏️ What are you looking for?\n\n"
            "Examples:\n"
            "`dog trainers`\n"
            "`fitness coaches USA`\n"
            "`real estate investors`\n"
            "`work from home moms`",
            parse_mode=ParseMode.MARKDOWN,
        )

async def handle_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    sess = sessions[update.effective_user.id]
    if sess.awaiting_query:
        sess.awaiting_query = False
        await ask_confirm(update.message, update.message.text.strip(), sess)

async def ask_confirm(message, query: str, sess: Session):
    sources = []
    if sess.use_reddit:     sources.append("🟠Reddit")
    if sess.use_craigslist: sources.append("📋CL")
    if sess.use_github:     sources.append("💻GitHub")
    if sess.use_events:     sources.append("🎟️Events")
    if sess.use_blogs:      sources.append("📝Blogs")
    if sess.use_forums:     sources.append("💬Forums")
    if sess.use_ocr:        sources.append("🖼️OCR")
    if sess.use_wayback:    sources.append("🕰️Wayback")

    kb = [[
        InlineKeyboardButton("✅ Start Harvesting", callback_data=f"go::{query}"),
        InlineKeyboardButton("❌ Cancel",           callback_data="cancel"),
    ]]
    await message.reply_text(
        f"🔱 *APEX Harvester*\n\n"
        f"🔎 Query: `{query}`\n"
        f"👤 Mode: {'Personal emails only' if sess.personal_only else 'All emails'}\n"
        f"📡 Sources: {' · '.join(sources)}\n"
        f"🏙️ CL cities: {sess.cl_cities}\n\n"
        f"This will take several minutes.\n"
        f"Results sent as file when done.",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(kb),
    )

async def cb_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q    = update.callback_query
    await q.answer()
    data = q.data
    uid  = update.effective_user.id
    sess = sessions[uid]

    if data == "new_search":
        sess.awaiting_query = True
        await q.message.reply_text(
            "✏️ Type your search query:\n"
            "_e.g. `fitness coaches`, `dog lovers`, `real estate`_",
            parse_mode=ParseMode.MARKDOWN,
        )

    elif data.startswith("go::"):
        query = data[4:]
        msg   = await q.message.edit_text(
            f"⏳ *APEX Harvester running…*\n\nQuery: `{query}`\n\nStand by…",
            parse_mode=ParseMode.MARKDOWN,
        )
        last = {"t": ""}

        async def progress(text: str):
            if text != last["t"]:
                last["t"] = text
                try:
                    await msg.edit_text(
                        f"⏳ *Harvesting…*\n\n{text}",
                        parse_mode=ParseMode.MARKDOWN,
                    )
                except Exception: pass

        try:
            result = await run_scrape(query, uid, progress)
            await deliver(q.message, result, query)
        except Exception as e:
            log.exception("Scrape error")
            await msg.edit_text(f"❌ Error: {e}")

    elif data == "settings":
        def tog(val): return "✅" if val else "❌"
        kb = [
            [InlineKeyboardButton(
                f"👤 Personal only: {tog(sess.personal_only)}",
                callback_data="t_personal"
            )],
            [InlineKeyboardButton(f"🟠 Reddit {tog(sess.use_reddit)}",       callback_data="t_reddit"),
             InlineKeyboardButton(f"📋 CL {tog(sess.use_craigslist)}",       callback_data="t_cl")],
            [InlineKeyboardButton(f"💻 GitHub {tog(sess.use_github)}",       callback_data="t_github"),
             InlineKeyboardButton(f"🎟️ Events {tog(sess.use_events)}",       callback_data="t_events")],
            [InlineKeyboardButton(f"📝 Blogs {tog(sess.use_blogs)}",         callback_data="t_blogs"),
             InlineKeyboardButton(f"💬 Forums {tog(sess.use_forums)}",       callback_data="t_forums")],
            [InlineKeyboardButton(f"🖼️ OCR {tog(sess.use_ocr)}",            callback_data="t_ocr"),
             InlineKeyboardButton(f"🕰️ Wayback {tog(sess.use_wayback)}",    callback_data="t_wb")],
            [InlineKeyboardButton("➖ CL Cities", callback_data="cl_dec"),
             InlineKeyboardButton(f"🏙️ {sess.cl_cities}", callback_data="noop"),
             InlineKeyboardButton("➕ CL Cities", callback_data="cl_inc")],
            [InlineKeyboardButton("➖ Depth", callback_data="d_dec"),
             InlineKeyboardButton(f"Depth {sess.depth}", callback_data="noop"),
             InlineKeyboardButton("➕ Depth", callback_data="d_inc")],
            [InlineKeyboardButton("🔙 Back", callback_data="back")],
        ]
        await q.message.edit_text(
            "⚙️ *Settings*\n\n"
            "Toggle sources on/off.\n"
            "*Personal only* = only gmail/yahoo/hotmail etc.\n"
            "*CL Cities* = how many Craigslist cities to scrape.\n"
            "*Depth* = how deep to crawl each page (1-4).",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(kb),
        )

    elif data == "t_personal":
        sess.personal_only = not sess.personal_only
        await cb_handler(update, ctx)
    elif data == "t_reddit":
        sess.use_reddit     = not sess.use_reddit;     await cb_handler(update, ctx)
    elif data == "t_cl":
        sess.use_craigslist = not sess.use_craigslist; await cb_handler(update, ctx)
    elif data == "t_github":
        sess.use_github     = not sess.use_github;     await cb_handler(update, ctx)
    elif data == "t_events":
        sess.use_events     = not sess.use_events;     await cb_handler(update, ctx)
    elif data == "t_blogs":
        sess.use_blogs      = not sess.use_blogs;      await cb_handler(update, ctx)
    elif data == "t_forums":
        sess.use_forums     = not sess.use_forums;     await cb_handler(update, ctx)
    elif data == "t_ocr":
        sess.use_ocr        = not sess.use_ocr;        await cb_handler(update, ctx)
    elif data == "t_wb":
        sess.use_wayback    = not sess.use_wayback;    await cb_handler(update, ctx)
    elif data == "cl_inc":
        sess.cl_cities = min(sess.cl_cities + 5, 50); await cb_handler(update, ctx)
    elif data == "cl_dec":
        sess.cl_cities = max(sess.cl_cities - 5, 5);  await cb_handler(update, ctx)
    elif data == "d_inc":
        sess.depth = min(sess.depth + 1, 4); await cb_handler(update, ctx)
    elif data == "d_dec":
        sess.depth = max(sess.depth - 1, 1); await cb_handler(update, ctx)

    elif data == "clear":
        sess.seen_domains.clear(); sess.seen_emails.clear()
        await q.message.edit_text("🗑️ History cleared. Fresh results next search.")

    elif data == "help":
        await q.message.edit_text(
            "📋 *How to use APEX:*\n\n"
            "1️⃣ `/search dog trainers`\n"
            "2️⃣ Tap *Start Harvesting*\n"
            "3️⃣ Bot hits all 9 sources at once\n"
            "4️⃣ Sends 2 files:\n"
            "   • `personal_emails.txt` — gmail/yahoo etc.\n"
            "   • `all_emails.txt` — everything found\n\n"
            "💡 *Best queries for email marketing:*\n"
            "`fitness enthusiasts`\n"
            "`work from home opportunities`\n"
            "`dog owners USA`\n"
            "`real estate investors`\n"
            "`online business owners`\n\n"
            "⚙️ Turn sources on/off in Settings.\n"
            "*Commands:* /start /search /clear /status",
            parse_mode=ParseMode.MARKDOWN,
        )

    elif data == "back":
        await cmd_start(update, ctx)
    elif data == "cancel":
        await q.message.edit_text("❌ Cancelled.")

async def cmd_clear(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    sess = sessions[update.effective_user.id]
    sess.seen_domains.clear(); sess.seen_emails.clear()
    await update.message.reply_text("🗑️ History cleared.")

async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    sess = sessions[update.effective_user.id]
    await update.message.reply_text(
        f"📊 *APEX Status*\n\n"
        f"👤 Personal only: {'yes' if sess.personal_only else 'no'}\n"
        f"⚙️ Depth: {sess.depth}\n"
        f"🏙️ CL cities: {sess.cl_cities}\n"
        f"🟠 Reddit: {'on' if sess.use_reddit else 'off'}\n"
        f"📋 Craigslist: {'on' if sess.use_craigslist else 'off'}\n"
        f"💻 GitHub: {'on' if sess.use_github else 'off'}\n"
        f"🎟️ Events: {'on' if sess.use_events else 'off'}\n"
        f"📝 Blogs: {'on' if sess.use_blogs else 'off'}\n"
        f"💬 Forums: {'on' if sess.use_forums else 'off'}\n"
        f"🖼️ OCR: {'on' if sess.use_ocr else 'off'}\n"
        f"🕰️ Wayback: {'on' if sess.use_wayback else 'off'}\n\n"
        f"📧 Emails harvested: {len(sess.seen_emails)}\n"
        f"🌐 Domains seen: {len(sess.seen_domains)}\n"
        f"🔎 Last query: `{sess.last_query or 'none'}`",
        parse_mode=ParseMode.MARKDOWN,
    )

# ── Result delivery ───────────────────────────────────────────────────────────
async def deliver(message, result: dict, query: str):
    count    = result["count"]
    personal = result["personal"]
    business = result["business"]
    all_e    = result["emails"]

    if not all_e:
        await message.reply_text(
            "⚠️ *No emails found.*\n\n"
            "Try:\n"
            "• Broader query (`fitness` not `fitness trainers NYC`)\n"
            "• Turn off *Personal only* in Settings\n"
            "• /clear to reset seen domains\n"
            "• Add more CL cities in Settings",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    def make_file(emails: list[str], label: str) -> bytes:
        header = (
            f"APEX Email Harvester\n"
            f"Query:  {query}\n"
            f"Type:   {label}\n"
            f"Count:  {len(emails)}\n"
            f"{'='*50}\n\n"
        )
        return (header + "\n".join(emails)).encode("utf-8")

    # Send personal emails file first (most valuable for email marketing)
    if personal:
        await message.reply_document(
            document=make_file(personal, "Personal emails only"),
            filename=f"personal_{query[:20].replace(' ','_')}.txt",
            caption=(
                f"👤 *Personal emails: {len(personal)}*\n"
                f"_(gmail, yahoo, hotmail, icloud, etc.)_"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )

    # Send all emails file
    if business:
        await message.reply_document(
            document=make_file(all_e, "All emails"),
            filename=f"all_emails_{query[:20].replace(' ','_')}.txt",
            caption=(
                f"📧 *All emails: {count}*\n"
                f"👤 Personal: {len(personal)}\n"
                f"🏢 Business/other: {len(business)}"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )

    # Quick preview
    preview_list = personal[:20] if personal else all_e[:20]
    preview = "\n".join(f"`{e}`" for e in preview_list)
    tail = f"\n_…+{len(all_e)-20} more in files_" if len(all_e) > 20 else ""
    await message.reply_text(
        f"✅ *Harvest complete!*\n\n"
        f"📧 Total: *{count}* emails\n"
        f"👤 Personal: *{len(personal)}*\n\n"
        f"📋 *Preview:*\n{preview}{tail}",
        parse_mode=ParseMode.MARKDOWN,
    )

# ── Keep-alive ────────────────────────────────────────────────────────────────
async def keep_alive():
    try:
        async with httpx.AsyncClient() as c:
            await c.get(f"{WEBHOOK_HOST}/health", timeout=5)
    except Exception:
        pass

# ── Main ──────────────────────────────────────────────────────────────────────
async def main():
    asyncio.create_task(browser())   # pre-warm

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start",  cmd_start))
    app.add_handler(CommandHandler("search", cmd_search))
    app.add_handler(CommandHandler("clear",  cmd_clear))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CallbackQueryHandler(cb_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    await app.bot.set_my_commands([
        BotCommand("start",  "Main menu"),
        BotCommand("search", "Harvest emails"),
        BotCommand("clear",  "Reset history"),
        BotCommand("status", "Current settings"),
    ])

    sched = AsyncIOScheduler()
    sched.add_job(keep_alive, "interval", minutes=14)
    sched.start()

    await app.bot.set_webhook(
        url=WEBHOOK_URL, drop_pending_updates=True,
        allowed_updates=["message","callback_query"],
    )

    from aiohttp import web

    async def tg(request):
        data = await request.json()
        upd  = Update.de_json(data, app.bot)
        await app.process_update(upd)
        return web.Response(text="ok")

    aio = web.Application()
    aio.router.add_post(WEBHOOK_PATH, tg)
    aio.router.add_get("/health", lambda r: web.Response(text="OK"))

    runner = web.AppRunner(aio)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    log.info("APEX running on port %d", PORT)

    await app.initialize()
    await app.start()

    try:
        await asyncio.Event().wait()
    finally:
        await app.stop(); await app.shutdown()
        await runner.cleanup(); sched.shutdown()
        if _br: await _br.close()
        if _pw: await _pw.stop()

if __name__ == "__main__":
    asyncio.run(main())

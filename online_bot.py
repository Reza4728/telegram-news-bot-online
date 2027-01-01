"""Telegram News Bot — ONLINE version (separate from the NAS version).

Runs fully online with no personal server: designed for GitHub Actions
on a 30-minute schedule, using only the Python standard library.

Free-tier design:
- No paid services. Gemini is optional (free tier); without a key the bot
  falls back to a conservative keyword-only mode and publishes nothing
  unless ALLOW_RULE_ONLY=1.
- Secrets come from environment variables (GitHub Secrets in Actions):
  TELEGRAM_BOT_TOKEN, GEMINI_API_KEY. Never commit them.
- Real publishing enabled by Reza on 2027-01-01 (NAS version to be stopped).
  Set FORCE_DRY_RUN=1 to test without sending to Telegram.
  after Reza approves going live, to avoid duplicating the NAS bot.
- State (posted/reviewed/greetings) lives in state.json, committed back
  to the repository by the workflow.
"""
import html
import hashlib
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")
CHANNEL = os.getenv("TELEGRAM_CHANNEL", "@khabaronlineirn")
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
# Publishing enabled by Reza (2027-01-01); workflow DRY_RUN default is ignored.
DRY_RUN = os.getenv("FORCE_DRY_RUN", "0") in ("1", "true", "True")
ALLOW_RULE_ONLY = os.getenv("ALLOW_RULE_ONLY", "0") in ("1", "true", "True")
STATE_FILE = os.getenv("STATE_FILE", "state.json")
MAX_CANDIDATES = 16
MAX_GEMINI_PER_RUN = 2
MAX_PUBLISH_PER_RUN = 4
ARTICLE_MAX_CHARS = 6000

# Direct website checks only (no RSS, per Reza: RSS was tested and is flawed).
SITES = {
    "خبرآنلاین": ("https://www.khabaronline.ir/", r"/news/\d+/"),
    "ایلنا": ("https://www.ilna.ir/", r"/[^/]+/\d+-"),
    "دویچه‌وله فارسی": ("https://www.dw.com/fa-ir/", r"/fa-ir/.+/(?:a|live)-\d+"),
    "رادیو فردا": ("https://www.radiofarda.com/", r"/a/(?:[^/]+/)?\d+\.html"),
    "بی‌بی‌سی فارسی": ("https://www.bbc.com/persian", r"/persian/(?:articles|live)/"),
    "ایران اینترنشنال": ("https://www.iranintl.com/fa", r"iranintl\.com/(?:fa/liveblog/|\d{12})"),
}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("telegram-news-bot-online")
HEADERS = {"User-Agent": "Mozilla/5.0 Chrome/125 Safari/537.36",
           "Accept-Language": "fa,en-US;q=0.8,en;q=0.7"}


def http_get(url, timeout=35, attempts=3):
    last = None
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read(), resp.geturl()
        except (urllib.error.URLError, TimeoutError) as exc:
            last = exc
            if attempt < attempts - 1:
                time.sleep(2 * (attempt + 1))
    raise last


def http_post_json(url, payload, headers=None, timeout=45):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json",
                                          **HEADERS, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_post_form(url, fields, timeout=45):
    data = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def clean(value):
    value = html.unescape(value or "")
    value = re.sub(r"<!\[CDATA\[|\]\]>", "", value)
    value = re.sub(r"<(script|style)\b[^>]*>.*?</\1\s*>", " ", value, flags=re.I | re.S)
    value = re.sub(r"<[^>]*>", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def now_tehran():
    return datetime.now(TEHRAN)


def norm_title(title):
    title = clean(title).lower().replace("ي", "ی").replace("ك", "ک")
    return re.sub(r"[^\wآ-ی]+", "", title)


def title_tokens(title):
    return set(re.findall(r"[\wآ-ی]+", clean(title).lower().replace("ي", "ی").replace("ك", "ک")))


def titles_similar(a, b, threshold=0.75):
    ta, tb = title_tokens(a), title_tokens(b)
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= threshold


def article_key(article):
    return hashlib.sha256(norm_title(article.get("title", "")).encode()).hexdigest()


def parse_site(content, source, base_url, link_pattern):
    """Extract article links/titles directly from a site's homepage HTML."""
    page = content.decode("utf-8", "ignore") if isinstance(content, bytes) else content
    pattern = re.compile(link_pattern)
    result, seen = [], set()
    for href, inner in re.findall(
            r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', page, re.I | re.S):
        link = urllib.parse.urljoin(base_url, html.unescape(href).strip())
        link = link.split("#")[0] if "liveblog" not in link else link
        title = clean(inner)
        if len(title) < 25 or link in seen or not pattern.search(link):
            continue
        seen.add(link)
        result.append({"title": title[:300], "link": link, "description": "",
                       "image": "", "published": "", "source": source})
        if len(result) >= 40:
            break
    return result


def is_recent(article):
    if not article.get("published"):
        return True
    try:
        dt = datetime.fromisoformat(article["published"])
        return now_tehran() - timedelta(hours=36) <= dt <= now_tehran() + timedelta(minutes=10)
    except Exception:
        return True


def fetch_article_content(article):
    try:
        raw, final_url = http_get(article["link"], timeout=25)
        page = raw.decode("utf-8", "ignore")[:1200000]
        for pattern in (
                r'<meta\b[^>]*(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]*content=["\']([^"\']+)',
                r'<meta\b[^>]*content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\'](?:og:image|twitter:image)["\']'):
            m = re.search(pattern, page, re.I)
            if m:
                img = urllib.parse.urljoin(final_url, html.unescape(m.group(1).strip()))
                if img.startswith(("http://", "https://")):
                    article["image"] = img
                break
        m = re.search(r"<(?:article|main)\b[^>]*>(.*?)</(?:article|main)\s*>", page, re.I | re.S)
        content = m.group(1) if m else page
        content = re.sub(r"<(script|style|nav|header|footer|aside|form)\b[^>]*>.*?</\1\s*>",
                         " ", content, flags=re.I | re.S)
        paras = [clean(p) for p in re.findall(r"<p\b[^>]*>(.*?)</p\s*>", content, re.I | re.S)]
        paras = [p for p in paras if len(p) >= 45]
        article["full_text"] = ("\n".join(paras) if paras else clean(content))[:ARTICLE_MAX_CHARS]
    except Exception as exc:
        log.info("متن کامل در دسترس نبود (%s): %s", article.get("source", "?"), str(exc)[:120])
        article["full_text"] = ""
    return article.get("full_text", "")


RELEVANT_KEYWORDS = (
    "ایران", "آمریکا", "اسرائیل", "جنگ", "حمله", "موشک", "پهپاد", "آتش‌بس",
    "مذاکره", "مذاکرات", "تحریم", "هسته‌ای", "غنی‌سازی", "سپاه", "ارتش",
    "ترامپ", "نتانیاهو", "خامنه‌ای", "پزشکیان", "عراقچی", "دیپلماسی",
    "نفت", "اوپک", "خلیج فارس", "تنگه هرمز", "لبنان", "حزب‌الله", "غزه",
    "حماس", "یمن", "حوثی", "سوریه", "عراق", "روسیه", "چین", "اروپا",
    "برجام", "آژانس بین‌المللی انرژی اتمی", "پدافند", "انفجار", "ترور",
)
REJECT_KEYWORDS = (
    "فوتبال", "والیبال", "بسکتبال", "کشتی", "المپیک", "جام جهانی",
    "سینما", "بازیگر", "خواننده", "کنسرت", "سریال", "هواشناسی",
    "قرعه‌کشی", "تبلیغ", "فروش ویژه", "ثبت‌نام",
)


def passes_prefilter(article):
    text = clean(article.get("title", "") + " " + article.get("description", ""))
    if any(w in text for w in REJECT_KEYWORDS) and not any(
            w in text for w in RELEVANT_KEYWORDS):
        return False
    return any(w in text for w in RELEVANT_KEYWORDS)


PROMPT = """تو دبیر خبر فارسی‌زبان، دقیق و بی‌طرف هستی. فقط خبرهای مهم مرتبط با ایران، آمریکا، اسرائیل، جنگ و پیامدهای آن، مذاکرات، آتش‌بس، دیپلماسی، امنیت منطقه، تحریم‌ها، نفت و اقتصاد کلان یا رویدادهای مؤثر بر منطقه را در نظر بگیر. خبر محلی، عمرانی، ورزشی، سرگرمی، تبلیغاتی و آموزشی عمومی را رد کن مگر ارتباط مستقیم و مهمی با موارد بالا داشته باشد. صرف ذکر نام یک کشور یا شخص دلیل انتشار نیست. خبر تأییدنشده را قطعی جلوه نده و اطلاعات، آمار یا نقل‌قول اختراع نکن. اگر متن کافی نیست publish=false بگذار. فقط اهمیت 4 یا 5 قابل انتشار است؛ اهمیت 5 فقط برای رویداد بسیار مهم یا فوری. عنوان خبر منبع فارسی است؛ آن را ترجمه یا بازنویسی نکن. مقدار title_fa باید دقیقاً برابر عنوان اصلی باشد. خلاصه را در 3 تا 5 جمله کوتاه بنویس. خروجی فقط JSON باشد: {"publish":true,"importance":4,"category":"دیپلماسی","title_fa":"عنوان اصلی خبر","summary":"خلاصه فارسی"}"""


def make_prompt(article):
    body = article.get("full_text") or article.get("description") or ""
    return (PROMPT + "\n\nمنبع: " + article.get("source", "") +
            "\nعنوان اصلی: " + article.get("title", "") +
            "\nلینک: " + article.get("link", "") +
            "\nمتن خبر (ممکن است ناقص باشد):\n" + body[:ARTICLE_MAX_CHARS])


def parse_model_json(answer):
    a, b = answer.find("{"), answer.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("مدل JSON معتبر برنگرداند")
    obj = json.loads(answer[a:b + 1])
    importance = int(obj.get("importance", 0))
    summary, title = clean(obj.get("summary", "")), clean(obj.get("title_fa", ""))
    category = clean(obj.get("category", "سایر"))
    if importance not in (1, 2, 3, 4, 5) or not summary or len(summary) > 1100:
        raise ValueError("خروجی مدل نامعتبر است")
    return obj.get("publish") is True and importance >= 4, importance, category[:80], title[:300], summary


def analyze_gemini(article):
    url = ("https://generativelanguage.googleapis.com/v1beta/models/"
           f"{GEMINI_MODEL}:generateContent")
    obj = http_post_json(url, {
        "contents": [{"parts": [{"text": make_prompt(article)}]}],
        "generationConfig": {"temperature": 0.1,
                             "responseMimeType": "application/json"}},
        headers={"x-goog-api-key": GEMINI_KEY})
    candidates = obj.get("candidates", [])
    if not candidates:
        raise ValueError("Gemini پاسخ متنی نداد")
    parts = candidates[0].get("content", {}).get("parts", [])
    return parse_model_json("\n".join(p.get("text", "") for p in parts))


def telegram(method, fields):
    if DRY_RUN:
        log.info("[DRY_RUN] %s -> %s", method, str(fields)[:300])
        return {}
    if not TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN تنظیم نشده است")
    obj = http_post_form(f"https://api.telegram.org/bot{TOKEN}/{method}", fields)
    if not obj.get("ok"):
        raise RuntimeError("خطای تلگرام در " + method)
    return obj["result"]


def send_news(article, category, summary, importance):
    msg = (f"📰 {clean(article['title'])}\n\n{summary}\n\n"
           f"🏷 {category} | اهمیت: {importance}/5\n"
           f"🗞 منبع: {article['source']}\n🔗 {article['link']}")
    image = article.get("image", "")
    if image:
        try:
            telegram("sendPhoto", {"chat_id": CHANNEL, "photo": image,
                                   "caption": msg[:1000]})
            return
        except Exception as exc:
            log.info("ارسال عکس ناموفق؛ ارسال متن: %s", str(exc)[:100])
    telegram("sendMessage", {"chat_id": CHANNEL, "text": msg[:4000],
                             "disable_web_page_preview": "false"})


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            state = json.load(f)
        if isinstance(state, dict):
            return state
    except (OSError, ValueError):
        pass
    return {"posted": [], "reviewed": [], "greetings": {}, "daily": {}}


def save_state(state):
    state["posted"] = state["posted"][-5000:]
    state["reviewed"] = state["reviewed"][-5000:]
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, STATE_FILE)


def greeting_jobs(state):
    now = now_tehran()
    day = now.date().isoformat()
    greetings = state.setdefault("greetings", {})
    summaries = state.get("daily", {}).get("summaries", [])[:3]
    if 1 <= now.hour < 9 and greetings.get("goodnight") != day:
        telegram("sendMessage", {"chat_id": CHANNEL,
                                 "text": "🌙 شب‌بخیر؛ شب آرامی برای شما آرزو می‌کنیم."})
        greetings["goodnight"] = day
    if now.hour >= 9 and greetings.get("goodmorning") != day:
        text = "☀️ صبح‌بخیر؛ مهم‌ترین تحولات اخیر:\n\n" + (
            "\n".join(summaries) or "امروز هم مهم‌ترین خبرها را دنبال می‌کنیم.")
        telegram("sendMessage", {"chat_id": CHANNEL, "text": text[:3500]})
        greetings["goodmorning"] = day


def run_once():
    state = load_state()
    posted = dict.fromkeys(state.get("posted", []))
    reviewed = dict.fromkeys(state.get("reviewed", []))
    today = now_tehran().date().isoformat()
    if state.get("daily", {}).get("date") != today:
        state["daily"] = {"date": today, "summaries": []}
    greeting_jobs(state)

    candidates = []
    for source, (url, link_pattern) in SITES.items():
        try:
            content, final_url = http_get(url)
            items = parse_site(content, source, final_url, link_pattern)
            log.info("%s: %s خبر", source, len(items))
            for article in items:
                if not is_recent(article):
                    continue
                key = article_key(article)
                if article["link"] in posted or article["link"] in reviewed:
                    continue
                if key in posted or key in reviewed:
                    continue
                candidates.append((article, key))
        except Exception as exc:
            log.warning("منبع %s ناموفق: %s", source, str(exc)[:130])

    candidates.sort(key=lambda x: x[0].get("published", ""), reverse=True)
    unique, kept_titles = [], []
    for article, key in candidates:
        if any(titles_similar(article["title"], kept) for kept in kept_titles):
            continue
        kept_titles.append(article["title"])
        unique.append((article, key))

    gemini_used = published_count = 0
    for article, key in unique[:MAX_CANDIDATES]:
        if published_count >= MAX_PUBLISH_PER_RUN:
            break
        try:
            if not passes_prefilter(article):
                reviewed[key] = reviewed[article["link"]] = None
                continue
            if len(article.get("description", "")) < 400:
                fetch_article_content(article)
            if not article.get("full_text") and not article.get("description"):
                reviewed[key] = reviewed[article["link"]] = None
                continue
            if GEMINI_KEY and gemini_used < MAX_GEMINI_PER_RUN:
                gemini_used += 1
                publish, importance, category, _title, summary = analyze_gemini(article)
            elif ALLOW_RULE_ONLY:
                publish, importance, category = True, 4, "خبر"
                summary = clean(article.get("description", ""))[:700]
            else:
                log.info("بدون کلید Gemini و بدون حالت قانون‌محور، انتشار انجام نمی‌شود")
                break
            if not publish or (1 <= now_tehran().hour < 9 and importance < 5):
                reviewed[key] = reviewed[article["link"]] = None
                log.info("رد خبر: %s | اهمیت %s", article["title"], importance)
                continue
            send_news(article, category, summary, importance)
            reviewed[key] = reviewed[article["link"]] = None
            posted[article["link"]] = posted[key] = None
            state["daily"]["summaries"] = (
                ["• " + summary] + state["daily"].get("summaries", []))[:5]
            published_count += 1
            log.info("منتشر شد%s: %s", " (dry-run)" if DRY_RUN else "", article["title"])
        except Exception as exc:
            log.warning("پردازش خبر ناموفق «%s»: %s",
                        article.get("title", "?"), str(exc)[:170])

    state["posted"] = list(posted)
    state["reviewed"] = list(reviewed)
    save_state(state)
    log.info("پایان اجرا: %s انتشار؛ Gemini=%s؛ dry_run=%s",
             published_count, gemini_used, DRY_RUN)
    return published_count


if __name__ == "__main__":
    run_once()

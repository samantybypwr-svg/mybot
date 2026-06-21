# -*- coding: utf-8 -*-
import asyncio
import difflib
import html
import json
import logging
import os
import random
import re
import httpx
from datetime import datetime, timedelta, timezone
from telegram import Update, ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CommandHandler,
    ChatMemberHandler,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BOT_TOKEN = "8949153694:AAH2acDu4bmPRsXlOqRLv_ZkN-L3L2kzfk0"
OWNER_USERNAME = "@lLsamanll_98"
ASSISTANT_ADMIN_USERNAME = "@IR_SLASHER"  # ادمین کمکی - تو پنل شیشه‌ای پیوی نشون داده می‌شه
OWNER_ID = 8582925883  # تنها آیدی‌ای که رتبه‌ی «سازنده» رو داره - بالاترین مقام، ثابت و غیرقابل‌انتقال

# نقش‌های داخلی بات (مستقل از ادمین واقعی گروه) - جدا برای هر گروه
# مقدار: "ادمین"، "ادمین ویژه" یا "مالک"
# «سازنده» همیشه فقط از OWNER_ID خونده می‌شه، تو همه‌ی گروه‌ها یکیه و قابل تغییر/انتقال نیست
bot_roles = {}  # {chat_id: {user_id: "ادمین" | "ادمین ویژه" | "مالک"}}

ROLE_RANK = {
    "سازنده": 4,
    "مالک": 3,
    "ادمین ویژه": 2,
    "ادمین": 1,
}

# «سازنده» عمداً اینجا نیست: غیرقابل‌انتقاله و فقط با OWNER_ID شناخته می‌شه
PROMOTE_WORDS = {"مالک", "ادمین ویژه", "ادمین"}

# ── سیستم فعال/غیرفعال‌سازی دستورات (جدا برای هر گروه) ──────────────
# کلیدهایی که می‌شه با «غیرفعال [کلید]» / «فعال [کلید]» خاموش‌روشن کرد.
# «سرگرمی» یه کلید گروهیه: هم بازی‌های شرط‌بندی (سنگ/کاغذ/قیچی، زوج/فرد،
# کلمه، سوال_سخت) رو پوشش می‌ده هم بخش حیوان‌خونه/پت رو.
TOGGLE_COMMANDS = {
    "سیک":     "سیک (بن با کلمه‌ی سیک)",
    "بن":      "بن",
    "سکوت":    "سکوت",
    "اخطار":   "اخطار",
    "فیلتر":   "فیلتر کردن کلمه/عبارت",
    "سرگرمی":  "سرگرمی (بازی‌های شرط‌بندی + حیوان‌خونه/پت)",
    "چالش":    "چالش",
    "فال":     "فال",
    "حقیقت":   "حقیقت (بازی شجاعت/حقیقت)",
    "شجاعت":   "شجاعت (بازی شجاعت/حقیقت)",
    "تاس":     "تاس",
    "دعا":     "دعا",
    "خطبه":    "خطبه",
    "دلار":    "قیمت دلار",
}

# ── سیستم تم گروه (جدا برای هر گروه) ─────────────────────────────────
# هر گروه می‌تونه یکی از این ۴ تم رو داشته باشه. تم فقط یه «پریست» سریعه
# که خودش disabled_commands (و برای تم پسرونه، قفل پت) رو تنظیم می‌کنه؛
# بعد از انتخاب تم بازم می‌شه دستی با «فعال»/«غیرفعال» تغییرش داد.
GROUP_THEMES = {
    "مدیریت_گروه": "🛡️ مدیریت گروه (جدی)",
    "همه‌کاره":     "🤝 همه‌کاره (همه‌چی فعال)",
    "پسرانه":       "💪 پسرونه (بدون پت)",
    "دخترانه":      "🌸 دخترونه (همه‌چی فعال)",
}

# کلیدهایی از TOGGLE_COMMANDS که تو تم «مدیریت گروه» باید خاموش بشن
# (یعنی فقط ابزارهای مدیریتی/امنیتی فعال می‌مونن: سیک/بن/سکوت/اخطار/فیلتر)
THEME_DISABLED_KEYS = {
    "مدیریت_گروه": {"سرگرمی", "چالش", "فال", "حقیقت", "شجاعت", "تاس", "دعا", "خطبه", "دلار"},
    "همه‌کاره":     set(),
    "پسرانه":       set(),
    "دخترانه":      set(),
}

# گروه‌هایی که تو تم «پسرونه»ان و باید بخش حیوان‌خونه/پت (نه کل سرگرمی) قفل باشه
group_no_pet_chats = set()   # {chat_id, chat_id, ...}
group_theme = {}             # {chat_id: "مدیریت_گروه" | "همه‌کاره" | "پسرانه" | "دخترانه"}

# ── سیستم قفل محتوا (جدا برای هر گروه) ──────────────────────────────
# هر گروه یه ست از کلیدهای قفل‌شده داره. وقتی کلیدی تو ست باشه یعنی
# اون نوع محتوا «قفله» و با فرستادنش پیام حذف می‌شه (پیش‌فرض: همه آزادن).
LOCK_TYPES = {
    "لینک":            "لینک",
    "متن":             "متن",
    "آیدی":            "آیدی (منشن/یوزرنیم)",
    "استیکر":          "استیکر",
    "عکس":             "عکس",
    "ویدیو":           "ویدیو",
    "ویس":             "ویس",
    "فایل":            "فایل",
    "گیف":             "گیف",
    "آهنگ":            "آهنگ",
    "فحش":             "فحش",
    "کلمات_غیرمجاز":   "کلمات غیرمجاز",
    "متن_انگلیسی":     "متن انگلیسی",
    "ریپلای":          "ریپلای",
    "فوروارد":         "فوروارد",
    "ویرایش":          "ویرایش پیام",
    "ایموجی":          "ایموجی",
    "کد_هنگی":         "کد هنگی",
    "نظرسنجی":         "نظرسنجی",
    "شماره_تلفن":      "شماره تلفن",
    "عدد":             "عدد",
    "هشتگ":            "هشتگ",
    "متادیتا":         "متادیتا (لینک‌های مخفی)",
    "کپشن":            "کپشن",
    "محتوا":           "محتوا (هر چیزی غیر از متن خام)",
    "اسپم":            "اسپم",
    "فایل_حجیم":       "فایل حجیم",
}

# نام‌های جایگزین/بدون آندرلاین که کاربر ممکنه به‌جای کلید اصلی بنویسه
LOCK_ALIASES = {
    "کلمات غیرمجاز": "کلمات_غیرمجاز",
    "متن انگلیسی": "متن_انگلیسی",
    "کد هنگی": "کد_هنگی",
    "شماره تلفن": "شماره_تلفن",
    "فایل حجیم": "فایل_حجیم",
    "رسانه": "__MEDIA__",  # کلید مخصوص برای قفل/آزاد کردن همه‌ی رسانه‌ها یکجا
    "رسانه کامل": "__MEDIA__",
}

# دسته‌ی «رسانه» که با «قفل رسانه» / «قفل رسانه کامل» یکجا قفل/آزاد می‌شن
MEDIA_LOCK_KEYS = {"استیکر", "عکس", "ویدیو", "ویس", "فایل", "گیف", "آهنگ"}

# آستانه‌ی «فایل حجیم» (به بایت) — بالاتر از این حجم با قفل «فایل_حجیم» حذف می‌شه
LARGE_FILE_THRESHOLD_BYTES = 20 * 1024 * 1024  # ۲۰ مگابایت

# تنظیمات اسپم: تو این بازه‌ی زمانی، اگه کاربر بیش از این تعداد پیام بفرسته اسپمه
SPAM_WINDOW_SECONDS = 8
SPAM_MAX_MESSAGES = 6
SPAM_MUTE_MINUTES = 30


def _build_lock_command_pattern(trigger_word: str) -> str:
    """رجکس امن برای دستورهای «قفل»/«آزاد» می‌سازه: فقط وقتی کل پیام دقیقاً
    «[trigger_word]» تنهاست یا «[trigger_word] [یه نام معتبر از لیست قفل‌ها]»
    باشه فعال می‌شه. این جلوی این باگ رو می‌گیره که یه جمله‌ی عادی که
    تصادفاً با کلمه‌ی «قفل»/«آزاد» شروع می‌شه (مثلاً «قفل در خرابه») رو هم
    به اشتباه به‌عنوان دستور بشناسه."""
    valid_names = set()
    for key in LOCK_TYPES:
        valid_names.add(key)
        valid_names.add(key.replace("_", " "))
    for alias in LOCK_ALIASES:
        valid_names.add(alias)
    # طولانی‌ترها اول، تا مثلاً «شماره تلفن» قبل از یه تطبیق ناقص چک بشه
    escaped = sorted((re.escape(n) for n in valid_names), key=len, reverse=True)
    names_alt = "|".join(escaped)
    return rf"^{trigger_word}(\s+(?:{names_alt}))?\s*$"

content_locks = {}   # {chat_id: {lock_key, lock_key, ...}}
spam_warns = {}       # {chat_id: {user_id: count}} — اخطارهای اسپم (ذخیره می‌شه)
spam_msg_times = {}   # {chat_id: {user_id: [timestamp, ...]}} — موقتیه، ذخیره نمی‌شه

# گروه‌هایی که فعال شدن (یعنی یه نفر «فعال» رو فرستاده و مالک شده)
# تا یه گروه تو این لیست نباشه، هیچ دستوری توش کار نمی‌کنه (به‌جز سازنده‌ی اصلی بات)
activated_chats = set()  # {chat_id, chat_id, ...}

# کلمه‌ای که با نوشتنش گروه فعال می‌شه و نویسنده مالک اون گروه می‌شه
ACTIVATION_WORD = "فعال"

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ── حافظه‌ی گروه‌ها (برای پیام «ربات فعال شد» موقع روشن شدن) ──
KNOWN_CHATS_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "known_chats.json"
)


def load_known_chats() -> set:
    try:
        with open(KNOWN_CHATS_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    except (FileNotFoundError, json.JSONDecodeError):
        return set()


def save_known_chats(chats: set):
    with open(KNOWN_CHATS_FILE, "w", encoding="utf-8") as f:
        json.dump(list(chats), f)


known_chats = load_known_chats()


def remember_chat(chat_id: int):
    if chat_id not in known_chats:
        known_chats.add(chat_id)
        save_known_chats(known_chats)


# ذخیره داده‌ها - همه‌چی جدا جدا برای هر گروهه: {chat_id: {...}}
# (به‌جز سازنده که رتبه‌ش تو همه‌ی گروه‌ها یکیه و از OWNER_ID خونده می‌شه و ذخیره نمی‌شه)
warn_count = {}        # {chat_id: {user_id: count}}
user_stats = {}         # {chat_id: {user_id: {"messages":0, "title":"", "name":"", "real_name":""}}}
filtered_words = {}      # {chat_id: {word, word, ...}}
filtered_phrases = {}    # {chat_id: {phrase, phrase, ...}}
filtered_stickers = {}   # {chat_id: {file_unique_id, ...}}
muted_users = {}         # {chat_id: {user_id: {"name": str, "until": iso_str | None}}}
user_coins = {}          # {user_id: int}  — سکه‌های هر کاربر (سراسری، نه جدا برای هر گروه)
active_word_games = {}   # {chat_id: {"word": str, "shuffled": str, "bet": int, "user_id": int, "task": Task}}
active_trivia_games = {} # {chat_id: {"question": str, "answers": [str,...], "bet": int, "user_id": int, "task": Task}}
group_info = {}          # {chat_id: {"title": str, "adder_name": str, "adder_username": str, "adder_id": int|None}}
disabled_commands = {}   # {chat_id: {toggle_key, toggle_key, ...}} — دستورهایی که تو این گروه خاموشن
user_inventory = {}      # {user_id: {"vip_title": bool, "insurance": int, "lucky_until": iso_str|None, "pet": {"name":str,"level":int,"xp":int}|None}}

DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot_data.json")


def load_data():
    """نقش‌ها، آمار و فیلترهای هر گروه رو از فایل می‌خونه (اگه از قبل وجود داشته باشه)."""
    global bot_roles, warn_count, user_stats, filtered_words, filtered_phrases, filtered_stickers, activated_chats, muted_users, user_coins, group_info, user_inventory, disabled_commands, content_locks, spam_warns, group_theme, group_no_pet_chats
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return

    bot_roles = {
        int(cid): {int(uid): role for uid, role in roles.items()}
        for cid, roles in raw.get("bot_roles", {}).items()
    }
    warn_count = {
        int(cid): {int(uid): n for uid, n in counts.items()}
        for cid, counts in raw.get("warn_count", {}).items()
    }
    user_stats = {
        int(cid): {int(uid): s for uid, s in stats.items()}
        for cid, stats in raw.get("user_stats", {}).items()
    }
    filtered_words = {int(cid): set(w) for cid, w in raw.get("filtered_words", {}).items()}
    filtered_phrases = {int(cid): set(p) for cid, p in raw.get("filtered_phrases", {}).items()}
    filtered_stickers = {int(cid): set(s) for cid, s in raw.get("filtered_stickers", {}).items()}
    muted_users = {
        int(cid): {int(uid): m for uid, m in users.items()}
        for cid, users in raw.get("muted_users", {}).items()
    }
    user_coins = {int(uid): n for uid, n in raw.get("user_coins", {}).items()}
    group_info = {int(cid): info for cid, info in raw.get("group_info", {}).items()}
    user_inventory = {int(uid): inv for uid, inv in raw.get("user_inventory", {}).items()}
    disabled_commands = {int(cid): set(keys) for cid, keys in raw.get("disabled_commands", {}).items()}
    content_locks = {int(cid): set(keys) for cid, keys in raw.get("content_locks", {}).items()}
    spam_warns = {
        int(cid): {int(uid): n for uid, n in counts.items()}
        for cid, counts in raw.get("spam_warns", {}).items()
    }
    group_theme = {int(cid): theme for cid, theme in raw.get("group_theme", {}).items()}
    group_no_pet_chats = {int(cid) for cid in raw.get("group_no_pet_chats", [])}

    if "activated_chats" in raw:
        activated_chats = {int(cid) for cid in raw.get("activated_chats", [])}
    else:
        # مهاجرت: این فیلد تازه اضافه شده. تا گروه‌های قدیمی که از قبل
        # با بات کار می‌کردن یهو قفل نشن، همه‌ی گروه‌های شناخته‌شده‌ی
        # قبلی رو از قبل «فعال» در نظر می‌گیریم.
        activated_chats = set(known_chats)
        save_data()


def save_data():
    """همه‌ی دیتا رو تو فایل ذخیره می‌کنه تا با ریستارت بات از بین نره."""
    raw = {
        "bot_roles": {str(c): {str(u): r for u, r in d.items()} for c, d in bot_roles.items()},
        "warn_count": {str(c): {str(u): n for u, n in d.items()} for c, d in warn_count.items()},
        "user_stats": {str(c): {str(u): s for u, s in d.items()} for c, d in user_stats.items()},
        "filtered_words": {str(c): list(s) for c, s in filtered_words.items()},
        "filtered_phrases": {str(c): list(s) for c, s in filtered_phrases.items()},
        "filtered_stickers": {str(c): list(s) for c, s in filtered_stickers.items()},
        "activated_chats": list(activated_chats),
        "muted_users": {str(c): {str(u): m for u, m in d.items()} for c, d in muted_users.items()},
        "user_coins": {str(u): n for u, n in user_coins.items()},
        "group_info": {str(c): info for c, info in group_info.items()},
        "user_inventory": {str(u): inv for u, inv in user_inventory.items()},
        "disabled_commands": {str(c): list(s) for c, s in disabled_commands.items()},
        "content_locks": {str(c): list(s) for c, s in content_locks.items()},
        "spam_warns": {str(c): {str(u): n for u, n in d.items()} for c, d in spam_warns.items()},
        "group_theme": {str(c): theme for c, theme in group_theme.items()},
        "group_no_pet_chats": list(group_no_pet_chats),
    }
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(raw, f, ensure_ascii=False)
    except Exception as e:
        logger.warning(f"نشد دیتا ذخیره بشه: {e}")


# ── ذخیره‌سازی دسته‌ای (batched) برای سرعت بیشتر ──────────
# هر پیام معمولی فقط شمارنده‌ها رو تو حافظه آپدیت می‌کنه و save_data واقعی
# (که I/O روی دیسکه و می‌تونه کند باشه) رو با تاخیر کوتاه و در executor جدا
# اجرا می‌کنه تا event loop اصلی هیچ‌وقت برای نوشتن فایل بلاک نشه.
_save_pending = False
_save_lock = asyncio.Lock()


def queue_save_data():
    """درخواست ذخیره‌ی دیتا رو ثبت می‌کنه؛ اجرای واقعیش batched و async انجام می‌شه."""
    global _save_pending
    _save_pending = True
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_debounced_save())
    except RuntimeError:
        # اگه لوپ در حال اجرا نبود (مثلاً موقع تست)، مستقیم ذخیره کن
        save_data()


async def _debounced_save():
    """چند تا درخواست ذخیره‌ی پشت‌سرهم رو تو یه ذخیره‌ی واحد ادغام می‌کنه
    و خود نوشتن فایل رو تو یه ترد جدا (executor) اجرا می‌کنه تا بلاک نشه."""
    global _save_pending
    if _save_lock.locked():
        return  # یه ذخیره از قبل در صف هست، نیازی به صف اضافه نیست
    async with _save_lock:
        await asyncio.sleep(1.5)  # صبر کوتاه تا چند پیام پشت‌سرهم با هم ذخیره بشن
        if not _save_pending:
            return
        _save_pending = False
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, save_data)


load_data()

DIS_RESPONSES = [
    "جانم؟ 👀 صدام کردی؟",
    "بله؟ اسممو آوردی؟ 😏 چیکارم داری؟",
    "اینجام! چی شد؟ 🤖",
    "هوم؟ با منیی؟ 👁️ بگو بگو...",
    "بله قربان؟ 🫡 در خدمتم!",
    "اِ اِ، اسممو گفتی! 😄 چی می‌خوای؟",
    "جانم عزیزم؟ 🤍 بگو چی شده",
    "آره منم دیدم 😎 بگو چیه؟",
]

GREETINGS = ["سلام", "سلااام", "سلامم", "هی", "hello", "hi", "درود", "علیک", "hey"]

# کلمات کلیدی بیشتر برای واکنش‌های خودکار
KEYWORD_RESPONSES = {
    "خداحافظ": [
        "خداحافظ {name} جان! زود برگرد، دلم برات تنگ میشه 🥺👋",
        "بای {name}! مواظب خودت باش، اینجا منتظرتم 🤍",
        "برو به سلامت {name}! ولی زود بیا، بدون تو گروه نصفه‌ست 😔",
        "فعلاً {name}! امیدوارم هر جا میری خوش بگذره 🌟",
    ],
    "بای": [
        "بای بای {name}! 👋 زود برگرد ها!",
        "خداحافظ عزیزم! 😊 دلم برات تنگ میشه",
        "بای {name}! مراقب خودت باش 🤍",
    ],
    "خوبی": [
        "خوبم ممنون {name} جان! تو خوبی؟ چه خبر؟ 😊",
        "عالیم! ممنون که پرسیدی {name} 🙌 تو چطوری؟",
        "بد نیستم، تو چی {name}؟ همه چیز اوکیه؟ 😎",
        "خوبم عزیزم 🤍 ولی از وقتی پرسیدی حالم بهتر شد 😄",
    ],
    "چطوری": [
        "خوبم مرسی {name}! تو چطوری؟ 😄",
        "عالی! ممنون که پرسیدی 🌟 تو خوبی؟",
        "بهترم! حالا که تو اینجایی 😊",
    ],
    "ممنون": [
        "خواهش می‌کنم {name} جان! هر وقت کاری داشتی اینجام 🙏",
        "قربونت {name}، وظیفه‌ام بود 😊 خوشحالم که تونستم کمک کنم",
        "نه بابا! من ممنونتم که هستی 🤍",
        "اختیار داری عزیزم! خوشحال شدم 💛",
    ],
    "مرسی": [
        "خواهش می‌کنم! 😊 هر وقت کار داشتی بگو",
        "قابلی نداشت {name} جان! 🙌",
        "نوش جونت! اینقدر تشکر نکن، شرمنده میشم 🥺",
    ],
    "تشکر": [
        "خواهش می‌کنم {name}! خوشحالم که مفید بودم 🙏",
        "کاری نکردم عزیزم 🤍 همیشه اینجام",
    ],
    "ناراحت": [
        "آخی {name} 😢 چی شده؟ بگو شاید بتونم کمک کنم 🫂",
        "نگران تو شدم {name}... چی اذیتت می‌کنه؟ 💙",
        "دلم برات سوخت {name} 🥺 بگو ببینم چه اتفاقی افتاده",
    ],
    "ناراحتم": [
        "اِ چرا ناراحتی {name}؟ 😢 بگو شاید بتونم کمکی کنم 🫂",
        "آخی دلم سوخت 🥺 بگو چی شده {name} جان",
        "نمیتونم ببینم ناراحتی {name}... بگو ببینم چی شده 💙",
    ],
    "گریه": [
        "آخی {name} گریه نکن 🥺 چی شده؟ بگو 🫂",
        "دلم شکست... چرا گریه می‌کنی {name}؟ 😢 بگو ببینم",
        "اینجام {name} 🤍 گریه نکن، بگو چی شده",
    ],
    "گریم گرفت": [
        "آخ نه... چرا؟ چی شده {name}؟ 🫂",
        "بگو ببینم {name}، شاید بتونم کمک کنم 💙",
    ],
    "دلتنگ": [
        "منم دلتنگ میشم {name} 🤍 دلتنگ کی هستی؟",
        "دلتنگی سخته 💙 بگو دلت برای کی تنگ شده {name}",
    ],
    "دلم تنگ شده": [
        "آخی {name} 🥺 دلتنگی سخته... دلت برای کی تنگ شده؟",
        "منم دلم برات تنگ شده بود {name} 🤗💛",
        "دلتنگی رو درک می‌کنم {name} 💙 بگو ببینم",
    ],
    "خسته": [
        "خسته نباشی {name} 💆 یه استراحت کوچولو بکن، حقته",
        "آخی {name} خسته‌ای؟ 😔 برو یکم بخواب، فردا بهتره",
        "خستگیت در بره {name} 🤍 امیدوارم زود حالت جا بیاد",
    ],
    "خسته‌ام": [
        "استراحت کن عزیزم 💆 بدنت حقت داره",
        "آخی {name}... یکم بخواب، فردا روز بهتریه 😴",
        "خستگی رو درک می‌کنم 💙 مراقب خودت باش {name}",
    ],
    "خوشحال": [
        "وای {name} خوشحالی؟ منم خوشحال شدم! 🎉 چی شده؟",
        "خوشحالی تو خوشحالی منه {name} 😄✨ بگو چی شده!",
        "ییی! خوشحالم که خوشحالی {name} 🎊",
    ],
    "خندیدم": [
        "هاهاها {name} چی شد؟ 😂 منم بخنده!",
        "خوبه که می‌خندی {name} 😄 خنده طول عمر میاره!",
        "بگو بگو چی شد که خندیدی؟ 😂 منم می‌خوام بخندم",
    ],
    "خندم گرفت": [
        "هاهاها! چی شد؟ 😂 بگو منم بخندم",
        "وای خوبه! بگو ببینم {name} 😄",
    ],
    "دوست دارم": [
        "منم دوستت دارم {name}! 💛 ولی اگه به من میگی، باید بدونی من یه ربات خجالتیم 😳",
        "آخ جون! منم دوستت دارم {name} 🤍",
        "وای {name} شرم کردم 🥺 منم دوستت دارم عزیزم 💛",
    ],
    "عاشقتم": [
        "وای {name} 😳 شرمنده شدم... ولی منم دوستت دارم! 💛",
        "آخ جون! ولی {name} جان من یه ربات احساساتی هستم 🤖🥺 منم دوستت دارم",
        "ای بابا {name} 😄🤍 چیکارم کردی! ممنون",
    ],
    "بوس": [
        "ای بابا {name}! 😳 ممنون... شرمنده شدم 💛",
        "آخ جون! 😄🤍 ممنون {name} عزیزم",
        "وای {name} 🥺 خجالت دادی منو! ممنون 💋",
    ],
    "عصبانی": [
        "آروم باش {name} 😌 نفس عمیق بکش... چی شده؟",
        "نگران شدم {name}... چی عصبانیت کرده؟ بگو شاید بتونم کمک کنم 💙",
        "عصبانیت ارزش نداره {name} 🥺 بگو ببینم چی شده",
    ],
    "عصبانیم": [
        "آروم باش {name} 🌸 بگو چی شده، اینجام گوش میدم",
        "نفس عمیق بکش {name}... چی اذیتت کرده؟ 😌",
    ],
    "شب بخیر": [
        "شب بخیر {name} 🌙 خواب‌های خوب و شیرین ببینی 💤",
        "شب خوش {name} عزیزم! فردا با انرژی پا شو 🌟",
        "شب بخیر {name}! امیدوارم استراحت خوبی داشته باشی 🌙🤍",
    ],
    "صبح بخیر": [
        "صبح بخیر {name}! ☀️ امیدوارم روز فوق‌العاده‌ای داشته باشی",
        "سلام صبح بخیر {name} جان! 🌅 روز خوبی در انتظارته",
        "صبحت بخیر {name}! ☀️ بیدار شدی؟ بزن بریم امروز رو فتح کنیم 💪",
    ],
    "تولدت مبارک": [
        "وای تولدت مبارک {name}! 🎂🎉 امیدوارم همه آرزوهات برآورده بشه 🥳",
        "هپی برثدی {name}! 🎊 سال‌هاتون پر از شادی و سلامتی 🎂",
        "تولدت مبارک {name} عزیزم! 🎉 یه سال دیگه بهتر از قبل 💫",
    ],
    "حوصله ندارم": [
        "آخی {name} 😔 بیا یه بازی بزن حالت جا بیاد! «سنگ ۱۰۰۰» بزن 😄",
        "بی‌حوصله‌ای؟ بیا «کلمه ۵۰۰» بزن، هیجان داره! 🎮",
        "یه «چالش» بزن {name}، حالت عوض میشه 🎯",
    ],
    "بی حوصله": [
        "بی‌حوصلگی بده! بیا «زوج ۱۰۰۰» بزن، شاید شانست بیاد 🎲",
        "بیا یه «کلمه ۵۰۰» بزن {name}، حالت جا میاد 🎮",
    ],
    "سلامتی": [
        "سلامت باشی {name}! 🙏 به سلامتی همه",
        "نوش جونت {name}! 🥂 به سلامتی",
    ],
    "گشنمه": [
        "وای {name} من که نمیتونم غذا بهت بدم ولی بدو یه چیز خوشمزه بخور 🍔😋",
        "آخی گشنته؟ 😄 برو یه چیزی بخور {name}، نوش جونت 🍕",
    ],
    "خوابم": [
        "برو بخواب {name} راحت 😴 فردا بیشتر می‌بینیم",
        "شب بخیر {name}! 🌙 خواب خوب ببینی",
        "برو بخواب عزیزم 💤 استراحت کن",
    ],
    "باهوش": [
        "ممنون {name}! خودمم همینطور فکر می‌کنم 😎 مغز من پر از هوشه",
        "آره دیگه! ربات باهوش یه ربات خوبه 😄 ممنون {name}",
    ],
    "احمق": [
        "اِ {name}! این چه حرفیه؟ 😅 بیا با هم رفیق باشیم بهتره",
        "نه نه {name}! من احمق نیستم، فقط گاهی اشتباه می‌کنم 😄",
    ],
    "عالیه": [
        "آره واقعاً عالیه! 🌟 موافقم {name}",
        "خوشحالم که عالیه {name}! 😄✨",
    ],
    "آفرین": [
        "ممنون {name} 😄🙏 قربونت",
        "وای ممنون! 🤍 خوشحال شدم {name}",
        "آفرین به خودت {name} که آفرین گفتی! 😄",
    ],
    "کمک": [
        "بگو چی شده {name}، شاید بتونم کمکت کنم 🙌",
        "اینجام {name}! چی لازم داری؟ 💙",
    ],
    "باور نمیکنم": [
        "واقعیه {name}! باور کن 😯",
        "جدی میگم {name}! 😄 شوخی ندارم",
    ],
    "نمیدونم": [
        "منم نمیدونم {name} 😄 ولی شاید «فال» بدونه 🔮",
        "سوال خوبیه {name}! 🤔 ولی من هم جوابشو نمیدونم",
    ],
    "خوش بگذره": [
        "ممنون {name}! بهت هم خوش بگذره 🎉",
        "مرسی {name}! امیدوارم بهترین وقتت باشه 🌟",
    ],
    "چقدر خوب": [
        "خوشحالم که خوشحالی {name} 😄🎉",
        "وای چه خبر خوبیه! بگو بگو {name} 🎊",
    ],
    "دلم میخواد": [
        "بگو {name}! چی دلت می‌خواد؟ 😄",
        "اوه اوه! بگو ببینم {name} 👀",
    ],
    "خوش بودم": [
        "خوشحالم که خوش بودی {name} 😊 امیدوارم همیشه اینطور باشه",
    ],
    "دلم میخواد": [
        "آره؟ بگو {name} چی دلت می‌خواد 😄",
    ],
}
CHALLENGES = [
    "۱۰ تا اسکوات برو! 🏋️",
    "یه جوک بگو که همه بخندن 😂",
    "اسم ۵ تا کشور با حرف آ بگو 🌍",
    "۳۰ ثانیه نفس نکش! 😤",
    "یه شعر دو بیتی بگو 📝",
    "بدون خندیدن ۱ دقیقه دوام بیار 😐",
    "اسم ۵ تا بازیگر ایرانی بگو 🎬",
    "یه کلمه بگو که با ق شروع بشه و با ق تموم بشه 🤔",
    "۲۰ تا پوش‌آپ برو 💪",
    "بدون استفاده از حرف الف یه جمله بساز ✍️",
    # چالش‌های پرسشی و شخصی 👇
    "سه تا چیز که امروز خوشحالت کرد رو بگو 😊",
    "یه خاطره‌ی خنده‌دار از بچگیت تعریف کن 🧒",
    "اگه فقط می‌تونستی یه غذا بخوری، چی انتخاب می‌کردی؟ 🍕",
    "یه چیزی که همیشه آرزوشو داشتی بگو ✨",
    "محبوب‌ترین فیلم یا سریالت چیه و چرا؟ 🎬",
    "اگه می‌تونستی یه ابرقدرت داشته باشی، چی انتخاب می‌کردی؟ 🦸",
    "یه عادت عجیب که داری رو بگو 😅",
    "بهترین هدیه‌ای که تا حالا گرفتی چی بوده؟ 🎁",
    "اگه یه روز پادشاه دنیا بودی، اولین کارت چی بود؟ 👑",
    "سه تا چیزی که نمی‌تونی بدون اونا زندگی کنی رو بگو 💛",
    "خاطره‌انگیزترین سفرت کجا بوده؟ ✈️",
    "اگه می‌تونستی با یه آدم مشهور دوست بشی، کی رو انتخاب می‌کردی؟ 🌟",
    "غذای موردعلاقه‌ات از بچگی چی بوده؟ 🍝",
    "یه چیز خنده‌دار که تو این گروه اتفاق افتاده رو تعریف کن 😂",
    "اگه یه حیوون بودی، چی می‌خواستی باشی؟ 🐾",
    "بهترین نصیحتی که تا حالا شنیدی چی بوده؟ 💭",
    "آهنگ موردعلاقه‌ی این هفته‌ت چیه؟ 🎵",
    "یه چیزی که همیشه می‌خواستی یاد بگیری بگو 📚",
    "اگه یه روز اضافه به هفته داشتی، چیکار می‌کردی؟ 🗓️",
    "خجالت‌آورترین خاطره‌ت چیه؟ 🙈",
    "سه تا صفت که فکر می‌کنی خوب توصیفت می‌کنن بگو 🪞",
    "اگه یه کتاب بودی، اسمت چی بود؟ 📖",
    "بهترین دوستیت تو این گروه با کیه و چرا؟ 🤝",
    "یه رویای عجیب که دیدی رو تعریف کن 💤",
    "اگه یه شهر جدید می‌ساختی، اسمشو چی می‌ذاشتی؟ 🏙️",
    "موردعلاقه‌ترین فصل سال برات کدومه و چرا؟ 🍂",
    "یه چیزی که اخیراً یاد گرفتی بگو 🧠",
    "اگه می‌تونستی به ۱۰ سال پیش برگردی، به خودت چی می‌گفتی؟ ⏳",
    "بامزه‌ترین لقبی که تا حالا داشتی چی بوده؟ 😄",
    "سه تا چیز که تو این گروه دوست داری بگو 💛",
    "اگه یه روز نامرئی می‌شدی چیکار می‌کردی؟ 👻",
    "خاطره‌ای که هیچوقت فراموش نمی‌کنی رو بگو 🤍",
    "محبوب‌ترین بازی دوران بچگیت چی بوده؟ 🎮",
    "اگه می‌تونستی یه زبون جدید یاد بگیری، کدومو انتخاب می‌کردی؟ 🗣️",
    "بهترین تصمیمی که تو زندگیت گرفتی چی بوده؟ ✅",
    "اگه یه روز معلم بودی، چی درس می‌دادی؟ 🍎",
    "یه ترسی که داری رو بگو (شوخی یا جدی) 😬",
    "موردعلاقه‌ترین رنگت چیه و چرا همون؟ 🎨",
    "اگه می‌تونستی یه چیز رو تو دنیا تغییر بدی، چی بود؟ 🌍",
    "سه تا چیزی که امسال یاد گرفتی رو بگو 📌",
]

FALS = [
    "🔮 فالت: امروز روز خوبیه! یه قدم جدید بردار، موفق میشی.",
    "🌟 فالت: یه خبر خوب در راهه، صبور باش.",
    "🍀 فالت: دوستی قدیمی دوباره پیداش میشه.",
    "☀️ فالت: امروز انرژی مثبت زیادی داری، ازش استفاده کن!",
    "🌙 فالت: شب خوبی در انتظارته، استراحت کن.",
    "💫 فالت: یه فرصت طلایی جلوته، از دستش نده!",
    "🎯 فالت: هدفت رو دنبال کن، نزدیکه!",
    "🌈 فالت: بعد از سختی‌ها، روزهای بهتری میان.",
]

DUAS = [
    "🤲 اللهم اجعل عواقب امورنا خیراً",
    "🤲 رَبَّنَا آتِنَا فِی الدُّنْیَا حَسَنَةً وَفِی الْآخِرَةِ حَسَنَةً",
    "🤲 اللهم إنی أسألک العفو والعافیة",
    "🤲 رَبِّ اشْرَحْ لِی صَدْرِی وَیَسِّرْ لِی أَمْرِی",
    "🤲 اللهم بارک لنا فیما رزقتنا",
]

KHOTBAS = [
    "📖 الناس نیام فإذا ماتوا انتبهوا - مردم در خوابند، وقتی بمیرند بیدار می‌شوند.",
    "📖 من عرف نفسه فقد عرف ربه - هر که خود را شناخت، پروردگارش را شناخته.",
    "📖 العلم نور - علم نور است.",
    "📖 خیر الناس أنفعهم للناس - بهترین مردم سودمندترین آن‌ها برای دیگران است.",
]

# ── بازی شجاعت یا حقیقت (Truth or Dare) ──────────────────
TRUTHS = [
    "بزرگ‌ترین ترست چیه؟ 😨",
    "یه دروغی که گفتی و کسی نفهمید چی بود؟ 🤫",
    "خجالت‌آورترین کاری که تا حالا کردی چیه؟ 🙈",
    "اگه می‌تونستی یه چیزو درباره‌ی خودت تغییر بدی، چی بود؟ 🪞",
    "آخرین باری که گریه کردی کی بود و چرا؟ 😢",
    "یه رازی که تا حالا به کسی نگفتی رو بگو 🤐",
    "از کدوم عضو این گروه بیشتر خوشت میاد و چرا؟ 💬",
    "بدترین عادتت چیه؟ 😅",
    "اگه یه روز می‌تونستی نامرئی باشی چیکار می‌کردی؟ 👻",
    "تا حالا عاشق شدی؟ چه حسی بود؟ 💭",
    "یه چیزی که همیشه آرزوش رو داشتی ولی هیچوقت بهش نرسیدی چیه؟ ✨",
    "بدترین کابوسی که دیدی چی بود؟ 💤",
    "اگه می‌تونستی یه نفر رو از زندگیت پاک کنی، کی بود؟ 🚫",
    "آخرین دروغی که گفتی چی بود؟ 🤥",
    "از چه چیزی بیشتر از همه خجالت می‌کشی؟ 😳",
]

DARES = [
    "۱۰ بار بپر بالا و پایین 🦘",
    "یه صدای حیوون دربیار که بقیه حدس بزنن چیه 🐾",
    "۳۰ ثانیه بدون پلک زدن نگاه کن 👀",
    "یه رقص ۱۵ ثانیه‌ای اجرا کن (اگه ویس بفرستی بهتره!) 💃",
    "با صدای یه آدم مشهور حرف بزن 🎤",
    "یه شعر بداهه درباره‌ی گروه بگو 📝",
    "۲۰ ثانیه فقط با اشاره حرف بزن 🤲",
    "یه عکس سلفی با قیافه‌ی خنده‌دار بفرست 🤳",
    "اسم همه‌ی اعضای فعال گروه رو حفظ کن و بگو 👥",
    "یه پیام تشکر بامزه به یکی از اعضای گروه بفرست 💌",
    "۱۰ ثانیه بدون خندیدن به یه جوک گوش بده 😐",
    "صدای خنده‌ی عجیب‌غریب دربیار 🤪",
    "یه ویس بفرست و آهنگ مورد علاقه‌ت رو بخون 🎵",
    "پروفایلت رو ۱۰ دقیقه با یه عکس خنده‌دار عوض کن 🖼️",
    "یه کلیپ کوتاه از خودت با یه حرکت عجیب بفرست 🎬",
]


PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
ENGLISH_DIGITS = "0123456789"
PERSIAN_TO_EN_TABLE = str.maketrans(PERSIAN_DIGITS, ENGLISH_DIGITS)


def fa_to_en_digits(text: str) -> str:
    return text.translate(PERSIAN_TO_EN_TABLE)


# پشتیبانی ربات — فقط وقتی دقیقاً «پشتیبانی ربات» نوشته بشه
SUPPORT_TRIGGER = "پشتیبانی ربات"

SUPPORT_RESPONSES = [
    "🛠️ برای پشتیبانی ربات می‌تونی با @IR_SLASHER در ارتباط باشی! 💬",
    "📩 پشتیبانی؟ فقط کافیه به @IR_SLASHER پیام بدی، همیشه در خدمته 🙌",
    "🔧 بخش پشتیبانی ربات: @IR_SLASHER — هر مشکلی داشتی اونجا حل می‌شه ✅",
    "💡 برای هرگونه سوال یا مشکل با ربات، @IR_SLASHER آماده‌ی کمکه 🤝",
    "📬 پشتیبانی ربات از طریق @IR_SLASHER انجام می‌شه، بهش پیام بده 😊",
]

RANDOM_CHATTER = [
    "😄 یه حرفی بزنید دیگه، ساکته اینجا",
    "🤔 جالبه...",
    "هوم، ادامه بده می‌شنوم 👂",
    "آره آره، موافقم 😎",
    "واقعاً؟! 😯 جدی میگی؟",
    "خب که چی؟ 😏 ادامه بده",
    "این گروه همیشه شلوغه، دوستش دارم 😄",
    "یه چیزی بگم؟ هیچی، فقط داشتم نگاه می‌کردم 👁️",
    "وای اینقدر حرف می‌زنید، نفسم برید 😂",
    "منم هستم ها، یادتون نره 🤖",
    "بحث داغه اینجا 🔥 ادامه بدید",
    "جالب جالب... 🤔",
    "خوشحالم اینجام 🤗 شما خوبید؟",
    "وای این گروه چقدر باحاله 😍",
    "یه وقتایی دلم می‌خواد آدم بودم... ولی خب، ربات بودن هم بده نیست 🤖😄",
    "گاهی وقتا فکر می‌کنم... ولی نه، فکر کردن برای آدماست 😄",
    "اینجام اگه کاری داشتید 👀 فقط صدام کنید",
    "امروز حالم خوبه! شما چطورید؟ 😊",
    "یه چیزی هست که می‌خوام بگم... ولی یادم رفت 😅",
    "دلم می‌خواد یه روز همه‌تون رو ببینم! ولی خب... ربات دیدن نداره 😔",
]


def get_user_data(chat_id, user_id):
    chat_stats = user_stats.setdefault(chat_id, {})
    if user_id not in chat_stats:
        chat_stats[user_id] = {"messages": 0, "title": "", "name": "", "real_name": ""}
    return chat_stats[user_id]


# ── سیستم سکه ─────────────────────────────────────────
STARTING_COINS = 10_000
CREATOR_COINS_DISPLAY = "∞"


def get_coins(user_id: int) -> int:
    """سکه‌های یه کاربر رو برمی‌گردونه. اگه قبلاً ثبت نشده، ۱۰۰۰۰ می‌ده."""
    if user_id == OWNER_ID:
        return 999_999_999  # بینهایت برای سازنده
    if user_id not in user_coins:
        user_coins[user_id] = STARTING_COINS
        save_data()
    return user_coins[user_id]


def add_coins(user_id: int, amount: int) -> int:
    """سکه اضافه یا کم می‌کنه و موجودی جدید رو برمی‌گردونه."""
    if user_id == OWNER_ID:
        return 999_999_999
    current = get_coins(user_id)
    user_coins[user_id] = max(0, current + amount)
    save_data()
    return user_coins[user_id]


def coins_display(user_id: int) -> str:
    if user_id == OWNER_ID:
        return CREATOR_COINS_DISPLAY
    return f"{get_coins(user_id):,}"


# ── اینونتوری/افکت‌های خریداری‌شده از فروشگاه ───────────
def get_inventory(user_id: int) -> dict:
    """دیکشنری اینونتوری یه کاربر رو می‌ده (اگه نبود، خالی می‌سازه)."""
    if user_id not in user_inventory:
        user_inventory[user_id] = {
            "vip_title": False,
            "insurance": 0,       # تعداد دفعات بیمه‌ی باخت باقی‌مونده
            "lucky_until": None,  # ISO datetime تا کِی شانس دوبل فعاله
            "pet": None,          # {"name": str, "level": int, "xp": int}
        }
    return user_inventory[user_id]


def has_lucky_boost(user_id: int) -> bool:
    """آیا الان شانس دوبل (۶۵٪ به‌جای ۵۰٪) فعاله؟"""
    inv = get_inventory(user_id)
    until = inv.get("lucky_until")
    if not until:
        return False
    try:
        if datetime.fromisoformat(until) > datetime.now():
            return True
    except ValueError:
        pass
    inv["lucky_until"] = None
    return False


def win_roll(user_id: int) -> bool:
    """به‌جای random.random() مستقیم تو بازی‌ها، از این استفاده می‌شه تا
    «شانس دوبل» (۵۰٪ → ۶۵٪) به‌صورت مرکزی روی همه‌ی بازی‌های شانسی اعمال شه."""
    chance = 0.65 if has_lucky_boost(user_id) else 0.50
    return random.random() < chance


def consume_insurance_if_any(user_id: int, lost_amount: int) -> int:
    """اگه کاربر بیمه‌ی باخت داشته باشه، یه‌دونه مصرفش می‌کنه و نصف باخت رو برمی‌گردونه.
    مقدار سکه‌ای که برگردونده شده رو برمی‌گردونه (۰ اگه بیمه نداشت)."""
    inv = get_inventory(user_id)
    if inv.get("insurance", 0) > 0 and lost_amount > 0:
        inv["insurance"] -= 1
        refund = lost_amount // 2
        add_coins(user_id, refund)
        save_data()
        return refund
    return 0


# ── سیستم پت (فقط نمایشی/سرگرمی: با هر برد تو بازی‌ها +xp می‌گیره) ────
# هر مرحله: (آستانه‌ی xp برای رسیدن به این سطح، اسم نمایشی تو این سطح)
PET_STAGES = [
    (0,    "جوجه‌اردک 🐤"),
    (50,   "اردک نوجوون 🦆"),
    (150,  "اردک قوی 🦆💪"),
    (350,  "غاز جنگجو 🪿⚔️"),
    (700,  "عقاب طلایی 🦅"),
    (1500, "ققنوس افسانه‌ای 🔥🐦"),
]
PET_XP_PER_WIN = 10

# ── انواع حیوانات قابل‌خرید ────────────────────────────────────────
# key: شناسه‌ی داخلی | emoji: آیکون | names: اسم‌های قابل‌قبول برای خرید | price: قیمت
PET_TYPES = [
    # ارزان‌ترین‌ها — ۳۰,۰۰۰ سکه
    {"key": "chicken",  "emoji": "🐔", "name": "مرغ و خروس",  "names": ["مرغ", "خروس", "مرغ و خروس"],  "price": 30_000},
    {"key": "chick",    "emoji": "🐥", "name": "جوجه",         "names": ["جوجه"],                        "price": 30_000},
    {"key": "donkey",   "emoji": "🫏", "name": "الاغ",         "names": ["الاغ", "خر"],                  "price": 30_000},
    # خرگوش — ۵۰,۰۰۰ سکه
    {"key": "rabbit",   "emoji": "🐰", "name": "خرگوش",        "names": ["خرگوش"],                       "price": 50_000},
    # سگ و گربه — ۱۰۰,۰۰۰ سکه
    {"key": "dog",      "emoji": "🐶", "name": "سگ",           "names": ["سگ"],                          "price": 100_000},
    {"key": "cat",      "emoji": "🐱", "name": "گربه",         "names": ["گربه", "پیشی"],                "price": 100_000},
    # اسب، گاو، گوسفند — ۲۰۰,۰۰۰ سکه
    {"key": "horse",    "emoji": "🐴", "name": "اسب",          "names": ["اسب"],                         "price": 200_000},
    {"key": "cow",      "emoji": "🐄", "name": "گاو",          "names": ["گاو"],                         "price": 200_000},
    {"key": "sheep",    "emoji": "🐑", "name": "گوسفند",       "names": ["گوسفند", "بره"],               "price": 200_000},
    # اسب تک‌شاخ — ۱,۰۰۰,۰۰۰ سکه
    {"key": "unicorn",  "emoji": "🦄", "name": "اسب تک‌شاخ",  "names": ["اسب تک شاخ", "اسب تک‌شاخ", "تک شاخ", "یونیکورن"], "price": 1_000_000},
    # اژدها — ۱۰۰,۰۰۰,۰۰۰ سکه
    {"key": "dragon",   "emoji": "🐉", "name": "اژدها",        "names": ["اژدها", "اژدهای"],             "price": 100_000_000},
]
PET_TYPES_BY_KEY = {p["key"]: p for p in PET_TYPES}


def find_pet_type(query: str) -> dict | None:
    """اسم نوشته‌شده توسط کاربر رو به یکی از انواع پت وصل می‌کنه."""
    q = query.strip().lower()
    for pt in PET_TYPES:
        for n in pt["names"]:
            if q == n.lower():
                return pt
    # fuzzy match روی اسم اصلی
    all_names = [pt["name"] for pt in PET_TYPES]
    matches = difflib.get_close_matches(query, all_names, n=1, cutoff=0.6)
    if matches:
        return next(pt for pt in PET_TYPES if pt["name"] == matches[0])
    return None


def pet_level_for_xp(xp: int) -> int:
    """شماره‌ی سطح (۱-پایه) متناظر با مقدار xp فعلی."""
    level = 1
    for i, (threshold, _name) in enumerate(PET_STAGES, start=1):
        if xp >= threshold:
            level = i
    return level


def pet_name_for_level(level: int) -> str:
    idx = max(0, min(level, len(PET_STAGES)) - 1)
    return PET_STAGES[idx][1]


def pet_next_threshold(level: int):
    """آستانه‌ی xp برای رسیدن به سطح بعدی؛ None اگه پت به آخرین سطح رسیده باشه."""
    if level >= len(PET_STAGES):
        return None
    return PET_STAGES[level][0]  # PET_STAGES ایندکس صفر-پایه‌ست، level بعدی دقیقاً همون ایندکسه


def add_pet_xp(user_id: int, amount: int = PET_XP_PER_WIN):
    """وقتی کاربر تو یه بازی می‌بره صدا زده می‌شه. اگه پت داشته باشه xp می‌گیره
    و اگه به آستانه‌ی سطح بعدی برسه، خودکار ارتقا پیدا می‌کنه.
    خروجی: None اگه پت نداره یا ارتقا نگرفته؛ وگرنه (new_level, new_name) اگه تازه ارتقا گرفته."""
    inv = get_inventory(user_id)
    pet = inv.get("pet")
    if not pet:
        return None
    pet["xp"] = pet.get("xp", 0) + amount
    old_level = pet.get("level", 1)
    new_level = pet_level_for_xp(pet["xp"])
    if new_level > old_level:
        pet["level"] = new_level
        pet["name"] = pet_name_for_level(new_level)
        save_data()
        return (new_level, pet["name"])
    save_data()
    return None


def build_pet_progress_text(pet: dict) -> str:
    """متن نوار پیشرفت پت تا سطح بعدی."""
    level = pet.get("level", 1)
    xp = pet.get("xp", 0)
    next_threshold = pet_next_threshold(level)
    if next_threshold is None:
        return f"سطح: <b>{level}</b> (حداکثر سطح! 🏆)\nXP: <b>{xp:,}</b>"
    current_threshold = PET_STAGES[level - 1][0]
    span = next_threshold - current_threshold
    progress = xp - current_threshold
    filled = min(10, max(0, round((progress / span) * 10))) if span > 0 else 10
    bar = "🟩" * filled + "⬜" * (10 - filled)
    return (
        f"سطح: <b>{level}</b>\n"
        f"XP: <b>{xp:,}</b> / <b>{next_threshold:,}</b>\n"
        f"{bar}"
    )


def pet_win_suffix(user_id: int) -> str:
    """بعد از یه برد صدا زده می‌شه: به پت xp می‌ده و اگه ارتقا گرفت، یه خط تبریک برمی‌گردونه (وگرنه رشته‌ی خالی)."""
    leveled_up = add_pet_xp(user_id)
    if leveled_up:
        new_level, new_name = leveled_up
        return f"\n🐾 پتت ارتقا گرفت! سطح <b>{new_level}</b> — {new_name}"
    return ""


def parse_bet(text: str, user_id: int) -> tuple[int | None, str | None]:
    """مقدار شرط‌بندی رو از متن می‌خونه و اعتبارسنجی می‌کنه."""
    parts = text.strip().split()
    if len(parts) < 2:
        return None, "❌ مقدار سکه رو بنویس.\nمثال: <code>سنگ ۱۰۰۰</code>"
    raw = fa_to_en_digits(parts[-1])
    if not raw.isdigit():
        return None, "❌ مقدار سکه باید عدد باشه."
    bet = int(raw)
    if bet <= 0:
        return None, "❌ مقدار سکه باید بیشتر از صفر باشه."
    if user_id != OWNER_ID and get_coins(user_id) < bet:
        return None, f"❌ سکه‌ات کافی نیست! موجودی: <b>{get_coins(user_id):,}</b> 🪙"
    return bet, None


# ── بازی سنگ/کاغذ/قیچی ───────────────────────────────
RPS_CHOICES = {"سنگ": "🪨", "کاغذ": "📄", "قیچی": "✂️"}
RPS_WINS = {"سنگ": "قیچی", "قیچی": "کاغذ", "کاغذ": "سنگ"}

async def game_rps(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """سنگ/کاغذ/قیچی [مقدار سکه]"""
    if not is_command_enabled(update.effective_chat.id, "سرگرمی"):
        await reply_command_disabled(update, "سرگرمی")
        return
    user = update.effective_user
    text = update.message.text.strip()
    parts = text.split()

    # تشخیص انتخاب کاربر
    choice = None
    for c in RPS_CHOICES:
        if parts[0] == c:
            choice = c
            break
    if not choice:
        await update.message.reply_text("❌ بنویس: <code>سنگ ۱۰۰۰</code> یا <code>کاغذ ۵۰۰</code> یا <code>قیچی ۲۰۰</code>", parse_mode="HTML")
        return

    bet, err = parse_bet(text, user.id)
    if err:
        await update.message.reply_text(err, parse_mode="HTML")
        return

    # حالتی که کاربر می‌بره (انتخابی که چوب‌خط می‌خوره)
    user_beats = next(k for k, v in RPS_WINS.items() if v == choice)
    if win_roll(user.id):
        bot_choice = user_beats  # کاربر می‌بره
    else:
        # یا مساوی میشه یا کاربر می‌بازه؛ بین این دو رندوم تصمیم می‌گیریم
        bot_choice = random.choice([choice, RPS_WINS[choice]])
    user_emoji = RPS_CHOICES[choice]
    bot_emoji = RPS_CHOICES[bot_choice]

    refund_text = ""
    pet_text = ""
    if choice == bot_choice:
        result_text = "🤝 <b>مساوی!</b> سکه‌ات برگشت."
        delta = 0
    elif RPS_WINS[choice] == bot_choice:
        result_text = f"🎉 <b>بردی!</b> +{bet:,} سکه 🪙"
        delta = bet
        pet_text = pet_win_suffix(user.id)
    else:
        result_text = f"😢 <b>باختی!</b> -{bet:,} سکه 🪙"
        delta = -bet
        refund = consume_insurance_if_any(user.id, bet)
        if refund:
            refund_text = f"\n🛡️ بیمه‌ی باختت فعال شد، +{refund:,} سکه برگشت!"

    new_bal = add_coins(user.id, delta)
    bal_text = "∞" if user.id == OWNER_ID else f"{new_bal:,}"

    await update.message.reply_text(
        f"تو: {user_emoji} <b>{choice}</b>  |  دیس: {bot_emoji} <b>{bot_choice}</b>\n\n"
        f"{result_text}{refund_text}{pet_text}\n"
        f"💰 موجودی: <b>{bal_text}</b> 🪙",
        parse_mode="HTML"
    )


# ── بازی زوج/فرد ─────────────────────────────────────
async def game_even_odd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """زوج [مقدار] یا فرد [مقدار] — تاس ۱ تا ۶"""
    if not is_command_enabled(update.effective_chat.id, "سرگرمی"):
        await reply_command_disabled(update, "سرگرمی")
        return
    user = update.effective_user
    text = update.message.text.strip()
    parts = text.split()
    guess_word = parts[0]  # «زوج» یا «فرد»
    is_even_guess = guess_word == "زوج"

    bet, err = parse_bet(text, user.id)
    if err:
        await update.message.reply_text(err, parse_mode="HTML")
        return

    user_wins = win_roll(user.id)
    is_even_roll = is_even_guess if user_wins else (not is_even_guess)
    # یه عدد تاس واقعی که با نتیجه‌ی بالا سازگاره انتخاب می‌کنیم
    pool = [1, 2, 3, 4, 5, 6]
    roll = random.choice([r for r in pool if (r % 2 == 0) == is_even_roll])
    roll_emoji = ["", "1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣"][roll]

    refund_text = ""
    pet_text = ""
    if is_even_guess == is_even_roll:
        result_text = f"🎉 <b>بردی!</b> +{bet:,} سکه 🪙"
        delta = bet
        pet_text = pet_win_suffix(user.id)
    else:
        result_text = f"😢 <b>باختی!</b> -{bet:,} سکه 🪙"
        delta = -bet
        refund = consume_insurance_if_any(user.id, bet)
        if refund:
            refund_text = f"\n🛡️ بیمه‌ی باختت فعال شد، +{refund:,} سکه برگشت!"

    new_bal = add_coins(user.id, delta)
    bal_text = "∞" if user.id == OWNER_ID else f"{new_bal:,}"
    roll_type = "زوج" if is_even_roll else "فرد"

    await update.message.reply_text(
        f"🎲 تاس: {roll_emoji} <b>{roll}</b> ({roll_type})\n"
        f"حدس تو: <b>{guess_word}</b>\n\n"
        f"{result_text}{refund_text}{pet_text}\n"
        f"💰 موجودی: <b>{bal_text}</b> 🪙",
        parse_mode="HTML"
    )


# ── بازی حدس کلمه ─────────────────────────────────────
WORD_LIST = [
    "خانه", "کتاب", "درخت", "آفتاب", "دوست", "مدرسه", "ماشین", "شهر", "دریا",
    "کوه", "باران", "برگ", "پرنده", "ستاره", "آسمان", "گل", "میوه", "سیب",
    "پنجره", "صندلی", "میز", "نقشه", "رنگ", "موسیقی", "فیلم", "کمک", "شادی",
    "محبت", "انرژی", "روشنایی", "تاریکی", "صبح", "شب", "ماه", "خورشید",
]

def shuffle_word(word: str) -> str:
    chars = list(word)
    random.shuffle(chars)
    while "".join(chars) == word and len(word) > 1:
        random.shuffle(chars)
    return "".join(chars)

async def game_word(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """کلمه [مقدار] — حدس کلمه‌ی بهم‌ریخته در ۱۰ ثانیه"""
    user = update.effective_user
    chat_id = update.effective_chat.id
    text = update.message.text.strip()

    if not is_command_enabled(chat_id, "سرگرمی"):
        await reply_command_disabled(update, "سرگرمی")
        return

    if chat_id in active_word_games:
        await update.message.reply_text("⚠️ یه بازی کلمه الان داره اجرا می‌شه! صبر کن تموم بشه.")
        return

    bet, err = parse_bet(text, user.id)
    if err:
        await update.message.reply_text(err, parse_mode="HTML")
        return

    word = random.choice(WORD_LIST)
    shuffled = shuffle_word(word)

    active_word_games[chat_id] = {
        "word": word,
        "shuffled": shuffled,
        "bet": bet,
        "user_id": user.id,
        "task": None,
    }

    await update.message.reply_text(
        f"🔤 <b>حدس کلمه</b> — شرط: <b>{bet:,}</b> 🪙\n\n"
        f"کلمه‌ی بهم‌ریخته: <b>{shuffled}</b>\n\n"
        f"⏱ ۱۰ ثانیه فرصت داری بنویسی!",
        parse_mode="HTML"
    )

    async def timeout_word():
        await asyncio.sleep(10)
        if chat_id in active_word_games and active_word_games[chat_id]["word"] == word:
            game = active_word_games.pop(chat_id)
            loser_id = game["user_id"]
            new_bal = add_coins(loser_id, -game["bet"])
            refund = consume_insurance_if_any(loser_id, game["bet"])
            if refund:
                new_bal = add_coins(loser_id, 0)  # موجودی به‌روز بعد از رفاند رو می‌گیریم
            bal_text = "∞" if loser_id == OWNER_ID else f"{new_bal:,}"
            refund_text = f"\n🛡️ بیمه‌ی باختت فعال شد، +{refund:,} سکه برگشت!" if refund else ""
            try:
                await context.bot.send_message(
                    chat_id,
                    f"⏰ <b>وقت تموم شد!</b>\nکلمه درست: <b>{word}</b>\n"
                    f"😢 -{game['bet']:,} سکه 🪙{refund_text}\n💰 موجودی: <b>{bal_text}</b>",
                    parse_mode="HTML"
                )
            except Exception:
                pass

    task = asyncio.get_running_loop().create_task(timeout_word())
    active_word_games[chat_id]["task"] = task


async def check_word_guess(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """بررسی می‌کنه پیام ورودی جواب بازی کلمه هست یا نه."""
    chat_id = update.effective_chat.id
    if chat_id not in active_word_games:
        return

    game = active_word_games[chat_id]
    guess = (update.message.text or "").strip()

    if guess == game["word"]:
        # برنده!
        if game["task"]:
            game["task"].cancel()
        active_word_games.pop(chat_id)
        winner = update.effective_user
        new_bal = add_coins(winner.id, game["bet"])
        bal_text = "∞" if winner.id == OWNER_ID else f"{new_bal:,}"
        safe_name = html.escape(winner.first_name)
        pet_text = pet_win_suffix(winner.id)
        await update.message.reply_text(
            f"🎉 <b>{safe_name}</b> بُرد!\n"
            f"کلمه: <b>{game['word']}</b> ✅\n"
            f"+{game['bet']:,} سکه 🪙{pet_text}\n💰 موجودی: <b>{bal_text}</b>",
            parse_mode="HTML"
        )


# ── بازی سوال سخت (مسابقه‌ی عمومی) ───────────────────
# هر آیتم: (سوال, [لیست جواب‌های قابل‌قبول])
TRIVIA_QUESTIONS = [
    ("بزرگ‌ترین سیاره‌ی منظومه شمسی چیه؟", ["مشتری", "جوپیتر"]),
    ("پایتخت فرانسه کجاست؟", ["پاریس"]),
    ("سریع‌ترین حیوان خشکی دنیا کدومه؟", ["یوزپلنگ", "چیتا"]),
    ("آب از چند درجه‌ی سانتی‌گراد یخ می‌زنه؟", ["صفر", "0"]),
    ("بزرگ‌ترین اقیانوس دنیا کدومه؟", ["اقیانوس آرام", "آرام", "پاسیفیک"]),
    ("نویسنده‌ی شاهنامه کیه؟", ["فردوسی"]),
    ("بلندترین کوه دنیا چیه؟", ["اورست", "اورست"]),
    ("نماد شیمیایی طلا چیه؟", ["au", "Au"]),
    ("چند تا قاره تو دنیا داریم؟", ["7", "هفت"]),
    ("پایتخت ژاپن کجاست؟", ["توکیو"]),
    ("بزرگ‌ترین کشور دنیا از نظر مساحت کدومه؟", ["روسیه"]),
    ("اولین فلز کشف‌شده توسط بشر چیه؟", ["مس"]),
    ("قلب انسان چند حفره (اتاقک) داره؟", ["4", "چهار"]),
    ("نزدیک‌ترین سیاره به خورشید کدومه؟", ["تیر", "عطارد"]),
    ("بزرگ‌ترین صحرای دنیا (به جز قطب‌ها) کدومه؟", ["صحرا", "صحرای آفریقا", "صحرای بزرگ"]),
    ("نماد شیمیایی اکسیژن چیه؟", ["o", "O"]),
    ("ایران در قاره‌ی کدومه؟", ["آسیا"]),
    ("نویسنده‌ی بوف کور کیه؟", ["صادق هدایت"]),
    ("ماه چند روزه یک دور به گرد زمین می‌چرخه؟", ["27", "28", "29"]),
    ("بزرگ‌ترین عضو بدن انسان چیه؟", ["پوست"]),
]


async def trivia_question(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """سوال_سخت [مقدار سکه] — یه سوال عمومی می‌پرسه، اولین جواب درست تو گروه می‌بره."""
    user = update.effective_user
    chat_id = update.effective_chat.id
    text = update.message.text.strip()

    if not is_command_enabled(chat_id, "سرگرمی"):
        await reply_command_disabled(update, "سرگرمی")
        return

    if chat_id in active_trivia_games:
        await update.message.reply_text("⚠️ یه سوال سخت الان داره اجرا می‌شه! صبر کن تموم بشه.")
        return

    bet, err = parse_bet(text, user.id)
    if err:
        await update.message.reply_text(err, parse_mode="HTML")
        return

    question, answers = random.choice(TRIVIA_QUESTIONS)

    active_trivia_games[chat_id] = {
        "question": question,
        "answers": answers,
        "bet": bet,
        "user_id": user.id,
        "task": None,
    }

    await update.message.reply_text(
        f"🧠 <b>سوال سخت!</b> — شرط: <b>{bet:,}</b> 🪙\n\n"
        f"❓ {question}\n\n"
        "هر کسی تو گروه می‌تونه جواب بده 👇\n"
        "⏱ ۲۰ ثانیه فرصت هست!",
        parse_mode="HTML"
    )

    async def timeout_trivia():
        await asyncio.sleep(20)
        if chat_id in active_trivia_games and active_trivia_games[chat_id]["question"] == question:
            game = active_trivia_games.pop(chat_id)
            loser_id = game["user_id"]
            new_bal = add_coins(loser_id, -game["bet"])
            refund = consume_insurance_if_any(loser_id, game["bet"])
            if refund:
                new_bal = add_coins(loser_id, 0)
            bal_text = "∞" if loser_id == OWNER_ID else f"{new_bal:,}"
            refund_text = f"\n🛡️ بیمه‌ی باختت فعال شد، +{refund:,} سکه برگشت!" if refund else ""
            correct = game["answers"][0]
            try:
                await context.bot.send_message(
                    chat_id,
                    f"⏰ <b>وقت تموم شد!</b>\nجواب درست: <b>{correct}</b>\n"
                    f"😢 -{game['bet']:,} سکه 🪙 (از {loser_id}){refund_text}\n💰 موجودی: <b>{bal_text}</b>",
                    parse_mode="HTML"
                )
            except Exception:
                pass

    task = asyncio.get_running_loop().create_task(timeout_trivia())
    active_trivia_games[chat_id]["task"] = task


def is_close_answer(guess: str, valid_answers: list, threshold: float = 0.75) -> bool:
    """جواب رو هم به‌صورت دقیق و هم تقریبی (با اشتباه تایپی کوچیک) قبول می‌کنه."""
    guess = guess.strip().lower()
    if not guess:
        return False
    for ans in valid_answers:
        ans = ans.strip().lower()
        if not ans:
            continue
        if guess == ans:
            return True
        # برای جواب‌های کوتاه (مثل اعداد یا حروف تنها) فقط مطابقت دقیق قبوله
        # وگرنه چیزای کوتاه به‌اشتباه «نزدیک» در نظر گرفته می‌شن
        if len(ans) <= 2:
            continue
        ratio = difflib.SequenceMatcher(None, guess, ans).ratio()
        if ratio >= threshold:
            return True
    return False


async def check_trivia_answer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """بررسی می‌کنه پیام ورودی جواب سوال سخت هست یا نه (هرکسی تو گروه می‌تونه جواب بده).
    جواب‌های نزدیک (با اشتباه تایپی کوچیک) هم قابل قبولن."""
    chat_id = update.effective_chat.id
    if chat_id not in active_trivia_games:
        return

    game = active_trivia_games[chat_id]
    guess = (update.message.text or "").strip()

    if is_close_answer(guess, game["answers"]):
        if game["task"]:
            game["task"].cancel()
        active_trivia_games.pop(chat_id)
        winner = update.effective_user
        new_bal = add_coins(winner.id, game["bet"])
        bal_text = "∞" if winner.id == OWNER_ID else f"{new_bal:,}"
        safe_name = html.escape(winner.first_name)
        pet_text = pet_win_suffix(winner.id)
        await update.message.reply_text(
            f"🎉 <b>{safe_name}</b> درست جواب داد!\n"
            f"جواب: <b>{game['answers'][0]}</b> ✅\n"
            f"+{game['bet']:,} سکه 🪙{pet_text}\n💰 موجودی: <b>{bal_text}</b>",
            parse_mode="HTML"
        )


# ── نمایش سکه (دستور «سکه») ──────────────────────────
def build_coins_text(user) -> str:
    bal = coins_display(user.id)
    safe_name = html.escape(user.first_name)
    pet_line = ""
    inv = get_inventory(user.id)
    if inv.get("pet"):
        p = inv["pet"]
        pet_line = f"\n{p.get('emoji','🐾')} {p.get('display_name', p['name'])} · سطح {p['level']}"
    return f"💰 <b>{safe_name}</b>\nموجودی سکه: <b>{bal}</b> 🪙{pet_line}"


def build_coins_keyboard(user_id: int) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("🔄 تازه‌سازی", callback_data="coins_refresh"),
            InlineKeyboardButton("🛍️ فروشگاه", callback_data="coins_goto_shop"),
        ],
        [InlineKeyboardButton("🎒 کیف", callback_data="coins_goto_inventory")],
    ]
    if get_inventory(user_id).get("pet"):
        rows.append([InlineKeyboardButton("🐾 وضعیت پت", callback_data="coins_goto_pet")])
    return InlineKeyboardMarkup(rows)


async def show_coins(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    await update.message.reply_text(
        build_coins_text(user),
        parse_mode="HTML",
        reply_markup=build_coins_keyboard(user.id),
    )


async def coins_refresh_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دکمه‌ی شیشه‌ای «تازه‌سازی» روی پیام موجودی سکه."""
    query = update.callback_query
    user = query.from_user
    new_text = build_coins_text(user)
    try:
        await query.edit_message_text(
            new_text, parse_mode="HTML", reply_markup=build_coins_keyboard(user.id)
        )
        await query.answer("به‌روزرسانی شد ✅")
    except BadRequest:
        # متن تغییری نکرده، فقط یه پاسخ کوچیک بده تا دکمه لودینگ نمونه
        await query.answer("موجودی تغییری نکرده 🙂")


async def coins_goto_shop_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دکمه‌ی شیشه‌ای «فروشگاه» روی پیام موجودی سکه."""
    query = update.callback_query
    await query.answer()
    await shop_display(update, context, override_message=query.message)


async def coins_goto_pet_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دکمه‌ی شیشه‌ای «وضعیت پت» روی پیام موجودی سکه."""
    query = update.callback_query
    await query.answer()
    await pet_status(update, context, override_message=query.message)


async def coins_goto_inventory_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دکمه‌ی شیشه‌ای «کیف» روی پیام موجودی سکه."""
    query = update.callback_query
    await query.answer()
    await show_inventory(update, context, override_message=query.message)


# ── فروشگاه (دستور «فروشگاه» / «فروشگا») ─────────────
SHOP_ITEMS = [
    {"key": "vip_title",    "emoji": "👑", "name": "لقب VIP",          "price":  50_000, "desc": "یه لقب طلایی ویژه که فقط با خریدنش به دستت می‌رسه"},
    {"key": "insurance",    "emoji": "🛡️", "name": "بیمه‌ی باخت",     "price":  20_000, "desc": "دفعه‌ی بعد اگه تو بازی‌ها باختی، نصف سکه‌ت برمی‌گرده"},
    {"key": "lucky",        "emoji": "🍀", "name": "شانس دوبل",        "price":  30_000, "desc": "یه ساعت شانس بردت تو بازی‌ها بالاتر می‌ره"},
    {"key": "mute_breaker", "emoji": "🔓", "name": "سکوت‌شکن",         "price":  75_000, "desc": "خودتو از سکوت در بیار، بدون اینکه نیاز به ادمین باشه"},
    {"key": "lucky_box",    "emoji": "🎁", "name": "پاکت کارت شانسی", "price":  15_000, "desc": "یه پاکت بخر، شانسی یه جایزه‌ی کمیاب گیرت میاد"},
]
SHOP_ITEMS_BY_KEY = {item["key"]: item for item in SHOP_ITEMS}


def find_shop_item(name: str):
    """اسم نوشته‌شده توسط کاربر رو با fuzzy match به یکی از آیتم‌های فروشگاه وصل می‌کنه."""
    name = name.strip()
    for item in SHOP_ITEMS:
        if item["name"] == name:
            return item
    matches = difflib.get_close_matches(name, [i["name"] for i in SHOP_ITEMS], n=1, cutoff=0.6)
    if matches:
        return next(i for i in SHOP_ITEMS if i["name"] == matches[0])
    return None


async def shop_display(update: Update, context: ContextTypes.DEFAULT_TYPE, override_message=None):
    """فروشگاه / فروشگا — کاتالوگ آیتم‌های قابل‌خرید با سکه به‌همراه راهنمای کامل خرید و استفاده.
    override_message: وقتی از دکمه‌ی شیشه‌ای صدا زده می‌شه (مثلاً از پیام موجودی سکه)،
    پیام مرجع برای reply اینجا داده می‌شه چون callback_query پیام «خودش» رو نداره."""
    divider = "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄"
    lines = [
        "🛍️✨ <b>فروشگاه دیس</b> ✨🛍️",
        divider,
        "با سکه‌هایی که جمع کردی، می‌تونی این آیتم‌های باحال رو بخری 👇",
        "",
        "🔧 <b>آیتم‌های ویژه</b>",
    ]
    for item in SHOP_ITEMS:
        lines.append(
            f"{item['emoji']} <b>{item['name']}</b>\n"
            f"   💸 قیمت: <b>{item['price']:,}</b> 🪙\n"
            f"   📝 {item['desc']}\n"
        )
    lines.append(divider)
    pet_locked = is_pet_locked(update.effective_chat.id)
    if not pet_locked:
        lines.append("🐾 <b>حیوانات خونگی</b> (هر کدوم سطح و XP جداگانه دارن)")
        lines.append("")
        # گروه‌بندی بر اساس قیمت
        price_groups = {}
        for pt in PET_TYPES:
            price_groups.setdefault(pt["price"], []).append(pt)
        for price in sorted(price_groups.keys()):
            pets = price_groups[price]
            pet_str = "  ·  ".join(f"{p['emoji']} {p['name']}" for p in pets)
            lines.append(f"{pet_str}\n   💸 <b>{price:,}</b> 🪙\n")
        lines.append(divider)
    lines.append("📖 <b>راهنمای خرید</b>")
    guide_lines = [
        "۱️⃣ موجودیتو ببین: بنویس <b>سکه</b>\n"
        "۲️⃣ برای آیتم ویژه: <code>خرید شانس دوبل</code>\n"
    ]
    if pet_locked:
        guide_lines.append("🚫 بخش حیوان‌خونه/پت تو این گروه غیرفعاله.")
    else:
        guide_lines.append(
            "۳️⃣ برای حیوان: <code>خرید سگ</code> یا <code>خرید اژدها</code>\n"
            "۴️⃣ هر کاربر فقط یه حیوان می‌تونه داشته باشه\n"
            "۵️⃣ با بردن تو بازی‌ها، حیوانت XP می‌گیره و بزرگ میشه! 🐾"
        )
    lines.append("".join(guide_lines))
    lines.append(divider)
    lines.append("✅ خرید الان فعاله! هر آیتم همین که خریدی فعال می‌شه.")

    target_message = override_message or update.message
    await target_message.reply_text("\n".join(lines), parse_mode="HTML")


async def buy_item(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """خرید [اسم آیتم] — آیتم رو می‌خره و بلافاصله اثرش رو فعال می‌کنه."""
    user = update.effective_user
    args = get_args_from_text(update)
    if not args:
        await update.message.reply_text(
            "❌ اسم آیتم رو هم بنویس.\nمثال: <code>خرید شانس دوبل</code>\n"
            "برای دیدن لیست آیتم‌ها بنویس: <b>فروشگاه</b>",
            parse_mode="HTML",
        )
        return

    item_name = " ".join(args)

    # اول چک کن آیا اسم یه حیوانه
    pet_type = find_pet_type(item_name)
    if pet_type:
        if is_pet_locked(update.effective_chat.id):
            await update.message.reply_text(
                "🚫 تو این گروه (تم پسرونه) بخش حیوان‌خونه/پت غیرفعاله!"
            )
            return
        inv = get_inventory(user.id)
        price = pet_type["price"]
        balance = get_coins(user.id)
        if user.id != OWNER_ID and balance < price:
            await update.message.reply_text(
                f"❌ سکه‌ات کافی نیست!\n"
                f"💸 قیمت {pet_type['emoji']} <b>{pet_type['name']}</b>: <b>{price:,}</b> 🪙\n"
                f"💰 موجودی تو: <b>{coins_display(user.id)}</b> 🪙",
                parse_mode="HTML",
            )
            return
        if inv.get("pet"):
            existing = inv["pet"]
            ename = existing.get("display_name", existing.get("name", ""))
            await update.message.reply_text(
                f"⚠️ تو از قبل یه حیوان داری: {existing.get('emoji','')} <b>{ename}</b> (سطح {existing.get('level',1)}).\n"
                f"هر کاربر فقط یه حیوان می‌تونه داشته باشه. برای دیدن وضعیتش بنویس <b>پت</b>.",
                parse_mode="HTML",
            )
            return
        # خرید حیوان
        if user.id != OWNER_ID:
            add_coins(user.id, -price)
        inv["pet"] = {
            "key": pet_type["key"],
            "emoji": pet_type["emoji"],
            "display_name": pet_type["name"],
            "name": PET_STAGES[0][1],
            "level": 1,
            "xp": 0,
        }
        save_data()
        bal_text = coins_display(user.id)
        await update.message.reply_text(
            f"✅ {pet_type['emoji']} <b>{pet_type['name']}</b> خریدی!\n"
            f"حیوانت الان سطح ۱ هست: «{PET_STAGES[0][1]}»\n"
            f"با بردن تو بازی‌ها +{PET_XP_PER_WIN} XP می‌گیره و بزرگ می‌شه! 🐾\n"
            f"وضعیتش رو با دستور <b>پت</b> ببین.\n\n"
            f"💰 موجودی جدید: <b>{bal_text}</b> 🪙",
            parse_mode="HTML",
        )
        return

    item = find_shop_item(item_name)
    if not item:
        await update.message.reply_text(
            f"❌ آیتمی به اسم «{html.escape(item_name)}» تو فروشگاه نیست.\n"
            "برای دیدن لیست آیتم‌ها بنویس: <b>فروشگاه</b>",
            parse_mode="HTML",
        )
        return

    price = item["price"]
    balance = get_coins(user.id)
    if user.id != OWNER_ID and balance < price:
        await update.message.reply_text(
            f"❌ سکه‌ات کافی نیست!\n"
            f"💸 قیمت {item['emoji']} <b>{item['name']}</b>: <b>{price:,}</b> 🪙\n"
            f"💰 موجودی تو: <b>{coins_display(user.id)}</b> 🪙",
            parse_mode="HTML",
        )
        return

    inv = get_inventory(user.id)
    key = item["key"]
    chat_id = update.effective_chat.id

    # ── اعمال اثر هر آیتم ──
    if key == "vip_title":
        if inv.get("vip_title"):
            await update.message.reply_text("⚠️ تو از قبل لقب VIP داری، نیازی به خرید دوباره نیست.")
            return
        inv["vip_title"] = True
        data = get_user_data(chat_id, user.id)
        data["title"] = f"👑 {data.get('title') or user.first_name}"
        extra_msg = f"لقبت الان شد: «{data['title']}» — برای دیدنش بنویس <b>لیست_رتبه</b> یا تو پروفایلت چک کن."

    elif key == "insurance":
        inv["insurance"] = inv.get("insurance", 0) + 1
        extra_msg = f"بیمه‌ی فعالت الان: <b>{inv['insurance']}</b> دفعه. دفعه‌ی بعد که تو بازی باختی، خودکار نصف سکه‌ت برمی‌گرده."

    elif key == "lucky":
        now = datetime.now()
        current_until = None
        if inv.get("lucky_until"):
            try:
                current_until = datetime.fromisoformat(inv["lucky_until"])
            except ValueError:
                current_until = None
        base = current_until if (current_until and current_until > now) else now
        new_until = base + timedelta(hours=1)
        inv["lucky_until"] = new_until.isoformat()
        extra_msg = "از همین الان تا یک ساعت دیگه، شانس بردت تو بازی‌های شرط‌بندی از ۵۰٪ رفت رو ۶۵٪! 🍀"

    elif key == "mute_breaker":
        chat_mutes = muted_users.get(chat_id, {})
        if user.id not in chat_mutes:
            await update.message.reply_text("⚠️ تو الان سکوت نیستی، نیازی به سکوت‌شکن نداری.")
            return
        ok = await safe_restrict_member(
            update, context, user,
            ChatPermissions(
                can_send_messages=True,
                can_send_photos=True,
                can_send_videos=True,
                can_send_other_messages=True,
            ),
        )
        if not ok:
            await update.message.reply_text("❌ نشد سکوتت برداشته بشه (شاید بات دسترسی کافی نداره).")
            return
        untrack_mute(chat_id, user.id)
        extra_msg = "سکوتت برداشته شد! 🔓"

    elif key == "lucky_box":
        prize_roll = random.random()
        if prize_roll < 0.05:
            # جایزه‌ی کمیاب: لقب VIP یا یه حیوان تصادفی ارزون مجانی
            if not inv.get("vip_title"):
                inv["vip_title"] = True
                data = get_user_data(chat_id, user.id)
                data["title"] = f"👑 {data.get('title') or user.first_name}"
                extra_msg = "🌟 جایزه‌ی کمیاب بردی: <b>👑 لقب VIP</b> رایگان!"
            elif not inv.get("pet"):
                # یه حیوان ارزون تصادفی هدیه بده
                cheap_pets = [p for p in PET_TYPES if p["price"] <= 30_000]
                won_pet = random.choice(cheap_pets)
                inv["pet"] = {"key": won_pet["key"], "emoji": won_pet["emoji"],
                              "display_name": won_pet["name"], "name": PET_STAGES[0][1],
                              "level": 1, "xp": 0}
                extra_msg = f"🌟 جایزه‌ی کمیاب بردی: <b>{won_pet['emoji']} {won_pet['name']}</b> رایگان!"
            else:
                bonus = random.randint(int(price * 2), price * 5)
                add_coins(user.id, bonus)
                extra_msg = f"🌟 جایزه‌ی کمیاب! +{bonus:,} سکه گرفتی."
        elif prize_roll < 0.35:
            bonus = random.randint(int(price * 1.5), price * 4)
            add_coins(user.id, bonus)
            extra_msg = f"🪙 یه پاکت پرسود! +{bonus:,} سکه گرفتی."
        else:
            bonus = random.randint(int(price * 0.2), int(price * 0.8))
            add_coins(user.id, bonus)
            extra_msg = f"🎉 +{bonus:,} سکه از پاکت گرفتی."

    else:
        await update.message.reply_text("❌ این آیتم فعلاً قابل‌خرید نیست.")
        return

    # کسر هزینه و ذخیره
    if user.id != OWNER_ID:
        add_coins(user.id, -price)
    save_data()
    bal_text = coins_display(user.id)

    await update.message.reply_text(
        f"✅ <b>{item['emoji']} {item['name']}</b> رو خریدی!\n"
        f"{extra_msg}\n\n"
        f"💰 موجودی جدید: <b>{bal_text}</b> 🪙",
        parse_mode="HTML",
    )


async def pet_status(update: Update, context: ContextTypes.DEFAULT_TYPE, override_message=None):
    """پت — وضعیت فعلی پت کاربر رو با نوار پیشرفت نشون می‌ده."""
    user = update.effective_user
    target_message = override_message or update.message
    if not is_command_enabled(update.effective_chat.id, "سرگرمی"):
        await target_message.reply_text(
            "⛔ بخش «سرگرمی» (بازی‌ها/پت) تو این گروه غیرفعال شده.\n"
            "یه مالک/ادمین‌ویژه/سازنده می‌تونه با نوشتن «فعال سرگرمی» دوباره روشنش کنه."
        )
        return
    if is_pet_locked(update.effective_chat.id):
        await target_message.reply_text("🚫 تو این گروه (تم پسرونه) بخش حیوان‌خونه/پت غیرفعاله!")
        return
    inv = get_inventory(user.id)
    pet = inv.get("pet")
    if not pet:
        await target_message.reply_text(
            "🐾 تو هنوز حیوانی نداری!\n"
            "برای دیدن حیوانات بنویس: <b>فروشگاه</b>\n"
            "مثال خرید: <code>خرید سگ</code> یا <code>خرید گربه</code>",
            parse_mode="HTML",
        )
        return

    safe_name = html.escape(user.first_name)
    progress = build_pet_progress_text(pet)
    pet_emoji = pet.get("emoji", "🐾")
    pet_display = pet.get("display_name", pet.get("name", ""))
    stage_name = pet.get("name", "")
    await target_message.reply_text(
        f"{pet_emoji} <b>حیوان {safe_name}</b>: {pet_display}\n"
        f"🌱 مرحله‌ی رشد: {stage_name}\n\n"
        f"{progress}\n\n"
        f"💡 با بردن تو بازی‌ها (سنگ/کاغذ/قیچی، زوج/فرد، کلمه، سوال_سخت) بزرگش کن!",
        parse_mode="HTML",
    )


async def delete_pet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """حذف پت — کاربر عادی فقط ۲ بار کل می‌تونه پت خودشو حذف کنه.
    سازنده (OWNER_ID) نامحدوده و با ریپلای می‌تونه پت هر کسی رو هم حذف کنه."""
    user = update.effective_user
    target = get_target_user(update)
    creator = is_creator(user.id)

    # سازنده با ریپلای: پت طرفِ ریپلای‌شده رو حذف می‌کنه (بدون محدودیت، بدون
    # دست‌زدن به شمارنده‌ی خودِ اون کاربر)
    if creator and target:
        target_inv = get_inventory(target.id)
        if not target_inv.get("pet"):
            await update.message.reply_text(f"❌ {target.first_name} اصلاً پتی نداره!")
            return
        target_inv["pet"] = None
        save_data()
        await update.message.reply_text(f"🗑️ پتِ {target.first_name} حذف شد. (سازنده — بدون محدودیت)")
        return

    inv = get_inventory(user.id)
    if not inv.get("pet"):
        await update.message.reply_text("❌ تو اصلاً پتی نداری که حذفش کنی!")
        return

    if not creator:
        used = inv.get("pet_delete_count", 0)
        if used >= 2:
            await update.message.reply_text(
                "⛔ تو فقط ۲ بار می‌تونی پتتو حذف کنی و سهمیه‌ت تموم شده!"
            )
            return
        inv["pet_delete_count"] = used + 1
        remaining = 2 - inv["pet_delete_count"]
        inv["pet"] = None
        save_data()
        await update.message.reply_text(
            f"🗑️ پتت حذف شد.\n"
            f"♻️ {remaining} بار دیگه می‌تونی این کارو بکنی."
        )
        return

    # سازنده، بدون ریپلای: پت خودش رو نامحدود حذف می‌کنه
    inv["pet"] = None
    save_data()
    await update.message.reply_text("🗑️ پتت حذف شد. (سازنده — بدون محدودیت)")


def format_remaining_time(until_iso: str) -> str:
    """فاصله‌ی زمانی تا یه ISO datetime رو به شکل «X دقیقه و Y ثانیه» نشون می‌ده."""
    try:
        until = datetime.fromisoformat(until_iso)
    except ValueError:
        return "نامشخص"
    remaining = until - datetime.now()
    total_seconds = max(0, int(remaining.total_seconds()))
    minutes, seconds = divmod(total_seconds, 60)
    if minutes > 0:
        return f"{minutes} دقیقه و {seconds} ثانیه"
    return f"{seconds} ثانیه"


async def show_inventory(update: Update, context: ContextTypes.DEFAULT_TYPE, override_message=None):
    """کیف — همه‌ی آیتم‌هایی که کاربر از فروشگاه خریده و وضعیت فعلی‌شون رو نشون می‌ده."""
    user = update.effective_user
    target_message = override_message or update.message
    inv = get_inventory(user.id)
    safe_name = html.escape(user.first_name)
    divider = "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄"

    has_anything = (
        inv.get("vip_title")
        or inv.get("insurance", 0) > 0
        or has_lucky_boost(user.id)
        or inv.get("pet")
    )

    if not has_anything:
        await target_message.reply_text(
            f"🎒 <b>کیف {safe_name}</b>\n{divider}\n"
            "هنوز هیچ آیتمی نداری!\n"
            "برای دیدن آیتم‌های فروشگاه بنویس: <b>فروشگاه</b>",
            parse_mode="HTML",
        )
        return

    lines = [f"🎒 <b>کیف {safe_name}</b>", divider]

    if inv.get("vip_title"):
        lines.append("👑 <b>لقب VIP</b> — فعال")

    insurance_count = inv.get("insurance", 0)
    if insurance_count > 0:
        lines.append(f"🛡️ <b>بیمه‌ی باخت</b> — {insurance_count} دفعه باقی‌مونده")

    if has_lucky_boost(user.id):
        remaining = format_remaining_time(inv["lucky_until"])
        lines.append(f"🍀 <b>شانس دوبل</b> — فعال (تا {remaining} دیگه)")

    pet = inv.get("pet")
    if pet:
        lines.append(f"{pet.get('emoji','🐾')} <b>{pet.get('display_name', pet['name'])}</b> — {pet['name']} (سطح {pet['level']}، {pet['xp']:,} XP)")

    lines.append(divider)
    lines.append("🛍️ برای خرید آیتم بیشتر بنویس: <b>فروشگاه</b>")

    await target_message.reply_text("\n".join(lines), parse_mode="HTML")


# ── هدیه‌ی سکه (دستور «گیفت سکه [عدد]» + ریپلای) ──────────
async def gift_coins(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """با ریپلای روی پیام یه کاربر و نوشتن «گیفت سکه [عدد]» می‌تونی از موجودی خودت
    به اون کاربر سکه هدیه بدی (واقعاً انتقاله، نه ساخت سکه‌ی جدید)."""
    sender = update.effective_user
    target = get_target_user(update)
    if not target:
        await update.message.reply_text("❌ روی پیام کاربر ریپلای بزن!\nمثال: گیفت سکه ۱۰۰۰۰۰")
        return

    text = fa_to_en_digits(update.message.text.strip())
    match = re.search(r"\d+", text)
    if not match:
        await update.message.reply_text("❌ مثال: گیفت سکه ۱۰۰۰۰۰")
        return

    amount = int(match.group())
    if amount <= 0:
        await update.message.reply_text("❌ عدد باید بیشتر از صفر باشه!")
        return

    if target.id == sender.id:
        await update.message.reply_text("❌ نمی‌تونی به خودت سکه هدیه بدی!")
        return

    if target.id == OWNER_ID:
        await update.message.reply_text("😄 سازنده که خودش بی‌نهایت سکه داره!")
        return

    if sender.id != OWNER_ID:
        sender_balance = get_coins(sender.id)
        if sender_balance < amount:
            await update.message.reply_text(
                f"❌ موجودی کافی نداری! موجودی فعلیت: {sender_balance:,} 🪙"
            )
            return
        add_coins(sender.id, -amount)

    new_balance = add_coins(target.id, amount)
    sender_balance_text = coins_display(sender.id)
    await update.message.reply_text(
        f"🎁 مقدار {amount:,} سکه به {target.first_name} انتقال یافت.\n"
        f"💰 موجودی جدید {target.first_name}: {new_balance:,} 🪙\n"
        f"👤 موجودی باقی‌مانده‌ی تو: {sender_balance_text} 🪙"
    )


async def remove_coins(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """با ریپلای روی پیام یه کاربر و نوشتن «حذف سکه [عدد]» می‌تونی از موجودی
    اون کاربر سکه کم کنی (نابود می‌شه، به کسی منتقل نمی‌شه).
    فقط سازنده، مالک گروه و ادمین ویژه اجازه‌ی این کار رو دارن."""
    actor = update.effective_user
    chat_id = update.effective_chat.id

    if not has_toggle_permission(chat_id, actor.id):
        await update.message.reply_text("❌ فقط سازنده، مالک گروه یا ادمین ویژه می‌تونه سکه‌ی کسی رو حذف کنه!")
        return

    target = get_target_user(update)
    if not target:
        await update.message.reply_text("❌ روی پیام کاربر ریپلای بزن!\nمثال: حذف سکه ۱۰۰۰۰۰")
        return

    text = fa_to_en_digits(update.message.text.strip())
    match = re.search(r"\d+", text)
    if not match:
        await update.message.reply_text("❌ مثال: حذف سکه ۱۰۰۰۰۰")
        return

    amount = int(match.group())
    if amount <= 0:
        await update.message.reply_text("❌ عدد باید بیشتر از صفر باشه!")
        return

    if target.id == OWNER_ID:
        await update.message.reply_text("❌ سکه‌ی سازنده قابل حذف نیست (بی‌نهایته)!")
        return

    old_balance = get_coins(target.id)
    new_balance = add_coins(target.id, -amount)
    actually_removed = old_balance - new_balance
    await update.message.reply_text(
        f"🗑️ مقدار {actually_removed:,} سکه از {target.first_name} حذف شد.\n"
        f"💰 موجودی جدید {target.first_name}: {new_balance:,} 🪙"
    )


def track_mute(chat_id: int, target, until_time: "datetime | None"):
    """کاربر سکوت‌شده رو تو لیست muted_users ثبت می‌کنه تا «لیست سکوت» بتونه نشونش بده."""
    muted_users.setdefault(chat_id, {})[target.id] = {
        "name": target.first_name,
        "until": until_time.isoformat() if until_time else None,
    }
    save_data()


def untrack_mute(chat_id: int, user_id: int):
    """کاربر رو از لیست سکوت‌شده‌ها حذف می‌کنه (وقتی رفع سکوت می‌شه)."""
    if chat_id in muted_users:
        muted_users[chat_id].pop(user_id, None)
        save_data()


def get_args_from_text(update: Update):
    """برای هندلرهای فارسی که از MessageHandler استفاده می‌کنن (نه CommandHandler)
    و context.args خودکار پر نمی‌شه."""
    parts = update.message.text.strip().split(maxsplit=1)
    if len(parts) > 1:
        return parts[1].split()
    return []


def get_bot_role(chat_id: int, user_id: int) -> str:
    """رتبه‌ی داخلی بات برای یک کاربر تو یه گروه خاص رو برمی‌گردونه."""
    if user_id == OWNER_ID:
        return "سازنده"
    return bot_roles.get(chat_id, {}).get(user_id, "")


def has_toggle_permission(chat_id: int, user_id: int) -> bool:
    """فقط سازنده، مالک گروه و ادمین ویژه می‌تونن سکه‌ی کسی رو حذف کنن
    یا دستورهای گروه رو فعال/غیرفعال کنن."""
    if is_creator(user_id):
        return True
    role = get_bot_role(chat_id, user_id)
    return ROLE_RANK.get(role, 0) >= ROLE_RANK["ادمین ویژه"]


def is_command_enabled(chat_id: int, key: str) -> bool:
    """آیا دستور با این کلید تو این گروه فعاله؟ (پیش‌فرض: فعاله مگر این‌که خاموش شده باشه)"""
    return key not in disabled_commands.get(chat_id, set())


def is_pet_locked(chat_id: int) -> bool:
    """آیا تو این گروه (مثلاً تم پسرونه) بخش حیوان‌خونه/پت مخصوصاً قفله؟
    این جدا از «سرگرمی»ه: تو تم پسرونه بازی‌های شرط‌بندی فعالن ولی پت نه."""
    return chat_id in group_no_pet_chats


async def reply_command_disabled(update: Update, key: str):
    label = TOGGLE_COMMANDS.get(key, key)
    await update.message.reply_text(
        f"⛔ دستور «{label}» تو این گروه غیرفعال شده.\n"
        f"یه مالک/ادمین‌ویژه/سازنده می‌تونه با نوشتن «فعال {key}» دوباره روشنش کنه."
    )


async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """ادمین حساب می‌شه اگه: ادمین واقعی گروه باشه، یا رتبه‌ی داخلی بات
    (ادمین / ادمین ویژه / مالک / سازنده) تو همین گروه داشته باشه."""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    if get_bot_role(chat_id, user_id):
        return True
    member = await context.bot.get_chat_member(chat_id, user_id)
    return member.status in ("administrator", "creator")


def get_target_user(update: Update):
    if update.message.reply_to_message:
        return update.message.reply_to_message.from_user
    return None


async def safe_restrict_member(update: Update, context: ContextTypes.DEFAULT_TYPE, target, permissions, until_date=None) -> bool:
    """سکوت/رفع‌سکوت رو امن انجام می‌ده و اگه تلگرام رد کرد، دلیلش رو واضح به کاربر می‌گه.
    برمی‌گردونه True اگه موفق بود، False اگه نه (و خودش پیام خطا رو فرستاده)."""
    chat_id = update.effective_chat.id
    try:
        await context.bot.restrict_chat_member(
            chat_id, target.id, permissions, until_date=until_date,
        )
        return True
    except Forbidden:
        await update.message.reply_text(
            "❌ نمی‌تونم! ربات تو این گروه ادمین نیست یا دسترسی «محدود کردن اعضا» رو نداره.\n"
            "از یه ادمین گروه بخواه دسترسی‌های لازم رو به ربات بده."
        )
    except BadRequest as e:
        msg = str(e).lower()
        if "user is an administrator" in msg or "chat_admin_required" in msg:
            await update.message.reply_text(
                f"❌ نمی‌تونم {target.first_name} رو سکوت بدم چون خودش ادمین واقعی گروهه!\n"
                "اول باید از ادمینی برکنارش کنی، بعد بتونم سکوتش بدم."
            )
        elif "not enough rights" in msg:
            await update.message.reply_text(
                "❌ ربات دسترسی کافی برای این کار رو نداره. مطمئن شو ربات ادمینه و دسترسی «محدود کردن اعضا» رو داره."
            )
        else:
            await update.message.reply_text(f"❌ نشد! خطای تلگرام: {e}")
    except Exception as e:
        logger.warning(f"خطای ناشناخته تو سکوت/رفع‌سکوت: {e}")
        await update.message.reply_text(f"❌ یه خطای غیرمنتظره پیش اومد: {e}")
    return False


def is_creator(user_id: int) -> bool:
    """فقط آیدی سازنده - مقام سازنده قابل انتقال نیست و همیشه ثابته."""
    return user_id == OWNER_ID


def build_owner_extra_row(user_id: int) -> list:
    """ردیف دکمه‌های شیشه‌ای ویژه‌ی سازنده (فقط برای OWNER_ID نمایش داده می‌شه)."""
    if is_creator(user_id):
        return [
            [InlineKeyboardButton("📊 تعداد گروه‌ها", callback_data="owner_groups_count")],
            [InlineKeyboardButton("🟢 فعال کردن ربات (اعلام به گروه‌ها)", callback_data="owner_startup_broadcast")],
            [InlineKeyboardButton("🛠 بروزرسانی ربات (خاموش کردن)", callback_data="owner_shutdown_confirm")],
        ]
    return []


def is_chat_activated(chat_id: int) -> bool:
    """آیا این گروه فعال شده (یعنی یه نفر «فعال» رو فرستاده و مالک شده)؟
    تو پیوی همیشه True برمی‌گرده چون قفل فقط مخصوص گروه‌هاست."""
    return chat_id in activated_chats


# ── فعال/غیرفعال کردن دستورات تو هر گروه ──────────────
def build_toggle_list_text(chat_id: int) -> str:
    disabled = disabled_commands.get(chat_id, set())
    lines = ["⚙️ <b>وضعیت دستورات این گروه</b>\n"]
    for key, label in TOGGLE_COMMANDS.items():
        status = "🔴 غیرفعال" if key in disabled else "🟢 فعال"
        lines.append(f"▸ <b>{key}</b> ({label}): {status}")
    lines.append(
        "\n💡 برای خاموش کردن: <code>غیرفعال [نام]</code>\n"
        "💡 برای روشن کردن: <code>فعال [نام]</code>\n"
        "مثال: <code>غیرفعال سیک</code> یا <code>فعال سرگرمی</code>"
    )
    return "\n".join(lines)


async def disable_command_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """غیرفعال [نام دستور] — فقط سازنده/مالک/ادمین‌ویژه."""
    chat_id = update.effective_chat.id
    user = update.effective_user

    if not has_toggle_permission(chat_id, user.id):
        await update.message.reply_text("❌ فقط سازنده، مالک گروه یا ادمین ویژه می‌تونه دستورها رو غیرفعال کنه!")
        return

    args = get_args_from_text(update)
    if not args:
        await update.message.reply_text(
            "❌ بنویس: <code>غیرفعال [نام دستور]</code>\n"
            "مثال: <code>غیرفعال سیک</code>\n\n" + build_toggle_list_text(chat_id),
            parse_mode="HTML",
        )
        return

    key = args[0].strip()
    if key not in TOGGLE_COMMANDS:
        await update.message.reply_text(
            f"❌ دستور «{key}» شناخته‌شده نیست.\n\n" + build_toggle_list_text(chat_id),
            parse_mode="HTML",
        )
        return

    disabled_commands.setdefault(chat_id, set()).add(key)
    save_data()
    await update.message.reply_text(f"🔴 دستور «{key}» ({TOGGLE_COMMANDS[key]}) تو این گروه غیرفعال شد.")


async def enable_command_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """فعال [نام دستور] — فقط سازنده/مالک/ادمین‌ویژه.
    (دقت: این جدا از کلمه‌ی تنهای «فعال» برای فعال‌سازی خود گروهه)"""
    chat_id = update.effective_chat.id
    user = update.effective_user

    if not has_toggle_permission(chat_id, user.id):
        await update.message.reply_text("❌ فقط سازنده، مالک گروه یا ادمین ویژه می‌تونه دستورها رو فعال کنه!")
        return

    args = get_args_from_text(update)
    if not args:
        return  # نباید برسه اینجا چون پترن نیازمند آرگومانه، ولی محض احتیاط

    key = args[0].strip()
    if key not in TOGGLE_COMMANDS:
        await update.message.reply_text(
            f"❌ دستور «{key}» شناخته‌شده نیست.\n\n" + build_toggle_list_text(chat_id),
            parse_mode="HTML",
        )
        return

    if chat_id in disabled_commands:
        disabled_commands[chat_id].discard(key)
    save_data()
    await update.message.reply_text(f"🟢 دستور «{key}» ({TOGGLE_COMMANDS[key]}) تو این گروه فعال شد.")


async def list_toggle_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """لیست_دستورات — نمایش وضعیت فعال/غیرفعال همه‌ی دستورهای قابل‌تنظیم."""
    await update.message.reply_text(build_toggle_list_text(update.effective_chat.id), parse_mode="HTML")


# ── دستورات اصلی ──────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # تو گروه فقط یه جواب کوتاه بده، نه کارت کامل خوش‌آمد
    if update.effective_chat.type != "private":
        await update.message.reply_text(
            "سلام! من دیس‌ام 🤖 برای دیدن دستورا /راهنما رو بزن."
        )
        return

    user = update.effective_user
    bot_username = context.bot.username
    safe_name = html.escape(user.first_name)

    ascii_logo = (
        "██████╗ ██╗███████╗\n"
        "██╔══██╗██║██╔════╝\n"
        "██║  ██║██║███████╗\n"
        "██║  ██║██║╚════██║\n"
        "██████╔╝██║███████║\n"
        "╚═════╝ ╚═╝╚══════╝"
    )

    text = (
        f"<pre>{ascii_logo}</pre>\n"
        f"🌹 سلام {safe_name}\n\n"
        "به مرکز کنترل <b>دیس</b> خوش اومدی!\n\n"
        "🎯 وضعیت ربات: <b>آنلاین</b> 🟢\n"
        "⚡️ پینگ: <b>عالی</b>\n"
        "🛡️ امنیت: <b>فعال</b>\n"
        "🔧 مدیریت: <b>آماده</b>\n\n"
        "برای شروع روی دکمه‌های زیر کلیک کن 👇"
    )

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ افزودن به گروه", url=f"https://t.me/{bot_username}?startgroup=true")],
        [
            InlineKeyboardButton("📋 راهنما", callback_data="show_help"),
            InlineKeyboardButton("👤 سازنده", url=f"https://t.me/{OWNER_USERNAME.lstrip('@')}"),
        ],
        [InlineKeyboardButton("🔑 راهنما فعال‌سازی", callback_data="activation_guide")],
        [InlineKeyboardButton("🛠️ ادمین کمکی", url=f"https://t.me/{ASSISTANT_ADMIN_USERNAME.lstrip('@')}")],
        *build_owner_extra_row(user.id),
    ])

    await update.message.reply_text(text, reply_markup=keyboard, parse_mode="HTML")


async def show_help_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """وقتی دکمه‌ی شیشه‌ای «راهنما» تو پیام خوش‌آمد زده بشه."""
    query = update.callback_query
    await query.answer()
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📖 برای دیدن راهنما کلیک کنید", url="https://t.me/+otpxMJAHeXJhMWI0")],
    ])
    await query.message.reply_text(
        "📖 راهنمای کامل ربات تو کانال زیره:",
        reply_markup=keyboard,
    )


async def activation_guide_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """راهنمای کامل فعال‌سازی ربات در گپ‌های دیگه — پیام شیشه‌ای پیوی."""
    query = update.callback_query
    await query.answer()

    bot_username = context.bot.username
    divider = "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄"

    text = (
        "🔑 <b>راهنمای فعال‌سازی ربات دیس</b>\n"
        f"{divider}\n\n"
        "وقتی ربات به یه گروه اضافه می‌شه، به‌صورت <b>قفل</b> شروع به کار می‌کنه.\n"
        "یعنی هیچ دستوری کار نمی‌کنه تا زمانی که گروه فعال بشه.\n\n"
        f"{divider}\n\n"
        "📌 <b>مراحل فعال‌سازی:</b>\n\n"
        "1️⃣ ربات رو به گروهت اضافه کن\n"
        "   (از دکمه‌ی «افزودن به گروه» استفاده کن)\n\n"
        "2️⃣ ربات پیام قفل می‌فرسته:\n"
        "   <i>«ربات دیس قفل اضافه شد!»</i>\n\n"
        "3️⃣ تو همون گروه، عبارت زیر رو بنویس:\n\n"
        f"   ✍️ <b><code>فعال</code></b>\n\n"
        "4️⃣ همین! ربات فعال می‌شه و تو به‌عنوان\n"
        "   <b>👑 مالک</b> اون گروه ثبت می‌شی.\n\n"
        f"{divider}\n\n"
        "⚠️ <b>نکات مهم:</b>\n\n"
        "▸ اولین نفری که «فعال» بنویسه مالک می‌شه\n"
        "▸ مالک می‌تونه بعداً مالکیت رو منتقل کنه\n"
        "▸ سازنده‌ی ربات (<b>بالاترین رتبه</b>) از قفل معافه\n"
        "▸ بعد از فعال‌سازی، تمام دستورها در دسترسن\n\n"
        f"{divider}\n\n"
        "🚀 <b>برای شروع:</b>\n"
        f"ربات رو به گروهت اضافه کن 👉 @{bot_username}"
    )

    back_keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔙 بازگشت به منو", callback_data="back_to_start")],
    ])

    await query.message.reply_text(text, parse_mode="HTML", reply_markup=back_keyboard)


async def back_to_start_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """برگشت به منوی اصلی پیوی."""
    query = update.callback_query
    await query.answer()
    user = query.from_user
    bot_username = context.bot.username
    safe_name = html.escape(user.first_name)

    ascii_logo = (
        "██████╗ ██╗███████╗\n"
        "██╔══██╗██║██╔════╝\n"
        "██║  ██║██║███████╗\n"
        "██║  ██║██║╚════██║\n"
        "██████╔╝██║███████║\n"
        "╚═════╝ ╚═╝╚══════╝"
    )

    text = (
        f"<pre>{ascii_logo}</pre>\n"
        f"🌹 سلام {safe_name}\n\n"
        "به مرکز کنترل <b>دیس</b> خوش اومدی!\n\n"
        "🎯 وضعیت ربات: <b>آنلاین</b> 🟢\n"
        "⚡️ پینگ: <b>عالی</b>\n"
        "🛡️ امنیت: <b>فعال</b>\n"
        "🔧 مدیریت: <b>آماده</b>\n\n"
        "برای شروع روی دکمه‌های زیر کلیک کن 👇"
    )

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ افزودن به گروه", url=f"https://t.me/{bot_username}?startgroup=true")],
        [
            InlineKeyboardButton("📋 راهنما", callback_data="show_help"),
            InlineKeyboardButton("👤 سازنده", url=f"https://t.me/{OWNER_USERNAME.lstrip('@')}"),
        ],
        [InlineKeyboardButton("🔑 راهنما فعال‌سازی", callback_data="activation_guide")],
        [InlineKeyboardButton("🛠️ ادمین کمکی", url=f"https://t.me/{ASSISTANT_ADMIN_USERNAME.lstrip('@')}")],
        *build_owner_extra_row(user.id),
    ])

    await query.message.reply_text(text, reply_markup=keyboard, parse_mode="HTML")


def get_help_text(name: str = "دوست عزیز") -> str:
    divider = "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄"
    return (
        "🤖 <b>راهنمای کامل دیس</b>\n"
        f"سلام {name} جان 👋 این لیست کامل دستورامه:\n"
        f"{divider}\n\n"
        "👤 <b>کاربری</b>\n"
        "▸ <b>آمار</b>\n"
        "   آمار خودت\n"
        "▸ <b>آمار_کاربر</b> <i>(ریپلای)</i>\n"
        "   آمار یه کاربر دیگه\n"
        "▸ <b>آمار گروه</b> / <b>وضعیت_گپ</b>\n"
        "   آمار و وضعیت کلی گروه\n"
        "▸ <b>لقب</b> [متن]\n"
        "   ثبت لقب برای خودت\n"
        "▸ <b>اسم</b> [متن]\n"
        "   ثبت اسم مستعار\n"
        "▸ <b>ساعت</b> / <b>تاریخ</b>\n"
        "   ساعت و تاریخ (تهران)\n"
        "▸ <b>دلار</b>\n"
        "   قیمت لحظه‌ای دلار آزاد\n\n"
        f"{divider}\n\n"
        "🎮 <b>سرگرمی</b>\n"
        "▸ <b>فال</b> · <b>چالش</b> · <b>تاس</b>\n"
        "▸ <b>دعا</b> · <b>خطبه</b>\n"
        "▸ <b>حقیقت</b> / <b>شجاعت</b> <i>(می‌تونه ریپلای هم باشه)</i>\n"
        "   بازی شجاعت یا حقیقت 🎲\n\n"
        f"{divider}\n\n"
        "🎰 <b>بازی‌های شرط‌بندی</b>\n"
        "▸ <b>سنگ [عدد]</b> / <b>کاغذ [عدد]</b> / <b>قیچی [عدد]</b>\n"
        "   شرط‌بندی سنگ/کاغذ/قیچی با ربات\n"
        "▸ <b>زوج [عدد]</b> / <b>فرد [عدد]</b>\n"
        "   حدس نتیجه‌ی تاس ۱ تا ۶\n"
        "▸ <b>کلمه [عدد]</b>\n"
        "   حدس کلمه‌ی بهم‌ریخته در ۱۰ ثانیه\n"
        "▸ <b>سوال_سخت [عدد]</b>\n"
        "   یه سوال عمومی می‌پرسه؛ اولین جواب درست تو گروه می‌بره (۲۰ ثانیه فرصت)\n"
        "▸ <b>سکه</b>\n"
        "   دیدن موجودی سکه‌ات\n"
        "▸ <b>فروشگاه</b> / <b>فروشگا</b>\n"
        "   نمایش کاتالوگ آیتم‌های قابل‌خرید با سکه\n"
        "▸ <b>خرید [اسم آیتم]</b>\n"
        "   خرید و فعال‌سازی یه آیتم از فروشگاه\n"
        "▸ <b>پت</b>\n"
        "   دیدن وضعیت و سطح پتت\n"
        "▸ <b>کیف</b>\n"
        "   دیدن همه‌ی آیتم‌هایی که خریدی\n\n"
        f"💡 مثال: <code>سنگ ۱۰۰۰</code> — اگه بردی +۱۰۰۰ سکه، اگه باختی -۱۰۰۰ سکه\n\n"
        f"{divider}\n\n"
        "💰 <b>مدیریت سکه</b> <i>(ریپلای)</i>\n"
        "▸ <b>گیفت سکه [عدد]</b>\n"
        "   انتقال سکه از موجودی خودت به یکی دیگه\n"
        "▸ <b>حذف سکه [عدد]</b> <i>(فقط سازنده/مالک/ادمین‌ویژه)</i>\n"
        "   حذف سکه از موجودی یه کاربر\n\n"
        f"{divider}\n\n"
        "🛡️ <b>مدیریت گروه</b>\n"
        "▸ <b>بن</b> / <b>سیک</b> <i>(ریپلای)</i>\n"
        "   بن کردن کاربر\n"
        "▸ <b>رفع_بن</b> / <b>حذف_سیک</b> <i>(ریپلای)</i>\n"
        "   برداشتن بن\n"
        "▸ <b>سکوت</b> <i>(ریپلای)</i>\n"
        "   سکوت نامحدود · با عدد هم کار می‌کنه: «سکوت ۱۰»\n"
        "▸ <b>رفع_سکوت</b> / <b>حذف_سکوت</b> <i>(ریپلای)</i>\n"
        "▸ <b>لیست_سکوت</b>\n"
        "   نمایش کاربرهایی که الان سکوت دارن\n"
        "▸ <b>حذف</b> <i>(ریپلای)</i>\n"
        "   حذف پیام\n"
        "▸ <b>اخطار</b> <i>(ریپلای)</i>\n"
        "   اخطار به کاربر (۳ تا = بن خودکار)\n\n"
        "🚫 <b>فیلتر</b>\n"
        "▸ <b>فیلتر</b> [کلمه]\n"
        "   فیلتر یه کلمه‌ی خاص\n"
        "▸ <b>فیلتر</b> <i>(ریپلای، بدون کلمه)</i>\n"
        "   همون پیام یا استیکر فیلتر می‌شه\n"
        "▸ <b>رفع_فیلتر</b> [کلمه] یا با ریپلای\n"
        "▸ <b>لیست_فیلتر</b>\n"
        "   نمایش همه‌ی فیلترهای فعال\n\n"
        f"{divider}\n\n"
        "⚙️ <b>فعال/غیرفعال‌سازی دستورات</b> <i>(فقط سازنده/مالک/ادمین‌ویژه)</i>\n"
        "▸ <b>غیرفعال [نام]</b>\n"
        "   مثال: <code>غیرفعال سیک</code> یا <code>غیرفعال سرگرمی</code>\n"
        "▸ <b>فعال [نام]</b>\n"
        "   مثال: <code>فعال چالش</code>\n"
        "▸ <b>لیست_دستورات</b>\n"
        "   نمایش وضعیت فعال/غیرفعال همه‌ی دستورهای قابل‌تنظیم\n\n"
        f"{divider}\n\n"
        "👑 <b>رتبه‌بندی</b>\n"
        "▸ <b>نقش_من</b>\n"
        "   دیدن رتبه‌ی خودت\n"
        "▸ <b>لیست_رتبه</b> / <b>لیست_ادمین</b>\n"
        "   لیست همه‌ی رتبه‌های گروه\n"
        "▸ ارتقا <i>(فقط سازنده)</i>\n"
        "   ریپلای + بنویس «ادمین» / «ادمین ویژه» / «مالک»\n"
        "▸ انتقال مالکیت <i>(فقط مالک فعلی گروه)</i>\n"
        "   ریپلای + بنویس «مالک» — مالکیت به اون نفر منتقل می‌شه\n"
        "▸ <b>برکناری</b> <i>(ریپلای، فقط سازنده)</i>\n"
        "   برکنار کردن از رتبه\n\n"
        f"{divider}\n"
        f"💎 ساخته شده با ❤️ توسط {OWNER_USERNAME}"
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📖 برای دیدن راهنما کلیک کنید", url="https://t.me/+otpxMJAHeXJhMWI0")],
    ])
    await update.message.reply_text(
        "📖 راهنمای کامل ربات تو کانال زیره:",
        reply_markup=keyboard,
    )


# ── آمار ──────────────────────────────────────────────

ROLE_EMOJIS = {
    "سازنده": "💎",
    "مالک": "👑",
    "ادمین ویژه": "⭐",
    "ادمین": "🛡️",
}


def format_stats_card(name: str, role: str, title: str, messages: int, user_id: int) -> str:
    emoji = ROLE_EMOJIS.get(role, "👤")
    safe_name = html.escape(name)
    safe_title = html.escape(title) if title else "— ندارد —"
    divider = "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄"
    bal = "∞" if user_id == OWNER_ID else f"{get_coins(user_id):,}"
    # حیوان خونگی
    inv = get_inventory(user_id)
    pet = inv.get("pet")
    if pet:
        pet_emoji = pet.get("emoji", "🐾")
        pet_display = pet.get("display_name", pet.get("name", ""))
        stage = pet.get("name", "")
        pet_level = pet.get("level", 1)
        pet_line = f"\n{pet_emoji} حیوان: <b>{pet_display}</b> · {stage} · سطح {pet_level}"
    else:
        pet_line = ""
    return (
        f"📊 <b>کارت آمار</b>\n"
        f"{divider}\n"
        f"👤 نام: <b>{safe_name}</b>\n"
        f"{emoji} رتبه: <b>{role}</b>\n"
        f"🏷️ لقب: {safe_title}\n"
        f"💬 پیام‌های ثبت‌شده: <b>{messages}</b>\n"
        f"🪙 سکه: <b>{bal}</b>"
        f"{pet_line}\n"
        f"🆔 آیدی عددی: <code>{user_id}</code>\n"
        f"{divider}"
    )


async def my_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat_id = update.effective_chat.id
    data = get_user_data(chat_id, user.id)
    custom_name = data["name"] or user.first_name
    role = get_bot_role(chat_id, user.id) or "عضو عادی"
    text = format_stats_card(custom_name, role, data["title"], data["messages"], user.id)
    await update.message.reply_text(text, parse_mode="HTML")


async def user_stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    target = get_target_user(update)
    if not target:
        await update.message.reply_text("❌ روی پیام کاربر ریپلای بزن!")
        return
    chat_id = update.effective_chat.id
    data = get_user_data(chat_id, target.id)
    custom_name = data["name"] or target.first_name
    role = get_bot_role(chat_id, target.id) or "عضو عادی"
    text = format_stats_card(custom_name, role, data["title"], data["messages"], target.id)
    await update.message.reply_text(text, parse_mode="HTML")


async def group_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    count = await context.bot.get_chat_member_count(chat.id)
    chat_stats = user_stats.get(chat.id, {})
    total_msgs = sum(d["messages"] for d in chat_stats.values())

    sorted_users = sorted(chat_stats.items(), key=lambda x: x[1]["messages"], reverse=True)

    medals = ["🥇", "🥈", "🥉"]
    ranking_lines = []
    for i, (uid, data) in enumerate(sorted_users[:10]):
        name = html.escape(data["title"] or data["name"] or data.get("real_name") or f"کاربر {uid}")
        msgs = data["messages"]
        coins = "∞" if uid == OWNER_ID else f"{get_coins(uid):,}"
        rank_icon = medals[i] if i < 3 else f"<code>{i+1:>2}.</code>"
        ranking_lines.append(f"{rank_icon} <b>{name}</b>\n      💬 {msgs} پیام  |  🪙 {coins}")

    ranking_text = "\n".join(ranking_lines) if ranking_lines else "هنوز پیامی ثبت نشده 🤷"

    # لیست ثروتمندترین اعضا (بر اساس سکه)
    coin_sorted = sorted(
        [(uid, d) for uid, d in chat_stats.items()],
        key=lambda x: 999_999_999 if x[0] == OWNER_ID else get_coins(x[0]),
        reverse=True
    )
    coin_lines = []
    for i, (uid, data) in enumerate(coin_sorted[:5]):
        name = html.escape(data["title"] or data["name"] or data.get("real_name") or f"کاربر {uid}")
        coins = "∞" if uid == OWNER_ID else f"{get_coins(uid):,}"
        rank_icon = medals[i] if i < 3 else f"<code>{i+1:>2}.</code>"
        coin_lines.append(f"{rank_icon} <b>{name}</b> — 🪙 {coins}")

    coin_text = "\n".join(coin_lines) if coin_lines else "—"

    safe_title = html.escape(chat.title or "این گروه")
    divider = "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄"
    avg = round(total_msgs / len(chat_stats), 1) if chat_stats else 0

    text = (
        f"📊 <b>آمار گروه</b>\n"
        f"🏷️ {safe_title}\n"
        f"{divider}\n\n"
        f"👥 تعداد اعضا: <b>{count}</b>\n"
        f"💬 کل پیام‌های ثبت‌شده: <b>{total_msgs}</b>\n"
        f"👤 کاربران فعال: <b>{len(chat_stats)}</b>\n"
        f"📈 میانگین پیام به ازای هر نفر: <b>{avg}</b>\n\n"
        f"{divider}\n\n"
        f"🏆 <b>پرحرف‌ترین اعضا</b>\n\n"
        f"{ranking_text}\n\n"
        f"{divider}\n\n"
        f"💰 <b>ثروتمندترین اعضا</b>\n\n"
        f"{coin_text}\n"
        f"{divider}"
    )
    await update.message.reply_text(text, parse_mode="HTML")


# ── لقب و اسم ─────────────────────────────────────────

async def set_title(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = get_args_from_text(update)
    if not args:
        await update.message.reply_text("❌ مثال: /لقب پادشاه")
        return
    title = " ".join(args)
    data = get_user_data(update.effective_chat.id, update.effective_user.id)
    data["title"] = title
    save_data()
    await update.message.reply_text(f"✅ لقبت به «{title}» تغییر کرد!")


async def set_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = get_args_from_text(update)
    if not args:
        await update.message.reply_text("❌ مثال: /اسم سامان")
        return
    name = " ".join(args)
    data = get_user_data(update.effective_chat.id, update.effective_user.id)
    data["name"] = name
    save_data()
    await update.message.reply_text(f"✅ اسمت به «{name}» تغییر کرد!")


# ── سرگرمی ────────────────────────────────────────────

async def fal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if not is_command_enabled(chat_id, "فال"):
        await reply_command_disabled(update, "فال")
        return
    await update.message.reply_text(random.choice(FALS))


async def challenge(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if not is_command_enabled(chat_id, "چالش"):
        await reply_command_disabled(update, "چالش")
        return
    await update.message.reply_text(f"🎯 چالش تو:\n\n{random.choice(CHALLENGES)}")


async def dice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if not is_command_enabled(chat_id, "تاس"):
        await reply_command_disabled(update, "تاس")
        return
    result = random.randint(1, 6)
    await update.message.reply_text(f"🎲 تاس: {result}")


async def dua(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if not is_command_enabled(chat_id, "دعا"):
        await reply_command_disabled(update, "دعا")
        return
    await update.message.reply_text(random.choice(DUAS))


async def khotba(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if not is_command_enabled(chat_id, "خطبه"):
        await reply_command_disabled(update, "خطبه")
        return
    await update.message.reply_text(random.choice(KHOTBAS))


# ── بازی شجاعت یا حقیقت ──────────────────────────────
async def truth_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """حقیقت — یه سوال شخصی رندوم می‌پرسه.
    اگه روی پیام یه نفر ریپلای بشه، سوال خطاب به همون نفره."""
    chat_id = update.effective_chat.id
    if not is_command_enabled(chat_id, "حقیقت"):
        await reply_command_disabled(update, "حقیقت")
        return
    target = get_target_user(update)
    question = random.choice(TRUTHS)
    if target:
        safe_name = html.escape(target.first_name)
        await update.message.reply_text(
            f"🕵️ <b>حقیقت</b> برای {safe_name}:\n\n{question}",
            parse_mode="HTML",
        )
    else:
        await update.message.reply_text(f"🕵️ <b>حقیقت</b>:\n\n{question}", parse_mode="HTML")


async def dare_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """شجاعت — یه کار جسورانه/خنده‌دار رندوم پیشنهاد می‌ده.
    اگه روی پیام یه نفر ریپلای بشه، کار خطاب به همون نفره."""
    chat_id = update.effective_chat.id
    if not is_command_enabled(chat_id, "شجاعت"):
        await reply_command_disabled(update, "شجاعت")
        return
    target = get_target_user(update)
    dare = random.choice(DARES)
    if target:
        safe_name = html.escape(target.first_name)
        await update.message.reply_text(
            f"🔥 <b>شجاعت</b> برای {safe_name}:\n\n{dare}",
            parse_mode="HTML",
        )
    else:
        await update.message.reply_text(f"🔥 <b>شجاعت</b>:\n\n{dare}", parse_mode="HTML")


# ── رتبه‌بندی ──────────────────────────────────────────

async def promote_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """ارتقای رتبه با ریپلای + نوشتن «ادمین» / «ادمین ویژه» / «مالک»:
    - سازنده‌ی بات می‌تونه به هر کسی هر رتبه‌ای بده (بدون محدودیت)
    - مالک فعلی گروه فقط می‌تونه «مالک» بنویسه تا مالکیت گروه رو
      به یکی دیگه منتقل کنه (خودش از مالکیت کنار می‌ره)
    """
    user = update.effective_user
    target = get_target_user(update)
    text = update.message.text.strip()
    chat_id = update.effective_chat.id

    if not target:
        return  # این یه ریپلای نیست، کاری نکن

    if is_creator(target.id):
        await update.message.reply_text("😄 این که خودِ سازنده‌ست، رتبه نمی‌خواد!")
        return

    if is_creator(user.id):
        # سازنده‌ی بات - بدون محدودیت هر رتبه‌ای رو می‌تونه بده
        bot_roles.setdefault(chat_id, {})[target.id] = text
        save_data()
        await update.message.reply_text(
            f"🎉 {target.first_name} به رتبه‌ی «{text}» ارتقا پیدا کرد!"
        )
        return

    current_role = get_bot_role(chat_id, user.id)
    if current_role == "مالک" and text == "مالک":
        # انتقال مالکیت: مالک فعلی کنار می‌ره و نفر جدید مالک می‌شه
        bot_roles.setdefault(chat_id, {})[target.id] = "مالک"
        bot_roles[chat_id].pop(user.id, None)
        save_data()
        await update.message.reply_text(
            f"👑 مالکیت این گروه به {target.first_name} منتقل شد!"
        )
        return

    await update.message.reply_text(
        "❌ فقط سازنده‌ی بات می‌تونه رتبه بده، یا مالک گروه می‌تونه مالکیتش رو منتقل کنه!"
    )


async def demote_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """برکناری ادمین، ادمین ویژه یا مالک با دستور /برکناری (ریپلای روی پیام کاربر)"""
    user = update.effective_user

    if not is_creator(user.id):
        await update.message.reply_text("❌ فقط سازنده‌ی بات می‌تونه برکناری بده!")
        return

    target = get_target_user(update)
    if not target:
        await update.message.reply_text("❌ روی پیام کاربری که می‌خوای برکنار کنی ریپلای بزن!")
        return

    if is_creator(target.id):
        await update.message.reply_text("😄 نمیشه سازنده رو برکنار کرد!")
        return

    chat_id = update.effective_chat.id
    old_role = bot_roles.get(chat_id, {}).pop(target.id, None)
    save_data()
    if old_role:
        await update.message.reply_text(
            f"🔻 {target.first_name} از مقام «{old_role}» برکنار شد و به عضو عادی تبدیل شد."
        )
    else:
        await update.message.reply_text(
            f"⚠️ {target.first_name} اصلاً رتبه‌ای نداشت که برکنار بشه!"
        )




async def my_role(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    role = get_bot_role(update.effective_chat.id, user.id)
    if role:
        await update.message.reply_text(f"🏅 رتبه‌ی تو در این گروه: {role}")
    else:
        await update.message.reply_text("👤 تو رتبه‌ی خاصی در این گروه نداری (عضو عادی).")


async def list_roles(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    roles = bot_roles.get(chat_id, {})
    divider = "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄"

    def display_name(uid: int) -> str:
        data = user_stats.get(chat_id, {}).get(uid, {})
        name = data.get("title") or data.get("name") or data.get("real_name")
        safe = html.escape(name) if name else f"کاربر <code>{uid}</code>"
        return f"{safe} — <code>{uid}</code>" if name else safe

    owners = [uid for uid, r in roles.items() if r == "مالک"]
    special_admins = [uid for uid, r in roles.items() if r == "ادمین ویژه"]
    admins = [uid for uid, r in roles.items() if r == "ادمین"]

    def section(emoji: str, label: str, members: list) -> str:
        if not members:
            return f"{emoji} <b>{label}:</b> — کسی نیست —"
        rows = "\n".join(f"   ▸ {display_name(uid)}" for uid in members)
        return f"{emoji} <b>{label}</b>\n{rows}"

    text = (
        f"👑 <b>لیست رتبه‌های گروه</b>\n"
        f"{divider}\n\n"
        f"💎 سازنده‌ی بات: <b>{html.escape(OWNER_USERNAME)}</b>\n\n"
        f"{section('👑', 'مالک‌ها', owners)}\n\n"
        f"{section('⭐', 'ادمین‌های ویژه', special_admins)}\n\n"
        f"{section('🛡️', 'ادمین‌ها', admins)}\n"
        f"{divider}"
    )
    await update.message.reply_text(text, parse_mode="HTML")


async def get_time(update: Update, context: ContextTypes.DEFAULT_TYPE):
    now = datetime.now(timezone(timedelta(hours=3, minutes=30)))  # تهران UTC+3:30
    time_str = now.strftime("%H:%M:%S")
    await update.message.reply_text(f"🕐 ساعت الان (تهران): {time_str}")


async def get_date(update: Update, context: ContextTypes.DEFAULT_TYPE):
    now = datetime.now(timezone(timedelta(hours=3, minutes=30)))
    MONTHS = [
        "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
        "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"
    ]
    WEEKDAYS = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه", "شنبه", "یکشنبه"]
    weekday = WEEKDAYS[now.weekday()]

    # تبدیل تقریبی میلادی به شمسی
    g_year = now.year
    g_month = now.month
    g_day = now.day
    # الگوریتم ساده تبدیل
    g_days = g_year * 365 + (g_year + 3) // 4 - (g_year + 99) // 100 + (g_year + 399) // 400
    g_days += [0,31,59,90,120,151,181,212,243,273,304,334][g_month-1] + g_day
    j_days = g_days - 226895
    j_year = (j_days - 1) // 365
    j_days -= j_year * 365 + j_year // 4 - j_year // 100 + j_year // 400 - 474
    j_year += 474
    month_days = [31,31,31,31,31,31,30,30,30,30,30,29]
    j_month = 0
    for i, d in enumerate(month_days):
        if j_days <= d:
            j_month = i + 1
            j_day = j_days
            break
        j_days -= d

    await update.message.reply_text(
        f"📅 تاریخ امروز:\n"
        f"🗓️ شمسی: {j_day} {MONTHS[j_month-1]} {j_year}\n"
        f"📆 میلادی: {now.strftime('%d %B %Y')}\n"
        f"📌 روز: {weekday}"
    )


# ── قیمت دلار ──────────────────────────────────────────

DOLLAR_API_URL = "https://api.codebazan.ir/arz/?type=arz"


async def fetch_dollar_price() -> str | None:
    """قیمت لحظه‌ای دلار (بازار آزاد) رو از وب‌سرویس می‌گیره."""
    async with httpx.AsyncClient(timeout=5) as client:
        resp = await client.get(DOLLAR_API_URL)
        resp.raise_for_status()
        data = resp.json()

    for item in data.get("Result", []):
        if item.get("name", "").strip() == "دلار":
            raw_price = item.get("price", "")
            match = re.match(r"[\d,]+", raw_price)
            if match:
                return match.group()
    return None


async def dollar_price(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_command_enabled(update.effective_chat.id, "دلار"):
        await reply_command_disabled(update, "دلار")
        return
    try:
        price = await fetch_dollar_price()
    except Exception as e:
        logger.warning(f"خطا در گرفتن قیمت دلار: {e}")
        price = None

    if price:
        await update.message.reply_text(f"💵 قیمت دلار (بازار آزاد): {price} تومان")
    else:
        await update.message.reply_text(
            "❌ نشد قیمت دلار رو بگیرم، احتمالاً وب‌سرویس قطعه. یکم بعد دوباره امتحان کن."
        )


async def mute_duration_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """ریپلای + نوشتن «سکوت [عدد]» => سکوت به مدت همون تعداد دقیقه."""
    if not is_command_enabled(update.effective_chat.id, "سکوت"):
        await reply_command_disabled(update, "سکوت")
        return
    if not await is_admin(update, context):
        await update.message.reply_text("❌ فقط ادمین‌ها!")
        return

    target = get_target_user(update)
    if not target:
        await update.message.reply_text("❌ روی پیام کاربر ریپلای بزن!")
        return

    if is_creator(target.id):
        await update.message.reply_text("❌ سازنده‌ی بات قابل سکوت دادن نیست!")
        return

    text = fa_to_en_digits(update.message.text.strip())
    match = re.search(r"\d+", text)
    if not match:
        await update.message.reply_text("❌ مثال: سکوت ۱۰")
        return

    minutes = int(match.group())
    if minutes <= 0:
        await update.message.reply_text("❌ عدد باید بیشتر از صفر باشه!")
        return

    until_time = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    ok = await safe_restrict_member(
        update, context, target,
        ChatPermissions(can_send_messages=False),
        until_date=until_time,
    )
    if not ok:
        return
    track_mute(update.effective_chat.id, target, until_time)
    await update.message.reply_text(
        f"🔇 {target.first_name} به مدت {minutes} دقیقه سکوت داده شد."
    )


async def ban_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    trigger_word = (update.message.text or "").strip().split()[0] if update.message.text else ""
    toggle_key = trigger_word if trigger_word in ("سیک", "بن") else "بن"
    if not is_command_enabled(update.effective_chat.id, toggle_key):
        await reply_command_disabled(update, toggle_key)
        return
    if not await is_admin(update, context):
        await update.message.reply_text("❌ فقط ادمین‌ها!")
        return
    target = get_target_user(update)
    if not target:
        await update.message.reply_text("❌ روی پیام کاربر ریپلای بزن!")
        return
    if is_creator(target.id):
        await update.message.reply_text("❌ سازنده‌ی بات قابل بن کردن نیست!")
        return
    try:
        await context.bot.ban_chat_member(update.effective_chat.id, target.id)
    except Forbidden:
        await update.message.reply_text(
            "❌ نمی‌تونم! ربات تو این گروه ادمین نیست یا دسترسی «حذف اعضا» رو نداره."
        )
        return
    except BadRequest as e:
        msg = str(e).lower()
        if "user is an administrator" in msg or "chat_admin_required" in msg:
            await update.message.reply_text(
                f"❌ نمی‌تونم {target.first_name} رو بن کنم چون خودش ادمین واقعی گروهه! اول برکنارش کن."
            )
        else:
            await update.message.reply_text(f"❌ نشد! خطای تلگرام: {e}")
        return
    await update.message.reply_text(f"✅ {target.first_name} بن شد.")


async def unban_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        await update.message.reply_text("❌ فقط ادمین‌ها!")
        return
    target = get_target_user(update)
    if not target:
        await update.message.reply_text("❌ روی پیام کاربر ریپلای بزن!")
        return
    await context.bot.unban_chat_member(update.effective_chat.id, target.id)
    await update.message.reply_text(f"✅ بن {target.first_name} برداشته شد.")


async def mute_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_command_enabled(update.effective_chat.id, "سکوت"):
        await reply_command_disabled(update, "سکوت")
        return
    if not await is_admin(update, context):
        await update.message.reply_text("❌ فقط ادمین‌ها!")
        return
    target = get_target_user(update)
    if not target:
        await update.message.reply_text("❌ روی پیام کاربر ریپلای بزن!")
        return
    if is_creator(target.id):
        await update.message.reply_text("❌ سازنده‌ی بات قابل سکوت دادن نیست!")
        return
    ok = await safe_restrict_member(
        update, context, target,
        ChatPermissions(can_send_messages=False),
    )
    if not ok:
        return
    track_mute(update.effective_chat.id, target, None)
    await update.message.reply_text(f"✅ {target.first_name} سکوت داده شد.")


async def unmute_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        await update.message.reply_text("❌ فقط ادمین‌ها!")
        return
    target = get_target_user(update)
    if not target:
        await update.message.reply_text("❌ روی پیام کاربر ریپلای بزن!")
        return
    ok = await safe_restrict_member(
        update, context, target,
        ChatPermissions(
            can_send_messages=True,
            can_send_photos=True,
            can_send_videos=True,
            can_send_other_messages=True,
        ),
    )
    if not ok:
        return
    untrack_mute(update.effective_chat.id, target.id)
    await update.message.reply_text(f"✅ سکوت {target.first_name} برداشته شد.")


async def delete_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        await update.message.reply_text("❌ فقط ادمین‌ها!")
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("❌ روی پیامی ریپلای بزن!")
        return
    await update.message.reply_to_message.delete()
    await update.message.delete()


async def warn_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_command_enabled(update.effective_chat.id, "اخطار"):
        await reply_command_disabled(update, "اخطار")
        return
    if not await is_admin(update, context):
        await update.message.reply_text("❌ فقط ادمین‌ها!")
        return
    target = get_target_user(update)
    if not target:
        await update.message.reply_text("❌ روی پیام کاربر ریپلای بزن!")
        return
    if is_creator(target.id):
        await update.message.reply_text("❌ سازنده‌ی بات قابل اخطار دادن نیست!")
        return
    chat_id = update.effective_chat.id
    chat_warns = warn_count.setdefault(chat_id, {})
    chat_warns[target.id] = chat_warns.get(target.id, 0) + 1
    count = chat_warns[target.id]
    if count >= 3:
        await context.bot.ban_chat_member(chat_id, target.id)
        chat_warns[target.id] = 0
        save_data()
        await update.message.reply_text(f"⛔ {target.first_name} بعد از ۳ اخطار بن شد!")
    else:
        save_data()
        await update.message.reply_text(f"⚠️ اخطار {count}/3 به {target.first_name} داده شد.")


# ── فیلتر ─────────────────────────────────────────────

async def add_filter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_command_enabled(update.effective_chat.id, "فیلتر"):
        await reply_command_disabled(update, "فیلتر")
        return
    if not await is_admin(update, context):
        await update.message.reply_text("❌ فقط ادمین‌ها!")
        return

    chat_id = update.effective_chat.id
    args = get_args_from_text(update)
    replied = update.message.reply_to_message

    # ریپلای روی یه پیام/استیکر + فقط نوشتن «فیلتر» (بدون کلمه)
    # => خودِ همون پیام/استیکر فیلتر می‌شه و دیگه قابل ارسال نیست
    if not args and replied:
        if replied.sticker:
            filtered_stickers.setdefault(chat_id, set()).add(replied.sticker.file_unique_id)
            save_data()
            await update.message.reply_text("✅ این استیکر فیلتر شد، دیگه تو این گروه قابل ارسال نیست.")
            return
        if replied.text:
            phrase = replied.text.strip().lower()
            filtered_phrases.setdefault(chat_id, set()).add(phrase)
            save_data()
            await update.message.reply_text(f"✅ این پیام فیلتر شد:\n«{replied.text.strip()}»")
            return
        await update.message.reply_text("❌ این نوع پیام قابل فیلتر کردن نیست.")
        return

    if not args:
        await update.message.reply_text(
            "❌ مثال: /فیلتر بدکلمه\n"
            "یا روی یه پیام/استیکر ریپلای کن و فقط بنویس «فیلتر»"
        )
        return

    word = args[0].lower()
    filtered_words.setdefault(chat_id, set()).add(word)
    save_data()
    await update.message.reply_text(f"✅ کلمه «{word}» فیلتر شد.")


async def remove_filter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        await update.message.reply_text("❌ فقط ادمین‌ها!")
        return

    chat_id = update.effective_chat.id
    args = get_args_from_text(update)
    replied = update.message.reply_to_message

    # ریپلای روی یه پیام/استیکرِ از قبل فیلتر شده + فقط نوشتن «رفع_فیلتر»
    if not args and replied:
        chat_stickers = filtered_stickers.get(chat_id, set())
        chat_phrases = filtered_phrases.get(chat_id, set())
        if replied.sticker and replied.sticker.file_unique_id in chat_stickers:
            chat_stickers.discard(replied.sticker.file_unique_id)
            save_data()
            await update.message.reply_text("✅ فیلتر این استیکر برداشته شد.")
            return
        if replied.text and replied.text.strip().lower() in chat_phrases:
            chat_phrases.discard(replied.text.strip().lower())
            save_data()
            await update.message.reply_text("✅ فیلتر این پیام برداشته شد.")
            return
        await update.message.reply_text("❌ این پیام/استیکر فیلتر نبود.")
        return

    if not args:
        await update.message.reply_text("❌ مثال: /رفع_فیلتر بدکلمه")
        return

    word = args[0].lower()
    filtered_words.setdefault(chat_id, set()).discard(word)
    save_data()
    await update.message.reply_text(f"✅ فیلتر «{word}» برداشته شد.")


async def list_filters(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    words = filtered_words.get(chat_id, set())
    phrases = filtered_phrases.get(chat_id, set())
    stickers = filtered_stickers.get(chat_id, set())

    if not words and not phrases and not stickers:
        await update.message.reply_text("هیچی تو این گروه فیلتر نشده.")
        return

    lines = []
    if words:
        lines.append("🚫 کلمات فیلتر:\n" + "\n".join(words))
    if phrases:
        lines.append("🚫 پیام‌های فیلتر:\n" + "\n".join(f"«{p}»" for p in phrases))
    if stickers:
        lines.append(f"🚫 تعداد استیکرهای فیلتر شده: {len(stickers)}")

    await update.message.reply_text("\n\n".join(lines))


async def list_muted(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """لیست کاربرهایی که الان تو این گروه سکوت دارن."""
    chat_id = update.effective_chat.id
    chat_muted = muted_users.get(chat_id, {})
    divider = "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄"

    now = datetime.now(timezone.utc)
    active_entries = []
    expired_ids = []

    for uid, info in chat_muted.items():
        until_str = info.get("until")
        if until_str:
            until_dt = datetime.fromisoformat(until_str)
            if until_dt <= now:
                expired_ids.append(uid)  # سکوت زمان‌دار تموم شده، از لیست پاک می‌شه
                continue
        active_entries.append((uid, info, until_str))

    # پاکسازی سکوت‌های منقضی‌شده از لیست (تلگرام خودش رفع سکوتشون می‌کنه)
    if expired_ids:
        for uid in expired_ids:
            chat_muted.pop(uid, None)
        save_data()

    if not active_entries:
        await update.message.reply_text("🔇 الان هیچ‌کس تو این گروه سکوت نداره.")
        return

    lines = [f"🔇 <b>لیست سکوت‌شده‌ها</b>\n{divider}\n"]
    for uid, info, until_str in active_entries:
        safe_name = html.escape(info.get("name") or f"کاربر {uid}")
        if until_str:
            until_dt = datetime.fromisoformat(until_str)
            tehran_time = until_dt.astimezone(timezone(timedelta(hours=3, minutes=30)))
            time_label = f"تا {tehran_time.strftime('%H:%M')} ({tehran_time.strftime('%Y-%m-%d')})"
        else:
            time_label = "نامحدود ♾️"
        lines.append(f"▸ <b>{safe_name}</b>\n   🆔 <code>{uid}</code> — ⏳ {time_label}")

    lines.append(f"\n{divider}")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


# ── هندلر پیام‌های معمولی (غیر دستور) ──────────────────

# ── سیستم قفل محتوا ────────────────────────────────────────────────

def normalize_lock_key(raw_name: str) -> str | None:
    """اسمی که کاربر تو دستور «قفل [اسم]» نوشته رو به کلید استاندارد تبدیل می‌کنه."""
    name = raw_name.strip()
    if name in LOCK_TYPES:
        return name
    name_us = name.replace(" ", "_")
    if name_us in LOCK_TYPES:
        return name_us
    if name in LOCK_ALIASES:
        return LOCK_ALIASES[name]
    if name_us in LOCK_ALIASES:
        return LOCK_ALIASES[name_us]
    return None


def is_locked(chat_id: int, key: str) -> bool:
    return key in content_locks.get(chat_id, set())


def set_lock(chat_id: int, key: str, locked: bool):
    s = content_locks.setdefault(chat_id, set())
    if locked:
        s.add(key)
    else:
        s.discard(key)
    save_data()


def build_lock_list_text(chat_id: int) -> str:
    locks = content_locks.get(chat_id, set())
    lines = ["◄ <b>لیست قفل</b> 〔🔐〕\n"]
    for key, label in LOCK_TYPES.items():
        emoji = "🔒" if key in locks else "🔓"
        lines.append(f"{emoji} {label}")
    lines.append(
        "\n💡 قفل کردن: <code>قفل [نام]</code>\n"
        "💡 باز کردن: <code>آزاد [نام]</code>\n"
        "💡 قفل/آزاد کل رسانه‌ها: <code>قفل رسانه</code> یا <code>آزاد رسانه</code>\n"
        "مثال: <code>قفل عکس</code>"
    )
    return "\n".join(lines)


def build_lock_list_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    locks = content_locks.get(chat_id, set())
    rows = []
    keys = list(LOCK_TYPES.items())
    for i in range(0, len(keys), 2):
        row = []
        for key, label in keys[i:i + 2]:
            emoji = "🔒" if key in locks else "🔓"
            row.append(InlineKeyboardButton(f"{emoji} {label}", callback_data=f"lock_toggle:{key}"))
        rows.append(row)
    rows.append([InlineKeyboardButton("🔄 بستن", callback_data="lock_close")])
    return InlineKeyboardMarkup(rows)


async def list_locks_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """لیست قفل — نمایش پنل شیشه‌ای همه‌ی انواع قفل با وضعیت فعلی‌شون."""
    chat_id = update.effective_chat.id
    await update.message.reply_text(
        build_lock_list_text(chat_id),
        parse_mode="HTML",
        reply_markup=build_lock_list_keyboard(chat_id),
    )


async def lock_toggle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    chat_id = query.message.chat_id
    user_id = query.from_user.id
    if not has_toggle_permission(chat_id, user_id):
        await query.answer("❌ فقط سازنده/مالک/ادمین‌ویژه می‌تونن قفل‌ها رو تغییر بدن.", show_alert=True)
        return
    key = query.data.split(":", 1)[1]
    if key not in LOCK_TYPES:
        await query.answer("❌ کلید نامعتبر.", show_alert=True)
        return
    new_state = not is_locked(chat_id, key)
    set_lock(chat_id, key, new_state)
    await query.edit_message_text(
        build_lock_list_text(chat_id),
        parse_mode="HTML",
        reply_markup=build_lock_list_keyboard(chat_id),
    )
    await query.answer(("🔒 قفل شد: " if new_state else "🔓 باز شد: ") + LOCK_TYPES[key])


async def lock_close_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.callback_query.answer()
    try:
        await update.callback_query.message.delete()
    except Exception:
        pass


# ── سیستم تم گروه («لیست تم» / «تنظیم تم [نام]») ──────────────────
def apply_theme(chat_id: int, theme_key: str):
    """یه تم رو روی گروه اعمال می‌کنه: لیست خاموش‌ها رو با پریست تم
    جایگزین می‌کنه و قفل/باز بودن پت رو هم تنظیم می‌کنه."""
    group_theme[chat_id] = theme_key
    disabled_commands[chat_id] = set(THEME_DISABLED_KEYS.get(theme_key, set()))
    if theme_key == "پسرانه":
        group_no_pet_chats.add(chat_id)
    else:
        group_no_pet_chats.discard(chat_id)
    save_data()


def build_theme_list_text(chat_id: int) -> str:
    current = group_theme.get(chat_id)
    lines = ["◄ <b>لیست تم</b> 〔🎭〕\n", "تم فعلی این گروه: " + (f"<b>{GROUP_THEMES[current]}</b>" if current else "— هنوز انتخاب نشده —"), ""]
    lines.append("🛡️ <b>مدیریت گروه</b> — جدی، فقط ابزارهای مدیریتی؛ سرگرمی/چالش/فال/شجاعت‌وحقیقت/تاس/دعا/خطبه/دلار خاموشن")
    lines.append("🤝 <b>همه‌کاره</b> — همه‌ی دستورات فعال")
    lines.append("💪 <b>پسرونه</b> — همه‌ی مدیریت گروه + سرگرمی، ولی بدون حیوان‌خونه/پت تو فروشگاه")
    lines.append("🌸 <b>دخترونه</b> — همه‌ی دستورات فعال (همراه پت)")
    lines.append("\n💡 برای انتخاب: <code>تنظیم تم [نام]</code>\nمثال: <code>تنظیم تم پسرونه</code>")
    return "\n".join(lines)


def build_theme_list_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    current = group_theme.get(chat_id)
    rows = []
    for key, label in GROUP_THEMES.items():
        text = ("✅ " if key == current else "▫️ ") + label
        rows.append([InlineKeyboardButton(text, callback_data=f"theme_select:{key}")])
    rows.append([InlineKeyboardButton("🔄 بستن", callback_data="lock_close")])
    return InlineKeyboardMarkup(rows)


async def list_theme_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """لیست تم — نمایش پنل شیشه‌ای ۴ تم گروه با وضعیت فعلی."""
    chat_id = update.effective_chat.id
    await update.message.reply_text(
        build_theme_list_text(chat_id),
        parse_mode="HTML",
        reply_markup=build_theme_list_keyboard(chat_id),
    )


async def theme_select_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دکمه‌ی شیشه‌ای انتخاب تم تو پنل «لیست تم»."""
    query = update.callback_query
    chat_id = query.message.chat_id
    user_id = query.from_user.id
    if not has_toggle_permission(chat_id, user_id):
        await query.answer("❌ فقط سازنده/مالک/ادمین‌ویژه می‌تونن تم رو تغییر بدن.", show_alert=True)
        return
    key = query.data.split(":", 1)[1]
    if key not in GROUP_THEMES:
        await query.answer("❌ تم نامعتبر.", show_alert=True)
        return
    apply_theme(chat_id, key)
    await query.edit_message_text(
        build_theme_list_text(chat_id),
        parse_mode="HTML",
        reply_markup=build_theme_list_keyboard(chat_id),
    )
    await query.answer("✅ تم تغییر کرد: " + GROUP_THEMES[key])


def find_theme_key(name: str) -> str | None:
    """اسم نوشته‌شده توسط کاربر (مثلاً «دخترونه») رو به کلید داخلی تم وصل می‌کنه."""
    name = name.strip().replace("_", " ").replace("‌", " ")  # آندرلاین و نیم‌فاصله => فاصله‌ی معمولی
    name = re.sub(r"\s+", " ", name)
    aliases = {
        "مدیریت گروه": "مدیریت_گروه",
        "مدیریت": "مدیریت_گروه",
        "همه کاره": "همه‌کاره",
        "همکار": "همه‌کاره",
        "پسرانه": "پسرانه",
        "پسرونه": "پسرانه",
        "دخترانه": "دخترانه",
        "دخترونه": "دخترانه",
    }
    return aliases.get(name)


async def set_theme_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """تنظیم تم [نام] — تم گروه رو با نوشتن مستقیم (بدون دکمه) عوض می‌کنه.
    فقط سازنده/مالک/ادمین‌ویژه اجازه دارن."""
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    if not has_toggle_permission(chat_id, user_id):
        await update.message.reply_text("❌ فقط سازنده/مالک/ادمین‌ویژه می‌تونن تم رو تغییر بدن!")
        return
    args = get_args_from_text(update)
    if not args:
        await update.message.reply_text(
            "❌ اسم تم رو هم بنویس.\nمثال: <code>تنظیم تم دخترونه</code>\n"
            "برای دیدن همه‌ی تم‌ها بنویس: <b>لیست تم</b>",
            parse_mode="HTML",
        )
        return
    key = find_theme_key(" ".join(args))
    if not key:
        await update.message.reply_text(
            "❌ تمی با این اسم نیست.\nگزینه‌ها: دخترونه / پسرونه / همه‌کاره / مدیریت گروه\n"
            "برای دیدن لیست کامل بنویس: <b>لیست تم</b>",
            parse_mode="HTML",
        )
        return
    apply_theme(chat_id, key)
    await update.message.reply_text(f"✅ تم گروه روی «{GROUP_THEMES[key]}» تنظیم شد.")


async def lock_item_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """قفل [نام] — قفل کردن یه نوع محتوای خاص، یا «قفل رسانه»/«قفل رسانه کامل» برای همه‌ی رسانه‌ها."""
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    if not has_toggle_permission(chat_id, user_id):
        await update.message.reply_text("❌ فقط سازنده/مالک/ادمین‌ویژه می‌تونن قفل کنن!")
        return
    args = get_args_from_text(update)
    if not args:
        await list_locks_cmd(update, context)
        return
    name = " ".join(args).strip()
    key = normalize_lock_key(name)
    if key == "__MEDIA__":
        for k in MEDIA_LOCK_KEYS:
            set_lock(chat_id, k, True)
        await update.message.reply_text("🔒 قفل رسانه کامل شد! (عکس، ویدیو، ویس، فایل، گیف، آهنگ، استیکر)")
        return
    if not key:
        await update.message.reply_text(
            "❌ این اسم تو لیست قفل‌ها نیست. برای دیدن لیست کامل بنویس: «لیست قفل»"
        )
        return
    set_lock(chat_id, key, True)
    await update.message.reply_text(f"🔒 «{LOCK_TYPES[key]}» قفل شد.")


async def unlock_item_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """آزاد [نام] — باز کردن یه قفل، یا «آزاد رسانه» برای همه‌ی رسانه‌ها یکجا."""
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    if not has_toggle_permission(chat_id, user_id):
        await update.message.reply_text("❌ فقط سازنده/مالک/ادمین‌ویژه می‌تونن آزاد کنن!")
        return
    args = get_args_from_text(update)
    if not args:
        await list_locks_cmd(update, context)
        return
    name = " ".join(args).strip()
    key = normalize_lock_key(name)
    if key == "__MEDIA__":
        for k in MEDIA_LOCK_KEYS:
            set_lock(chat_id, k, False)
        await update.message.reply_text("🔓 قفل رسانه کامل باز شد! (عکس، ویدیو، ویس، فایل، گیف، آهنگ، استیکر)")
        return
    if not key:
        await update.message.reply_text(
            "❌ این اسم تو لیست قفل‌ها نیست. برای دیدن لیست کامل بنویس: «لیست قفل»"
        )
        return
    set_lock(chat_id, key, False)
    await update.message.reply_text(f"🔓 «{LOCK_TYPES[key]}» آزاد شد.")


# ── دیکشنری ساده‌ی فحش/کلمات غیرمجاز پیش‌فرض (برای قفل «فحش» و «کلمات_غیرمجاز») ──
# این لیست رو می‌شه بعداً گسترده‌تر کرد؛ این‌جا فقط یه پایه‌ی نمونه‌ست.
DEFAULT_SWEAR_WORDS = {"کسکش", "کصکش", "جاکش", "کیری", "گاوی", "حرومزاده", "مادرجنده", "خارکسه"}
DEFAULT_BANNED_WORDS = {"تبلیغ", "ادمین_فیک", "اسکم"}

ENGLISH_REGEX = re.compile(r"[A-Za-z]{3,}")
PHONE_REGEX = re.compile(r"(?:\+?98|0)?9\d{9}\b")
HASHTAG_REGEX = re.compile(r"#\S+")
EMOJI_REGEX = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0001F1E6-\U0001F1FF"
    "]+"
)
HANG_CODE_REGEX = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\u0300-\u036f]{3,}")
NUMBER_REGEX = re.compile(r"[0-9۰-۹]+")


async def delete_locked_message(update: Update, context: ContextTypes.DEFAULT_TYPE, reason: str):
    """پیامی که به‌خاطر یه قفل باید حذف بشه رو حذف می‌کنه و یه پیام کوتاه می‌فرسته."""
    user = update.effective_user
    chat_id = update.effective_chat.id
    try:
        await update.message.delete()
    except Exception:
        pass
    try:
        await context.bot.send_message(chat_id, f"🔒 {user.first_name} {reason}")
    except Exception:
        pass


async def check_text_locks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """چک می‌کنه آیا متن پیام به یکی از قفل‌های متنی برخورده. اگه برخورد و حذف شد True برمی‌گردونه."""
    if not update.message or not update.message.text:
        return False
    chat_id = update.effective_chat.id
    text = update.message.text
    text_lower = text.lower().strip()
    entities = update.message.entities or []

    if is_locked(chat_id, "ریپلای") and update.message.reply_to_message:
        await delete_locked_message(update, context, "ریپلای زدن تو این گروه قفله!")
        return True

    if is_locked(chat_id, "فوروارد") and (update.message.forward_origin or update.message.forward_date):
        await delete_locked_message(update, context, "فوروارد کردن تو این گروه قفله!")
        return True

    if is_locked(chat_id, "لینک") and any(x in text_lower for x in ["http://", "https://", "t.me/", "www."]):
        await delete_locked_message(update, context, "ارسال لینک تو این گروه قفله!")
        return True

    if is_locked(chat_id, "آیدی") and (
        any(e.type in ("mention", "text_mention") for e in entities) or "@" in text
    ):
        await delete_locked_message(update, context, "فرستادن آیدی/منشن تو این گروه قفله!")
        return True

    if is_locked(chat_id, "متادیتا") and any(e.type == "text_link" for e in entities):
        await delete_locked_message(update, context, "این پیام لینک مخفی داره و قفله!")
        return True

    if is_locked(chat_id, "هشتگ") and (HASHTAG_REGEX.search(text) or any(e.type == "hashtag" for e in entities)):
        await delete_locked_message(update, context, "فرستادن هشتگ تو این گروه قفله!")
        return True

    if is_locked(chat_id, "شماره_تلفن") and (
        PHONE_REGEX.search(text) or any(e.type == "phone_number" for e in entities)
    ):
        await delete_locked_message(update, context, "فرستادن شماره تلفن تو این گروه قفله!")
        return True

    if is_locked(chat_id, "عدد") and NUMBER_REGEX.search(text):
        await delete_locked_message(update, context, "فرستادن عدد تو این گروه قفله!")
        return True

    if is_locked(chat_id, "متن_انگلیسی") and ENGLISH_REGEX.search(text):
        await delete_locked_message(update, context, "فرستادن متن انگلیسی تو این گروه قفله!")
        return True

    if is_locked(chat_id, "ایموجی") and EMOJI_REGEX.search(text):
        await delete_locked_message(update, context, "فرستادن ایموجی تو این گروه قفله!")
        return True

    if is_locked(chat_id, "کد_هنگی") and HANG_CODE_REGEX.search(text):
        await delete_locked_message(update, context, "این پیام کد هنگیه و قفله!")
        return True

    if is_locked(chat_id, "فحش") and (set(text_lower.split()) & DEFAULT_SWEAR_WORDS):
        await delete_locked_message(update, context, "فحش دادن تو این گروه قفله!")
        return True

    if is_locked(chat_id, "کلمات_غیرمجاز") and (set(text_lower.split()) & DEFAULT_BANNED_WORDS):
        await delete_locked_message(update, context, "این کلمه تو این گروه غیرمجازه!")
        return True

    if is_locked(chat_id, "متن"):
        await delete_locked_message(update, context, "فرستادن متن تو این گروه قفله!")
        return True

    return False


async def check_spam(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """اگه قفل «اسپم» فعال باشه، تشخیص می‌ده کاربر اسپم کرده یا نه.
    اگه اسپم بود: اخطار می‌ده و بعد از ۳ اخطار، ۳۰ دقیقه سکوتش می‌ده.
    برمی‌گردونه True اگه پیام به‌خاطر اسپم پردازش/حذف شد."""
    chat_id = update.effective_chat.id
    if not is_locked(chat_id, "اسپم"):
        return False
    if not update.message:
        return False
    user = update.effective_user
    if await is_admin(update, context):
        return False

    now = datetime.now(timezone.utc).timestamp()
    chat_times = spam_msg_times.setdefault(chat_id, {})
    times = chat_times.setdefault(user.id, [])
    times.append(now)
    # فقط پیام‌های تو بازه‌ی زمانی اخیر رو نگه می‌داریم
    times[:] = [t for t in times if now - t <= SPAM_WINDOW_SECONDS]

    if len(times) < SPAM_MAX_MESSAGES:
        return False

    # اسپم تشخیص داده شد: ریست شمارنده‌ی زمانی تا دوباره از صفر بشمریم
    times.clear()

    chat_warns = spam_warns.setdefault(chat_id, {})
    chat_warns[user.id] = chat_warns.get(user.id, 0) + 1
    count = chat_warns[user.id]

    try:
        await update.message.delete()
    except Exception:
        pass

    if count >= 3:
        until_dt = datetime.now(timezone.utc) + timedelta(minutes=SPAM_MUTE_MINUTES)
        ok = await safe_restrict_member(
            update, context, user,
            ChatPermissions(can_send_messages=False),
            until_date=until_dt,
        )
        chat_warns[user.id] = 0
        if ok:
            track_mute(chat_id, user, until_dt.isoformat())
            await context.bot.send_message(
                chat_id,
                f"🔇 {user.first_name} به‌خاطر اسپم کردن بعد از ۳ اخطار، ۳۰ دقیقه سکوت شد."
            )
        save_data()
    else:
        save_data()
        await context.bot.send_message(
            chat_id,
            f"⚠️ {user.first_name} اسپم نکن! اخطار {count}/3 "
            f"(بعد از ۳ اخطار، ۳۰ دقیقه سکوت می‌شی)"
        )
    return True


async def check_media_locks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """چک می‌کنه آیا رسانه‌ی فرستاده‌شده به یکی از قفل‌های رسانه/کپشن/فایل‌حجیم/محتوا برخورده."""
    msg = update.message
    if not msg:
        return False
    chat_id = update.effective_chat.id

    media_key = None
    file_size = None
    if msg.sticker:
        media_key = "استیکر"
    elif msg.photo:
        media_key = "عکس"
        file_size = msg.photo[-1].file_size
    elif msg.video:
        media_key = "ویدیو"
        file_size = msg.video.file_size
    elif msg.voice:
        media_key = "ویس"
        file_size = msg.voice.file_size
    elif msg.animation:
        media_key = "گیف"
        file_size = msg.animation.file_size
    elif msg.audio:
        media_key = "آهنگ"
        file_size = msg.audio.file_size
    elif msg.document:
        media_key = "فایل"
        file_size = msg.document.file_size

    if media_key is None:
        return False

    if is_locked(chat_id, media_key):
        await delete_locked_message(update, context, f"فرستادن «{LOCK_TYPES[media_key]}» تو این گروه قفله!")
        return True

    if is_locked(chat_id, "فایل_حجیم") and file_size and file_size > LARGE_FILE_THRESHOLD_BYTES:
        await delete_locked_message(update, context, "فایل حجیم تو این گروه قفله!")
        return True

    if is_locked(chat_id, "کپشن") and msg.caption:
        await delete_locked_message(update, context, "فرستادن کپشن تو این گروه قفله!")
        return True

    if is_locked(chat_id, "محتوا"):
        await delete_locked_message(update, context, "فرستادن محتوای غیر متنی تو این گروه قفله!")
        return True

    return False


async def handle_media_locks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """هندلر مرکزی برای همه‌ی پیام‌های رسانه‌ای (عکس/ویدیو/ویس/فایل/گیف/آهنگ)."""
    if not update.message:
        return
    if await is_admin(update, context):
        return
    if await check_spam(update, context):
        return
    await check_media_locks(update, context)


async def handle_poll_lock(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return
    if await is_admin(update, context):
        return
    chat_id = update.effective_chat.id
    if is_locked(chat_id, "نظرسنجی") or is_locked(chat_id, "محتوا"):
        await delete_locked_message(update, context, "ساختن نظرسنجی تو این گروه قفله!")


async def handle_edited_message_lock(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """قفل «ویرایش» — اگه روشن باشه، پیامی که ویرایش شده پاک می‌شه."""
    msg = update.edited_message
    if not msg:
        return
    chat_id = msg.chat_id
    if not is_locked(chat_id, "ویرایش"):
        return
    user = msg.from_user
    if user:
        member_role = get_bot_role(chat_id, user.id)
        if member_role or is_creator(user.id):
            return
        try:
            member = await context.bot.get_chat_member(chat_id, user.id)
            if member.status in ("administrator", "creator"):
                return
        except Exception:
            pass
    try:
        await msg.delete()
        await context.bot.send_message(
            chat_id, f"🔒 {user.first_name if user else 'کاربر'} ویرایش پیام تو این گروه قفله، پیامت حذف شد!"
        )
    except Exception:
        pass


# ── تبدیل فونت ──────────────────────────────────────────────────────
FONT_STYLES = {
    "bold":        {"name": "𝗕𝗼𝗹𝗱",          "map": dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789", "𝗔𝗕𝗖𝗗𝗘𝗙𝗚𝗛𝗜𝗝𝗞𝗟𝗠𝗡𝗢𝗣𝗤𝗥𝗦𝗧𝗨𝗩𝗪𝗫𝗬𝗭𝗮𝗯𝗰𝗱𝗲𝗳𝗴𝗵𝗶𝗷𝗸𝗹𝗺𝗻𝗼𝗽𝗾𝗿𝘀𝘁𝘂𝘃𝘄𝘅𝘆𝘇𝟬𝟭𝟮𝟯𝟰𝟱𝟲𝟳𝟴𝟵"))},
    "italic":      {"name": "𝘐𝘵𝘢𝘭𝘪𝘤",        "map": dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz", "𝘈𝘉𝘊𝘋𝘌𝘍𝘎𝘏𝘐𝘑𝘒𝘓𝘔𝘕𝘖𝘗𝘘𝘙𝘚𝘛𝘜𝘝𝘞𝘟𝘠𝘡𝘢𝘣𝘤𝘥𝘦𝘧𝘨𝘩𝘪𝘫𝘬𝘭𝘮𝘯𝘰𝘱𝘲𝘳𝘴𝘵𝘶𝘷𝘸𝘹𝘺𝘻"))},
    "bolditalic":  {"name": "𝑩𝒐𝒍𝒅 𝑰𝒕𝒂𝒍𝒊𝒄",   "map": dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz", "𝑨𝑩𝑪𝑫𝑬𝑭𝑮𝑯𝑰𝑱𝑲𝑳𝑴𝑵𝑶𝑷𝑸𝑹𝑺𝑻𝑼𝑽𝑾𝑿𝒀𝒁𝒂𝒃𝒄𝒅𝒆𝒇𝒈𝒉𝒊𝒋𝒌𝒍𝒎𝒏𝒐𝒑𝒒𝒓𝒔𝒕𝒖𝒗𝒘𝒙𝒚𝒛"))},
    "mono":        {"name": "𝙼𝚘𝚗𝚘",           "map": dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789", "𝙰𝙱𝙲𝙳𝙴𝙵𝙶𝙷𝙸𝙹𝙺𝙻𝙼𝙽𝙾𝙿𝚀𝚁𝚂𝚃𝚄𝚅𝚆𝚇𝚈𝚉𝚊𝚋𝚌𝚍𝚎𝚏𝚐𝚑𝚒𝚋𝚔𝚕𝚖𝚗𝚘𝚙𝚚𝚛𝚜𝚝𝚞𝚟𝚠𝚡𝚢𝚣𝟶𝟷𝟸𝟹𝟺𝟻𝟼𝟽𝟾𝟿"))},
    "script":      {"name": "𝓢𝓬𝓻𝓲𝓹𝓽",        "map": dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz", "𝓐𝓑𝓒𝓓𝓔𝓕𝓖𝓗𝓘𝓙𝓚𝓛𝓜𝓝𝓞𝓟𝓠𝓡𝓢𝓣𝓤𝓥𝓦𝓧𝓨𝓩𝓪𝓫𝓬𝓭𝓮𝓯𝓰𝓱𝓲𝓳𝓴𝓵𝓶𝓷𝓸𝓹𝓺𝓻𝓼𝓽𝓾𝓿𝔀𝔁𝔂𝔃"))},
    "double":      {"name": "𝔻𝕠𝕦𝕓𝕝𝕖",        "map": dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789", "𝔸𝔹ℂ𝔻𝔼𝔽𝔾ℍ𝕀𝕁𝕂𝕃𝕄ℕ𝕆ℙℚℝ𝕊𝕋𝕌𝕍𝕎𝕏𝕐ℤ𝕒𝕓𝕔𝕕𝕖𝕗𝕘𝕙𝕚𝕛𝕜𝕝𝕞𝕟𝕠𝕡𝕢𝕣𝕤𝕥𝕦𝕧𝕨𝕩𝕪𝕫𝟘𝟙𝟚𝟛𝟜𝟝𝟞𝟟𝟠𝟡"))},
    "fraktur":     {"name": "𝔉𝔯𝔞𝔨𝔱𝔲𝔯",       "map": dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz", "𝔄𝔅ℭ𝔇𝔈𝔉𝔊ℌℑ𝔍𝔎𝔏𝔐𝔑𝔒𝔓𝔔ℜ𝔖𝔗𝔘𝔙𝔚𝔛𝔜ℨ𝔞𝔟𝔠𝔡𝔢𝔣𝔤𝔥𝔦𝔧𝔨𝔩𝔪𝔫𝔬𝔭𝔮𝔯𝔰𝔱𝔲𝔳𝔴𝔵𝔶𝔷"))},
    "bubble":      {"name": "Ⓑⓤⓑⓑⓛⓔ",        "map": dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789", "ⒶⒷⒸⒹⒺⒻⒼⒽⒾⒿⓀⓁⓂⓃⓄⓅⓆⓇⓈⓉⓊⓋⓌⓍⓎⓏⒶⒷⒸⒹⒺⒻⒼⒽⒾⒿⓀⓁⓂⓃⓄⓅⓆⓇⓈⓉⓊⓋⓌⓍⓎⓏ⓪①②③④⑤⑥⑦⑧⑨"))},
    "square":      {"name": "🅂🅀🅄🄰🅁🄴",      "map": dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz", "🄰🄱🄲🄳🄴🄵🄶🄷🄸🄹🄺🄻🄼🄽🄾🄿🅀🅁🅂🅃🅄🅅🅆🅇🅈🅉🄰🄱🄲🄳🄴🄵🄶🄷🄸🄹🄺🄻🄼🄽🄾🄿🅀🅁🅂🅃🅄🅅🅆🅇🅈🅉"))},
    "small":       {"name": "ˢᵐᵃˡˡ",           "map": dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz", "ᴬᴮᶜᴰᴱᶠᴳᴴᴵᴶᴷᴸᴹᴺᴼᴾQᴿˢᵀᵁᵛᵂˣʸᶻᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖqʳˢᵗᵘᵛʷˣʸᶻ"))},
    "flip":        {"name": "dılɟ",             "map": dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz", "∀qƆpƎℲפHIſʞ˥WNOdQɹSʇn𝥊MXʎZ𝥊qɔpǝɟƃɥᴉɾʞlɯuodbɹsʇnʌʍxʎz"))},
}

FONT_ALIASES = {
    "bold": ["bold", "بولد", "ضخیم", "1", "۱"],
    "italic": ["italic", "ایتالیک", "کج", "2", "۲"],
    "bolditalic": ["bolditalic", "bold italic", "بولد ایتالیک", "3", "۳"],
    "mono": ["mono", "monospace", "مونو", "4", "۴"],
    "script": ["script", "اسکریپت", "5", "۵"],
    "double": ["double", "دوبل", "6", "۶"],
    "fraktur": ["fraktur", "فراکتور", "7", "۷"],
    "bubble": ["bubble", "حبابی", "دایره", "8", "۸"],
    "square": ["square", "مربع", "9", "۹"],
    "small": ["small", "کوچک", "10", "۱۰"],
    "flip": ["flip", "برعکس", "وارونه", "11", "۱۱"],
}

def apply_font(text: str, style_key: str) -> str:
    char_map = FONT_STYLES[style_key]["map"]
    if style_key == "flip":
        return "".join(char_map.get(c, c) for c in reversed(text))
    return "".join(char_map.get(c, c) for c in text)


def find_font_style(query: str) -> str | None:
    """اسم یا شماره‌ی استایل رو به key تبدیل می‌کنه."""
    q = query.strip().lower()
    for key, aliases in FONT_ALIASES.items():
        if q in [a.lower() for a in aliases]:
            return key
    return None


async def font_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """فونت [استایل] [متن] — متن رو با فونت انتخابی تبدیل می‌کنه.
    اگه استایل ننوشتی، لیست همه‌ی فونت‌ها رو نشون می‌ده."""
    args = get_args_from_text(update)
    divider = "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄"

    if not args:
        lines = [
            "✏️ <b>دستور فونت</b>",
            divider,
            "نوشتن: <code>فونت [شماره یا اسم] [متن]</code>",
            "مثال: <code>فونت bold سلام دنیا</code>",
            "مثال: <code>font 1 hello world</code>",
            "",
            "📋 <b>فونت‌های موجود:</b>",
        ]
        for i, (key, style) in enumerate(FONT_STYLES.items(), 1):
            sample = apply_font("Hello", key)
            lines.append(f"  <b>{i}.</b> {style['name']} ← {sample}")
        lines.append(divider)
        lines.append("💡 فقط حروف انگلیسی و اعداد تغییر می‌کنن")
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")
        return

    # اولین آرگومان استایله، بقیه متن
    style_key = find_font_style(args[0])
    if style_key and len(args) >= 2:
        text_to_convert = " ".join(args[1:])
        result = apply_font(text_to_convert, style_key)
        style_name = FONT_STYLES[style_key]["name"]
        await update.message.reply_text(
            f"✏️ {style_name}\n{divider}\n{result}",
        )
    elif style_key and len(args) == 1:
        # استایل داد ولی متن نداد
        await update.message.reply_text(
            f"❌ متن رو هم بنویس!\nمثال: <code>فونت {args[0]} سلام دنیا</code>",
            parse_mode="HTML",
        )
    else:
        # شاید اول استایل ننوشته و مستقیم متن داده — bold رو پیش‌فرض بگیر
        text_to_convert = " ".join(args)
        lines = [
            "❓ کدوم فونت؟ یه عدد یا اسم بنویس:",
            divider,
        ]
        for i, (key, style) in enumerate(FONT_STYLES.items(), 1):
            sample = apply_font(text_to_convert[:8], key)
            lines.append(f"  <b>{i}.</b> {style['name']} ← {sample}")
        lines.append(divider)
        lines.append(f"مثال: <code>فونت 1 {html.escape(text_to_convert[:20])}</code>")
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def handle_messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return

    user = update.effective_user
    chat_id = update.effective_chat.id
    text = update.message.text
    text_lower = text.lower().strip()

    # شمارش پیام و ذخیره اسم واقعی
    # توجه: save_data() رو هر پیام صدا نمی‌زنیم چون نوشتن کامل فایل رو دیسک
    # برای هر پیام، ربات رو زیر بار سنگین و نت ضعیف کند می‌کنه.
    # به‌جاش هر چند پیام یک‌بار batched ذخیره می‌شه (queue_save_data).
    data = get_user_data(chat_id, user.id)
    data["messages"] += 1
    if not data["name"]:
        data["real_name"] = user.first_name
    queue_save_data()

    # چک ادمین برای فیلتر
    admin = await is_admin(update, context)

    # اسپم (قفل «اسپم») — قبل از هر چیز دیگه چک می‌شه
    if not admin and await check_spam(update, context):
        return

    # قفل‌های محتوای متنی (لینک، آیدی، ریپلای، فوروارد، عدد، هشتگ و غیره)
    if not admin and await check_text_locks(update, context):
        return

    # فیلتر کلمات (با تطبیق کلمه‌به‌کلمه، نه substring)
    if not admin:
        words_in_text = set(text_lower.split())
        chat_filtered_words = filtered_words.get(chat_id, set())
        if chat_filtered_words & words_in_text:
            await update.message.delete()
            await context.bot.send_message(
                chat_id,
                f"⚠️ {user.first_name} پیامت حذف شد (کلمه فیلتر شده)."
            )
            return

        # فیلتر پیام‌های کامل (فیلتر شده با ریپلای)
        if text_lower in filtered_phrases.get(chat_id, set()):
            await update.message.delete()
            await context.bot.send_message(
                chat_id,
                f"⚠️ {user.first_name} این پیام فیلتر شده و حذف شد."
            )
            return

        # توجه: فیلتر لینک قبلاً همیشه فعال بود، الان جزو سیستم «قفل» شده
        # (با «قفل لینک» / «آزاد لینک» کنترل می‌شه، چک check_text_locks بالاتر انجام شد)

    # سلام خودکار (بررسی کلمه‌به‌کلمه تا substring اشتباه نزنه)
    text_words = set(re.split(r'[\s،,؛;.!?]+', text_lower))
    if any(greet in text_words for greet in GREETINGS):
        responses = [
            f"سلام {user.first_name} جان! 👋",
            f"هی {user.first_name}! خوبی؟ 😄",
            f"سلام سلام {user.first_name}! 🌟",
            f"درود {user.first_name}! 🙌",
        ]
        await update.message.reply_text(random.choice(responses))
        return

    # پشتیبانی ربات — فقط وقتی دقیقاً عبارت «پشتیبانی ربات» نوشته شده باشه
    if text_lower == SUPPORT_TRIGGER or text_lower.startswith(SUPPORT_TRIGGER + " ") or text_lower.endswith(" " + SUPPORT_TRIGGER) or f" {SUPPORT_TRIGGER} " in text_lower:
        await update.message.reply_text(random.choice(SUPPORT_RESPONSES))
        return

    # واکنش به کلمات کلیدی مختلف (بررسی کلمه‌به‌کلمه تا substring اشتباه نزنه)
    for keyword, responses in KEYWORD_RESPONSES.items():
        # اگه کلمه کلیدی چند کلمه‌ایه (مثل «شب بخیر»)، substring چک می‌کنیم
        # اگه تک‌کلمه‌ایه، باید دقیقاً به‌عنوان کلمه وجود داشته باشه
        if " " in keyword:
            matched = keyword in text_lower
        else:
            matched = keyword in text_words
        if matched:
            response = random.choice(responses)
            # جایگذاری اسم کاربر اگه {name} تو متن بود
            response = response.replace("{name}", html.escape(user.first_name))
            await update.message.reply_text(response, parse_mode="HTML")
            return

    # واکنش به اسم دیس
    if "دیس" in text_lower or "dis" in text_lower:
        await update.message.reply_text(random.choice(DIS_RESPONSES))
        return

    # گاهی (شانس کم) حتی بدون کلمه‌ی خاص یه چیزی بگه تا گروه پرحرف‌تر بشه
    if random.random() < 0.10:
        await update.message.reply_text(random.choice(RANDOM_CHATTER))
        return


async def handle_sticker_filter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """اگه استیکر فیلتر شده باشه (با ریپلای روی استیکر + نوشتن «فیلتر»)
    و فرستنده ادمین نباشه، پیامش حذف می‌شه. همچنین قفل‌های محتوا/اسپم رو هم چک می‌کنه."""
    sticker = update.message.sticker if update.message else None
    chat_id = update.effective_chat.id
    if not sticker:
        return

    if await is_admin(update, context):
        return

    if sticker.file_unique_id in filtered_stickers.get(chat_id, set()):
        user = update.effective_user
        await update.message.delete()
        await context.bot.send_message(
            chat_id,
            f"⚠️ {user.first_name} این استیکر فیلتر شده و حذف شد."
        )
        return

    if await check_spam(update, context):
        return
    await check_media_locks(update, context)


WELCOME_MESSAGES = [
    "🎉 سلام {name} عزیز!\nبه گروه ما خوش اومدی، خوشحالیم که بهمون پیوستی 🤗❤️",
    "👋 {name} جان خوش اومدی!\nامیدواریم اینجا وقت خوبی داشته باشی 🌟✨",
    "🌸 سلام به {name} عزیز!\nاینجا یه جمع باحال داریم، امیدواریم لذت ببری 😄💛",
    "🎊 {name} به جمع ما پیوست!\nخوش اومدی دوست عزیز، اگه سوالی داشتی بپرس 🙌🤖",
    "💫 سلام {name}!\nخوش اومدی، امیدواریم اینجا حالت خوب باشه 😊🌹",
    "✨ {name} جان به گروه ما خوش اومدی!\nامیدواریم حضورت برامون مبارک باشه 🥳🎉",
]

ACTIVATION_PROMPT = (
    "🔒 <b>ربات دیس قفل اضافه شد!</b>\n\n"
    "تا وقتی کسی تو همین گپ کلمه‌ی «<b>فعال</b>» رو نفرسته، "
    "هیچ دستوری (حتی راهنما) کار نمی‌کنه.\n\n"
    f"👑 اولین نفری که بنویسه «<b>{ACTIVATION_WORD}</b>» به‌صورت خودکار "
    "<b>مالک</b> این گروه می‌شه و می‌تونه بعداً مالکیت رو به یکی دیگه منتقل کنه.\n\n"
    "✍️ همین الان بنویس: <b>فعال</b>"
)


async def notify_owner_group_added(update: Update, context: ContextTypes.DEFAULT_TYPE, chat, adder):
    """به سازنده‌ی بات (OWNER_ID) تو پیوی پیام می‌ده که ربات به یه گروه جدید اضافه شده،
    همراه با نام گروه، یوزرنیم/لینک گروه (اگه داشته باشه) و اینکه چه کسی اضافه‌ش کرده."""
    safe_title = html.escape(chat.title or "بدون‌نام")

    if chat.username:
        group_link = f"https://t.me/{chat.username}"
        link_line = f"🔗 یوزرنیم گروه: @{chat.username}\n🔗 لینک: {group_link}"
    else:
        try:
            invite_link = await context.bot.export_chat_invite_link(chat.id)
            link_line = f"🔗 لینک دعوت: {invite_link}\n(گروه خصوصیه و یوزرنیم نداره)"
        except Exception as e:
            logger.warning(f"نشد لینک دعوت گروه {chat.id} رو بگیرم: {e}")
            link_line = "🔗 لینک: نشد بگیرمش (شاید بات هنوز ادمین نیست)"

    if adder:
        adder_username = f"@{adder.username}" if adder.username else "—"
        adder_line = f"👤 اضافه‌کننده: {html.escape(adder.first_name)} ({adder_username})\n🆔 آیدی: <code>{adder.id}</code>"
    else:
        adder_line = "👤 اضافه‌کننده: مشخص نیست"

    text = (
        "🆕 <b>ربات به یه گروه جدید اضافه شد!</b>\n"
        "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄\n"
        f"🏷️ نام گروه: <b>{safe_title}</b>\n"
        f"🆔 آیدی گروه: <code>{chat.id}</code>\n"
        f"{link_line}\n\n"
        f"{adder_line}"
    )
    try:
        await context.bot.send_message(OWNER_ID, text, parse_mode="HTML")
    except Exception as e:
        logger.warning(f"نشد به سازنده ({OWNER_ID}) پیام اطلاع‌رسانی گروه جدید رو بفرستم: {e}")


async def welcome_new_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """خوش‌آمدگویی به عضو جدید + تشخیص اینکه خودِ بات تازه به گروه اضافه شده."""
    result = update.chat_member
    if result is None:
        return

    old_status = result.old_chat_member.status
    new_status = result.new_chat_member.status
    member_user = result.new_chat_member.user

    # خودِ بات تازه به گروه اضافه شده => گروه قفل می‌شه، پیام راهنما فرستاده می‌شه
    # و به سازنده‌ی بات تو پیوی خبر داده می‌شه
    if member_user.id == context.bot.id and old_status in ("left", "kicked") and new_status in ("member", "administrator"):
        chat_id = result.chat.id
        activated_chats.discard(chat_id)  # هر بار اضافه شدنِ دوباره هم باید قفل باشه
        adder = result.from_user
        group_info[chat_id] = {
            "title": result.chat.title or "بدون‌نام",
            "adder_name": adder.first_name if adder else None,
            "adder_username": adder.username if adder else None,
            "adder_id": adder.id if adder else None,
        }
        save_data()
        await context.bot.send_message(chat_id, ACTIVATION_PROMPT, parse_mode="HTML")
        await notify_owner_group_added(update, context, result.chat, result.from_user)
        return

    # فقط وقتی کاربر عادی جدید وارد گروه میشه
    if old_status in ("left", "kicked") and new_status == "member":
        name = member_user.first_name
        msg = random.choice(WELCOME_MESSAGES).format(name=name)
        # اگه اولین باره توی ربات هست، ۱۰۰۰۰ سکه بهش بده
        get_coins(member_user.id)  # این تابع خودش سکه رو مقداردهی اولیه می‌کنه
        chat_id = result.chat.id
        # سعی کن عکس گروه رو پیدا و ارسال کنی
        try:
            chat_obj = await context.bot.get_chat(chat_id)
            photo = chat_obj.photo
            if photo:
                # عکس گروه رو با file_id بزرگ بفرست
                file = await context.bot.get_file(photo.big_file_id)
                await context.bot.send_photo(
                    chat_id,
                    photo=file.file_id,
                    caption=msg,
                )
            else:
                await context.bot.send_message(chat_id, msg)
        except Exception:
            # اگه نشد (مثلاً دسترسی نبود)، فقط متن بفرست
            await context.bot.send_message(chat_id, msg)


async def activation_gate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دروازه‌ی ورودی همه‌ی پیام‌های گروه: تا گروه فعال نشده،
    هیچ هندلر دیگه‌ای (دستورها، فیلتر، آمار و...) اجرا نمی‌شه.
    فقط سازنده‌ی اصلی بات از این محدودیت معافه."""
    chat = update.effective_chat
    user = update.effective_user
    message = update.message

    if not chat or chat.type not in ("group", "supergroup"):
        return  # قفل فقط مخصوص گروه‌هاست، تو پیوی محدودیتی نیست

    if not user or is_creator(user.id):
        return  # سازنده‌ی اصلی همیشه معافه

    if is_chat_activated(chat.id):
        return  # گروه از قبل فعال شده، کاری لازم نیست

    # گروه هنوز فعال نشده - فقط کلمه‌ی «فعال» قابل پردازشه
    text = (message.text or "").strip() if message else ""
    if text == ACTIVATION_WORD:
        bot_roles.setdefault(chat.id, {})[user.id] = "مالک"
        activated_chats.add(chat.id)
        save_data()
        safe_name = html.escape(user.first_name)
        await context.bot.send_message(
            chat.id,
            f"✅ گروه فعال شد!\n👑 {safe_name} از همین الان <b>مالک</b> این گروهه.\n"
            "مالکیت قابل انتقاله: کافیه روی پیام یه نفر ریپلای کنی و بنویسی «مالک».",
            parse_mode="HTML",
        )
        raise ApplicationHandlerStop

    # هر پیام دیگه‌ای تا فعال نشدن گروه نادیده گرفته می‌شه (بدون اسپم کردن گروه)
    raise ApplicationHandlerStop


async def remember_chat_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """هر گروهی که بات توش پیام می‌بینه رو یادش می‌مونه (تو فایل ذخیره می‌شه)
    تا دفعه‌ی بعد که روشن شد بتونه پیام «فعال شد» رو همونجا بفرسته."""
    chat = update.effective_chat
    if chat and chat.type in ("group", "supergroup"):
        remember_chat(chat.id)
        # عنوان گروه رو همیشه به‌روز نگه دار؛ اگه گروه قدیمیه و اطلاعاتی
        # ازش نداریم (قبل از این آپدیت اضافه شده بوده)، یه رکورد حداقلی بساز.
        info = group_info.setdefault(chat.id, {
            "title": chat.title or "بدون‌نام",
            "adder_name": None,
            "adder_username": None,
            "adder_id": None,
        })
        if info.get("title") != (chat.title or "بدون‌نام"):
            info["title"] = chat.title or "بدون‌نام"
            queue_save_data()


async def on_startup(app: Application):
    """وقتی بات روشن میشه و به تلگرام وصل میشه، تو همه‌ی گروه‌هایی که
    قبلاً توشون فعال بوده، اعلام می‌کنه که فعال شد."""
    for chat_id in list(known_chats):
        try:
            await app.bot.send_message(chat_id, "✅ ربات فعال شد!")
        except Exception as e:
            logger.warning(f"نشد پیام فعال‌سازی به {chat_id} ارسال شه: {e}")


async def on_shutdown(app: Application):
    """وقتی بات داره خاموش می‌شه (مثلاً با Ctrl+C یا کشتن پروسس)،
    تو همه‌ی گروه‌هایی که می‌شناسه اعلام می‌کنه که خاموش شد."""
    for chat_id in list(known_chats):
        try:
            await app.bot.send_message(chat_id, "🔴 ربات خاموش شد!")
        except Exception as e:
            logger.warning(f"نشد پیام خاموش‌شدن به {chat_id} ارسال شه: {e}")


# ── main ───────────────────────────────────────────────

async def private_welcome_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """وقتی کاربر برای اولین بار ربات رو در پیوی باز می‌کنه (قبل از /start)
    یه پیام خوش‌آمدگویی معرفی ربات می‌فرسته."""
    result = update.my_chat_member
    if not result:
        return

    # فقط پیوی — نه گروه
    if result.chat.type != "private":
        return

    old_status = result.old_chat_member.status
    new_status = result.new_chat_member.status

    # کاربر ربات رو برای اولین بار استارت زده (یا آنبلاک کرده)
    if old_status in ("kicked", "left") and new_status == "member":
        user = result.from_user
        safe_name = html.escape(user.first_name)
        bot_username = context.bot.username

        text = (
            f"👋 سلام <b>{safe_name}</b> عزیز!\n\n"
            "🤖 من <b>دیس</b> هستم، ربات مدیریت گروه!\n\n"
            "━━━━━━━━━━━━━━━━━\n\n"
            "✨ <b>چیکار می‌تونم برات بکنم؟</b>\n\n"
            "🛡️ مدیریت کامل گروه (بن، سکوت، اخطار)\n"
            "📊 آمار اعضا و فعالیت گروه\n"
            "🚫 فیلتر کلمات و استیکرهای ناخواسته\n"
            "👑 سیستم رتبه‌بندی (مالک، ادمین ویژه، ادمین)\n"
            "🎮 سرگرمی (فال، چالش، تاس، دعا)\n"
            "💰 قیمت لحظه‌ای دلار\n\n"
            "━━━━━━━━━━━━━━━━━\n\n"
            "برای شروع دکمه‌ی زیر رو بزن یا /start رو تایپ کن 👇"
        )

        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("🚀 شروع کن!", callback_data="go_start")],
        ])

        await context.bot.send_message(
            result.chat.id,
            text,
            parse_mode="HTML",
            reply_markup=keyboard,
        )


async def go_start_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دکمه‌ی «شروع کن!» تو پیام خوش‌آمدگویی اولیه."""
    query = update.callback_query
    await query.answer()
    user = query.from_user
    bot_username = context.bot.username
    safe_name = html.escape(user.first_name)

    ascii_logo = (
        "██████╗ ██╗███████╗\n"
        "██╔══██╗██║██╔════╝\n"
        "██║  ██║██║███████╗\n"
        "██║  ██║██║╚════██║\n"
        "██████╔╝██║███████║\n"
        "╚═════╝ ╚═╝╚══════╝"
    )

    text = (
        f"<pre>{ascii_logo}</pre>\n"
        f"🌹 سلام {safe_name}\n\n"
        "به مرکز کنترل <b>دیس</b> خوش اومدی!\n\n"
        "🎯 وضعیت ربات: <b>آنلاین</b> 🟢\n"
        "⚡️ پینگ: <b>عالی</b>\n"
        "🛡️ امنیت: <b>فعال</b>\n"
        "🔧 مدیریت: <b>آماده</b>\n\n"
        "برای شروع روی دکمه‌های زیر کلیک کن 👇"
    )

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ افزودن به گروه", url=f"https://t.me/{bot_username}?startgroup=true")],
        [
            InlineKeyboardButton("📋 راهنما", callback_data="show_help"),
            InlineKeyboardButton("👤 سازنده", url=f"https://t.me/{OWNER_USERNAME.lstrip('@')}"),
        ],
        [InlineKeyboardButton("🔑 راهنما فعال‌سازی", callback_data="activation_guide")],
        [InlineKeyboardButton("🛠️ ادمین کمکی", url=f"https://t.me/{ASSISTANT_ADMIN_USERNAME.lstrip('@')}")],
        *build_owner_extra_row(user.id),
    ])

    await query.message.reply_text(text, reply_markup=keyboard, parse_mode="HTML")


async def owner_groups_count_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دکمه‌ی شیشه‌ای ویژه‌ی سازنده: تعداد گروه‌هایی که ربات عضوشونه، به همراه
    اسم هر گروه و کسی که ربات رو اضافه کرده. فقط OWNER_ID اجازه‌ی استفاده داره."""
    query = update.callback_query
    if not is_creator(query.from_user.id):
        await query.answer("⛔️ این دکمه فقط مخصوص سازنده‌ست!", show_alert=True)
        return

    await query.answer()

    count = len(known_chats)
    if count == 0:
        await query.message.reply_text("📊 ربات الان تو هیچ گروهی عضو نیست.")
        return

    lines = [f"📊 <b>ربات تو {count} گروه عضوه:</b>\n┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄"]
    for chat_id in sorted(known_chats):
        info = group_info.get(chat_id, {})
        title = html.escape(info.get("title") or "بدون‌نام")
        adder_name = info.get("adder_name")
        adder_username = info.get("adder_username")
        adder_id = info.get("adder_id")
        if adder_name:
            uname_part = f" (@{adder_username})" if adder_username else ""
            adder_text = f"{html.escape(adder_name)}{uname_part} — <code>{adder_id}</code>"
        else:
            adder_text = "نامشخص (قبل از فعال شدن این قابلیت اضافه شده)"
        lines.append(
            f"\n🏷️ <b>{title}</b>\n🆔 <code>{chat_id}</code>\n👤 اضافه‌کننده: {adder_text}"
        )

    text = "\n".join(lines)
    # تلگرام پیام‌های بالای ۴۰۹۶ کاراکتر رو رد می‌کنه؛ اگه طولانی بود تیکه‌تیکه بفرست
    chunk = ""
    for line in lines:
        if len(chunk) + len(line) > 3500:
            await query.message.reply_text(chunk, parse_mode="HTML")
            chunk = ""
        chunk += line + "\n"
    if chunk.strip():
        await query.message.reply_text(chunk, parse_mode="HTML")


async def owner_startup_broadcast_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دکمه‌ی «فعال کردن ربات» تو پنل سازنده: به همه‌ی گروه‌ها پیام «✅ ربات فعال شد!» می‌فرسته.
    فقط برای اعلام دستی (مثلاً بعد از یه وقفه‌ی کوتاه) - خودِ روشن شدن ربات نیازی به این دکمه نداره
    چون موقع استارت شدن پروسه خودکار این پیام فرستاده می‌شه."""
    query = update.callback_query
    if not is_creator(query.from_user.id):
        await query.answer("⛔️ این دکمه فقط مخصوص سازنده‌ست!", show_alert=True)
        return
    await query.answer()
    await query.message.reply_text("🟢 در حال اعلام به همه‌ی گروه‌ها...")

    sent, failed = 0, 0
    for chat_id in list(known_chats):
        try:
            await context.bot.send_message(chat_id, "✅ ربات فعال شد!")
            sent += 1
        except Exception as e:
            failed += 1
            logger.warning(f"نشد پیام فعال‌سازی به {chat_id} ارسال شه: {e}")

    await query.message.reply_text(f"✅ انجام شد. ارسال موفق: {sent} | ناموفق: {failed}")


async def owner_shutdown_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دکمه‌ی «خاموش کردن ربات» تو پنل سازنده - قبل از خاموش کردن واقعی، تأیید می‌گیره."""
    query = update.callback_query
    if not is_creator(query.from_user.id):
        await query.answer("⛔️ این دکمه فقط مخصوص سازنده‌ست!", show_alert=True)
        return
    await query.answer()

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ بله، خاموش کن", callback_data="owner_shutdown_execute"),
            InlineKeyboardButton("❌ انصراف", callback_data="owner_shutdown_cancel"),
        ],
    ])
    await query.message.reply_text(
        "⚠️ مطمئنی می‌خوای ربات رو ببری تو حالت بروزرسانی؟\n"
        "به همه‌ی گروه‌ها پیام «ربات دیس در حال بروز رسانی است، تماس با پشتیبانی» فرستاده می‌شه و ربات خاموش می‌شه.",
        reply_markup=keyboard,
    )


async def owner_shutdown_cancel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """انصراف از خاموش کردن ربات."""
    query = update.callback_query
    if not is_creator(query.from_user.id):
        await query.answer("⛔️ این دکمه فقط مخصوص سازنده‌ست!", show_alert=True)
        return
    await query.answer("لغو شد ✅")
    await query.message.edit_text("✅ خاموش کردن لغو شد، ربات روشن می‌مونه.")


async def owner_shutdown_execute_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """اجرای واقعی: به همه‌ی گروه‌ها خبر «در حال بروزرسانی» می‌ده و بعد پروسه رو می‌بنده."""
    query = update.callback_query
    if not is_creator(query.from_user.id):
        await query.answer("⛔️ این دکمه فقط مخصوص سازنده‌ست!", show_alert=True)
        return
    await query.answer()
    await query.message.edit_text("🛠 در حال اعلام بروزرسانی به همه‌ی گروه‌ها...")

    UPDATE_MESSAGE = "🛠 ربات دیس در حال بروز رسانی است، تماس با پشتیبانی."

    for chat_id in list(known_chats):
        try:
            await context.bot.send_message(chat_id, UPDATE_MESSAGE)
        except Exception as e:
            logger.warning(f"نشد پیام بروزرسانی به {chat_id} ارسال شه: {e}")

    await query.message.reply_text("✅ پیام به همه‌ی گروه‌ها فرستاده شد. ربات الان خاموش می‌شه.")
    os._exit(0)  # خاموش کردن فوری پروسه (بدون فراخوانی دوباره‌ی on_shutdown)


async def global_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    """هر خطایی تو هر هندلری که قبلاً جایی گرفته نشده بود رو لاگ می‌کنه
    و در صورت امکان به کاربر تو همون چت اطلاع می‌ده، که هیچ‌وقت بات «بی‌صدا» نخوابه."""
    logger.error(f"خطای گرفته‌نشده: {context.error}", exc_info=context.error)
    try:
        if isinstance(update, Update) and update.effective_chat:
            await context.bot.send_message(
                update.effective_chat.id,
                f"❌ یه خطا پیش اومد و دستور اجرا نشد:\n<code>{html.escape(str(context.error))}</code>",
                parse_mode="HTML",
            )
    except Exception:
        pass


def main():
    # تنظیمات شبکه‌ی بهینه برای جواب‌دهی سریع‌تر حتی با نت ضعیف:
    # - connect_timeout/read_timeout کوتاه‌تر => اگه یه درخواست گیر کرد زود fail/retry می‌شه
    # - pool_timeout/connection_pool_size بالاتر => چند درخواست همزمان بدون صف معطلی
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .connect_timeout(7)
        .read_timeout(20)
        .write_timeout(20)
        .pool_timeout(10)
        .connection_pool_size(64)
        .get_updates_connect_timeout(7)
        .get_updates_read_timeout(35)
        .concurrent_updates(True)  # پیام‌های مختلف رو هم‌زمان پردازش کن، یکی منتظر دیگری نمونه
        .post_init(on_startup)
        .post_shutdown(on_shutdown)
        .build()
    )
    app.add_error_handler(global_error_handler)

    # دروازه‌ی فعال‌سازی گروه: باید قبل از مطلقاً همه‌ی هندلرهای دیگه اجرا بشه
    # (group=-2 یعنی حتی زودتر از remember_chat_handler که group=-1 داره)
    # تا وقتی گروه فعال نشده، هیچ دستور دیگه‌ای پردازش نمی‌شه.
    app.add_handler(MessageHandler(filters.ALL, activation_gate), group=-2)

    # دستورات انگلیسی (این‌ها استاندارد تلگرامن، با CommandHandler مشکلی ندارن)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(show_help_callback, pattern="^show_help$"))
    app.add_handler(CallbackQueryHandler(activation_guide_callback, pattern="^activation_guide$"))
    app.add_handler(CallbackQueryHandler(back_to_start_callback, pattern="^back_to_start$"))
    app.add_handler(CallbackQueryHandler(coins_refresh_callback, pattern="^coins_refresh$"))
    app.add_handler(CallbackQueryHandler(coins_goto_shop_callback, pattern="^coins_goto_shop$"))
    app.add_handler(CallbackQueryHandler(coins_goto_pet_callback, pattern="^coins_goto_pet$"))
    app.add_handler(CallbackQueryHandler(coins_goto_inventory_callback, pattern="^coins_goto_inventory$"))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("font", font_command))
    app.add_handler(CommandHandler("ban", ban_user))
    app.add_handler(CommandHandler("unban", unban_user))
    app.add_handler(CommandHandler("mute", mute_user))
    app.add_handler(CommandHandler("unmute", unmute_user))
    app.add_handler(CommandHandler("del", delete_message))
    app.add_handler(CommandHandler("warn", warn_user))

    # سکوت با مدت دقیقه: ریپلای + نوشتن «سکوت [عدد]» (عدد فارسی یا انگلیسی)
    # این باید قبل از دستور عادیِ «سکوت» ثبت بشه وگرنه «سکوت ۲» رو هم دستور عادی قاپ می‌زنه
    app.add_handler(
        MessageHandler(
            filters.REPLY & filters.Regex(r"^سکوت\s*[0-9۰-۹]+\s*$"),
            mute_duration_handler,
        )
    )

    # هدیه‌ی سکه: ریپلای + نوشتن «گیفت سکه [عدد]»
    app.add_handler(
        MessageHandler(
            filters.REPLY & filters.Regex(r"^گیفت\s+سکه\s*[0-9۰-۹]+\s*$"),
            gift_coins,
        )
    )

    # حذف سکه: ریپلای + نوشتن «حذف سکه [عدد]»
    # باید قبل از پترن عمومیِ «حذف» (حذف پیام) ثبت بشه وگرنه اون قاپش می‌زنه
    app.add_handler(
        MessageHandler(
            filters.REPLY & filters.Regex(r"^حذف\s+سکه\s*[0-9۰-۹]+\s*$"),
            remove_coins,
        )
    )

    # حذف پت: نوشتن «حذف پت» (کاربر عادی فقط ۲ بار، سازنده نامحدود؛
    # سازنده با ریپلای می‌تونه پت هرکسی رو حذف کنه)
    # باید قبل از پترن عمومیِ «حذف» (حذف پیام) ثبت بشه وگرنه اون قاپش می‌زنه
    app.add_handler(
        MessageHandler(
            filters.Regex(r"^حذف\s+پت\s*$"),
            delete_pet,
        )
    )

    # دستورات فارسی - چون تلگرام فقط حروف لاتین/عدد/آندرلاین رو در نام
    # دستور قبول می‌کنه، اینجا با MessageHandler + Regex پیاده‌سازی می‌شن.
    persian_commands = {
        r"^ساعت(\s|$)": get_time,
        r"^تاریخ(\s|$)": get_date,
        r"^لیست[_ ]ادمین(\s|$)": list_roles,
        r"^برکناری(\s|$)": demote_handler,
        r"^بن(\s|$)": ban_user,
        r"^رفع[_ ]بن(\s|$)": unban_user,
        r"^سیک(\s|$)": ban_user,
        r"^حذف[_ ]سیک(\s|$)": unban_user,
        r"^سکوت(\s|$)": mute_user,
        r"^رفع[_ ]سکوت(\s|$)": unmute_user,
        r"^حذف[_ ]سکوت(\s|$)": unmute_user,
        r"^لیست[_ ]سکوت(\s|$)": list_muted,
        r"^حذف(\s|$)": delete_message,
        r"^اخطار(\s|$)": warn_user,
        r"^فیلتر(\s|$)": add_filter,
        r"^رفع[_ ]فیلتر(\s|$)": remove_filter,
        r"^لیست[_ ]فیلتر(\s|$)": list_filters,
        r"^[آا]مار[_ ]کاربر(\s|$)": user_stats_cmd,
        r"^وضعیت[_ ]گپ(\s|$)": group_stats,
        r"^[آا]مار[_ ]گروه(\s|$)": group_stats,
        r"^[آا]مار(?![_ ]?(گروه|کاربر))(\s|$)": my_stats,
        r"^لقب(\s|$)": set_title,
        r"^اسم(\s|$)": set_name,
        r"^راهنما(\s|$)": help_command,
        r"^فال(\s|$)": fal,
        r"^چالش(\s|$)": challenge,
        r"^حقیقت(\s|$)": truth_command,
        r"^شجاعت(\s|$)": dare_command,
        r"^تاس(\s|$)": dice,
        r"^دعا(\s|$)": dua,
        r"^خطبه(\s|$)": khotba,
        r"^دلار(\s|$)": dollar_price,
        # فعال/غیرفعال‌سازی دستورات تو هر گروه (فقط سازنده/مالک/ادمین‌ویژه)
        r"^غیرفعال(\s|$)": disable_command_cmd,
        r"^فعال\s+\S": enable_command_cmd,
        r"^لیست[_ ]دستورات(\s|$)": list_toggle_status,
        # بازی‌های شرط‌بندی
        r"^سنگ\s+[0-9۰-۹]+": game_rps,
        r"^کاغذ\s+[0-9۰-۹]+": game_rps,
        r"^قیچی\s+[0-9۰-۹]+": game_rps,
        r"^زوج\s+[0-9۰-۹]+": game_even_odd,
        r"^فرد\s+[0-9۰-۹]+": game_even_odd,
        r"^کلمه\s+[0-9۰-۹]+": game_word,
        r"^سوال[_ ]سخت\s+[0-9۰-۹]+": trivia_question,
        r"^سکه(\s|$)": show_coins,
        r"^فروشگاه?(\s|$)": shop_display,
        r"^خرید(\s|$)": buy_item,
        r"^پت(\s|$)": pet_status,
        r"^کیف(\s|$)": show_inventory,
        r"^فونت(\s|$)": font_command,
        # سیستم قفل محتوا — رجکس امن: فقط با کلمه‌ی تنها یا + نام معتبر فعال می‌شه
        r"^لیست[_ ]قفل(\s|$)": list_locks_cmd,
        _build_lock_command_pattern("قفل"): lock_item_cmd,
        _build_lock_command_pattern("آزاد"): unlock_item_cmd,
        # سیستم تم گروه — همون قاعده‌ی امنِ «لیست[_ ]X»
        r"^لیست[_ ]تم(\s|$)": list_theme_cmd,
        r"^تنظیم[_ ]تم(\s|$)": set_theme_cmd,
    }
    for pattern, handler_func in persian_commands.items():
        app.add_handler(MessageHandler(filters.Regex(pattern), handler_func))

    # دستورات رتبه‌بندی
    app.add_handler(MessageHandler(filters.Regex(r"^font(\s|$)"), font_command))
    app.add_handler(MessageHandler(filters.Regex(r"^نقش_من(\s|$)"), my_role))
    app.add_handler(MessageHandler(filters.Regex(r"^لیست[_ ]رتبه(\s|$)"), list_roles))

    # ارتقای رتبه: ریپلای + نوشتن دقیقاً «ادمین» یا «ادمین ویژه» یا «مالک»
    app.add_handler(
        MessageHandler(
            filters.REPLY & filters.Regex(r"^(مالک|ادمین ویژه|ادمین)$"),
            promote_handler,
        )
    )

    # یادآوری گروه‌ها (برای پیام «فعال شد» موقع روشن شدن بات)
    # تو گروه جدای ۱- اضافه شده تا با بقیه دستورها تداخل نکنه و همیشه اجرا بشه
    app.add_handler(MessageHandler(filters.ALL, remember_chat_handler), group=-1)

    # هندلر پیام‌های معمولی (باید آخر از همه اضافه شه)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, check_word_guess), group=1)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, check_trivia_answer), group=1)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_messages))
    app.add_handler(MessageHandler(filters.Sticker.ALL, handle_sticker_filter))

    # قفل‌های محتوای رسانه‌ای (عکس/ویدیو/ویس/فایل/گیف/آهنگ) + فایل‌حجیم/کپشن/محتوا
    app.add_handler(MessageHandler(
        filters.PHOTO | filters.VIDEO | filters.VOICE | filters.Document.ALL
        | filters.ANIMATION | filters.AUDIO,
        handle_media_locks,
    ))
    # قفل «نظرسنجی»
    app.add_handler(MessageHandler(filters.POLL, handle_poll_lock))
    # قفل «ویرایش» — پیام‌های ویرایش‌شده
    app.add_handler(MessageHandler(filters.UpdateType.EDITED_MESSAGE, handle_edited_message_lock))

    # دکمه‌های شیشه‌ای «لیست قفل»
    app.add_handler(CallbackQueryHandler(lock_toggle_callback, pattern=r"^lock_toggle:"))
    app.add_handler(CallbackQueryHandler(lock_close_callback, pattern="^lock_close$"))
    app.add_handler(CallbackQueryHandler(theme_select_callback, pattern=r"^theme_select:"))

    print("ربات دیس داره اجرا میشه... 🤖")
    app.add_handler(ChatMemberHandler(welcome_new_member, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(ChatMemberHandler(private_welcome_handler, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(CallbackQueryHandler(go_start_callback, pattern="^go_start$"))
    app.add_handler(CallbackQueryHandler(owner_groups_count_callback, pattern="^owner_groups_count$"))
    app.add_handler(CallbackQueryHandler(owner_startup_broadcast_callback, pattern="^owner_startup_broadcast$"))
    app.add_handler(CallbackQueryHandler(owner_shutdown_confirm_callback, pattern="^owner_shutdown_confirm$"))
    app.add_handler(CallbackQueryHandler(owner_shutdown_cancel_callback, pattern="^owner_shutdown_cancel$"))
    app.add_handler(CallbackQueryHandler(owner_shutdown_execute_callback, pattern="^owner_shutdown_execute$"))
    app.run_polling(
        allowed_updates=["message", "edited_message", "chat_member", "my_chat_member", "callback_query"],
        poll_interval=0.3,  # هر ۰.۳ ثانیه چک کن، نه پیش‌فرض که کندتره
        timeout=10,         # long-polling کوتاه‌تر => زودتر دوباره وصل می‌شه اگه نت قطع شد
        drop_pending_updates=False,
    )


if __name__ == "__main__":
    main()

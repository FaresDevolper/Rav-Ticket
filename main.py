import io
import os
import re
import time
import asyncio
import traceback

import aiohttp
import discord
from aiohttp import web
from discord import app_commands
from discord.ext import commands
from motor.motor_asyncio import AsyncIOMotorClient

# ملف preview.py غير موجود في المستودع؛ نوفر بديلًا داخليًا حتى لا يتوقف البوت عند الاستيراد.
try:
    from preview import render_preview
except ModuleNotFoundError as exc:
    if exc.name != "preview":
        raise

    from PIL import Image, ImageDraw, ImageFont

    def render_preview(role_name, role_color, member_name, avatar_bytes=None, icon_bytes=None):
        """ينشئ صورة معاينة للرول ويرجعها بصيغة PNG."""
        width, height = 900, 260
        background = (30, 29, 43)
        panel = (43, 41, 64)
        muted = (174, 170, 204)
        accent = tuple((role_color >> shift) & 255 for shift in (16, 8, 0))
        if accent == (0, 0, 0):
            accent = (163, 161, 209)

        image = Image.new("RGB", (width, height), background)
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((18, 18, width - 18, height - 18), radius=28, fill=panel)
        draw.rounded_rectangle((18, 18, 30, height - 18), radius=6, fill=accent)

        font_paths = (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/dejavu/DejaVuSans.ttf",
            "C:/Windows/Fonts/arial.ttf",
        )

        def load_font(size):
            for path in font_paths:
                try:
                    return ImageFont.truetype(path, size)
                except OSError:
                    continue
            return ImageFont.load_default()

        title_font = load_font(34)
        body_font = load_font(23)
        small_font = load_font(17)

        def shaped(text):
            text = str(text or "")
            try:
                import arabic_reshaper
                from bidi.algorithm import get_display
                return get_display(arabic_reshaper.reshape(text))
            except Exception:
                return text

        def paste_circle(raw, box):
            if not raw:
                return
            try:
                import io
                source = Image.open(io.BytesIO(raw)).convert("RGBA")
                size = (box[2] - box[0], box[3] - box[1])
                source.thumbnail(size, Image.Resampling.LANCZOS)
                layer = Image.new("RGBA", size, (0, 0, 0, 0))
                x = (size[0] - source.width) // 2
                y = (size[1] - source.height) // 2
                layer.alpha_composite(source, (x, y))
                mask = Image.new("L", size, 0)
                ImageDraw.Draw(mask).ellipse((0, 0, size[0] - 1, size[1] - 1), fill=255)
                image.paste(layer, (box[0], box[1]), mask)
            except Exception:
                pass

        draw.ellipse((66, 70, 190, 194), fill=(59, 56, 82))
        paste_circle(avatar_bytes, (68, 72, 188, 192))

        if icon_bytes:
            draw.rounded_rectangle((220, 76, 286, 142), radius=16, fill=(59, 56, 82))
            try:
                icon = Image.open(io.BytesIO(icon_bytes)).convert("RGBA")
                icon.thumbnail((52, 52), Image.Resampling.LANCZOS)
                image.paste(icon, (227, 83), icon)
            except Exception:
                pass

        draw.text((316, 72), shaped(role_name), font=title_font, fill=(248, 247, 255))
        draw.text((316, 126), shaped(member_name), font=body_font, fill=muted)
        draw.rounded_rectangle((316, 178, 520, 218), radius=12, fill=accent)
        draw.text((334, 187), f"#{role_color:06X}", font=small_font, fill=(255, 255, 255))
        output = io.BytesIO()
        image.save(output, format="PNG", optimize=True)
        return output.getvalue()


# ══════════════════════════════════════════════
#  الإعدادات (من Environment Variables أو ملف داخل الخادم)
# ══════════════════════════════════════════════
TOKEN = (os.getenv("TOKEN") or "").strip()
MONGO_URI = (os.getenv("MONGO_URI") or "").strip()
if not TOKEN:
    TOKEN = ""  # ضع التوكن الجديد هنا بين علامتي التنصيص (داخل Wispbyte فقط وليس في GitHub)
if not MONGO_URI:
    MONGO_URI = ""  # ضع رابط MongoDB الجديد هنا بين علامتي التنصيص (داخل Wispbyte فقط وليس في GitHub)


def env_int(name: str) -> int:
    """يقرأ رقم من المتغيرات ويرجع 0 إذا كان فاضي أو غلط"""
    raw = (os.getenv(name) or "").strip()
    return int(raw) if raw.isdigit() else 0


EDIT_CHANNEL_ID = 1563973619447628016           # روم أمر تعديل
LOG_CHANNEL_ID = 1576101553847402616            # روم اللوق
ZONE_TOP_ROLE_ID = 1576315397680926730          # فاصل أعلى منطقة الرولات الخاصة
ZONE_BOTTOM_ROLE_ID = 1576315504694534457       # فاصل أسفل المنطقة
MAX_NAME_LEN = 32
BANNED_WORDS = [w.strip().lower() for w in os.getenv("BANNED_WORDS", "").split(",") if w.strip()]
BRAND_COLOR = 0xA3A1D1

# صاحب البوت : مسموح له بكل شيء (يتجاوز القيود والكولداون وشرط التاق وحد المشاركة)
OWNER_IDS = {912349519990095892}

# نمط اللوحة: v2 = بطاقة حديثة (Components V2)  |  embed = إيمبد (النمط القديم)
PANEL_STYLE = (os.getenv("PANEL_STYLE") or "v2").strip().lower()
V2 = (PANEL_STYLE != "embed" and hasattr(discord.ui, "LayoutView")
      and hasattr(discord.ui, "MediaGallery") and hasattr(discord, "MediaGalleryItem"))
IMAGE_NAME = "preview.png"
IMAGE_URL = f"attachment://{IMAGE_NAME}"
BaseView = discord.ui.LayoutView if V2 else discord.ui.View
GRADIENT_SUPPORTED = hasattr(discord.Role, "secondary_colour")  # التدرج يحتاج discord.py 2.6 أو أعلى

# صلاحيات خطيرة: أي رول فيها ما ينربط ولا ينعدل
DANGEROUS = discord.Permissions(
    administrator=True, manage_guild=True, manage_roles=True, manage_channels=True,
    manage_webhooks=True, manage_messages=True, kick_members=True, ban_members=True,
    mention_everyone=True, moderate_members=True,
)

PRESET_COLORS = [
    ("بنفسجي راف", "A3A1D1"), ("أحمر", "E74C3C"), ("برتقالي", "E67E22"),
    ("ذهبي", "F1C40F"), ("أخضر", "2ECC71"), ("تركوازي", "1ABC9C"),
    ("أزرق", "3498DB"), ("بنفسجي غامق", "9B59B6"), ("وردي", "FF6FA8"),
    ("أبيض", "FFFFFF"), ("أسود", "010101"),
]

# شرط تاق السيرفر
# TAG_ENFORCE : off = متوقف | log = تسجيل فقط بدون منع أو سحب (للتجربة) | on = تطبيق كامل
TAG_ENFORCE = (os.getenv("TAG_ENFORCE") or "on").strip().lower()
TAG_SWEEP_MINUTES = env_int("TAG_SWEEP_MINUTES") or 5    # كل كم دقيقة يفحص البوت التاق
TAG_SUPPORTED = hasattr(discord.User, "primary_guild")   # يحتاج discord.py 2.6 أو أعلى


def env_ids(name: str) -> set:
    """يقرأ قائمة آيديات مفصولة بفاصلة"""
    return {int(x) for x in (os.getenv(name) or "").replace(" ", "").split(",") if x.isdigit()}


# إنشاء الرول الخاص من التكت
TICKET_ADMIN_ROLE_IDS = env_ids("TICKET_ADMIN_ROLE_IDS") or {1465057908554334220}   # رول أدمن التكت
TICKET_CATEGORY_IDS = env_ids("TICKET_CATEGORY_IDS") or {1465040666282168470}       # كاتيجوري التكتات
TICKET_NAME_PREFIXES = [p.strip().lower() for p in (os.getenv("TICKET_NAME_PREFIXES") or "ticket,تكت,تذكرة").split(",") if p.strip()]

# حالة البوت
STATUS_TEXT = (os.getenv("STATUS_TEXT") or "").strip()
STATUS_TYPE = (os.getenv("STATUS_TYPE") or "watching").strip().lower()
STATUS_STATE = (os.getenv("STATUS_STATE") or "online").strip().lower()


def make_presence():
    states = {
        "online": discord.Status.online, "idle": discord.Status.idle,
        "dnd": discord.Status.dnd, "invisible": discord.Status.invisible,
    }
    status = states.get(STATUS_STATE, discord.Status.online)
    if not STATUS_TEXT:
        return None, status
    if STATUS_TYPE == "custom":
        return discord.CustomActivity(name=STATUS_TEXT), status
    types = {
        "watching": discord.ActivityType.watching, "playing": discord.ActivityType.playing,
        "listening": discord.ActivityType.listening, "competing": discord.ActivityType.competing,
    }
    activity = discord.Activity(type=types.get(STATUS_TYPE, discord.ActivityType.watching), name=STATUS_TEXT)
    return activity, status


ACTIVITY, PRESENCE = make_presence()

intents = discord.Intents.default()
intents.members = True
intents.message_content = True
bot = commands.Bot(command_prefix="\u200b!", intents=intents, help_command=None,
                   activity=ACTIVITY, status=PRESENCE)

mongo = AsyncIOMotorClient(MONGO_URI) if MONGO_URI else None
links = mongo["rav_roles"]["links"] if mongo else None
shares = mongo["rav_roles"]["shares"] if mongo else None
MAX_SHARES = 2
tag_state = mongo["rav_roles"]["tag_state"] if mongo else None

cooldowns: dict[int, float] = {}


def on_cooldown(uid: int, sec: float = 4.0) -> bool:
    if uid in OWNER_IDS:
        return False
    now = time.monotonic()
    if now - cooldowns.get(uid, 0) < sec:
        return True
    cooldowns[uid] = now
    return False


# ══════════════════════════════════════════════
#  دوال مساعدة
# ══════════════════════════════════════════════
def can_icons(guild: discord.Guild) -> bool:
    return guild.premium_tier >= 2 or "ROLE_ICONS" in guild.features


def check_role(guild: discord.Guild, role: discord.Role):
    """يرجع نص الخطأ أو None إذا الرول سليم"""
    if role.is_default() or role.managed:
        return "هذا الرول ما ينفع يتعدل (رول أساسي أو تابع لبوت)"
    if role >= guild.me.top_role:
        return "رول البوت لازم يكون **فوق** هذا الرول"
    if role.permissions.value & DANGEROUS.value:
        return "هذا الرول فيه صلاحيات إدارية ما أقدر أسمح بتعديله"
    if ZONE_TOP_ROLE_ID and ZONE_BOTTOM_ROLE_ID:
        top = guild.get_role(ZONE_TOP_ROLE_ID)
        bottom = guild.get_role(ZONE_BOTTOM_ROLE_ID)
        if top and bottom and not (bottom.position < role.position < top.position):
            return "هذا الرول خارج منطقة الرولات الخاصة"
    return None


async def get_user_roles(member: discord.Member):
    """يرجع (قائمة الرولات المربوطة الصالحة رسالة خطأ)"""
    gate = await tag_gate(member)
    if gate:
        return [], gate
    if links is None:
        return [], "قاعدة البيانات غير متصلة حالياً كلم الإدارة"
    seen, roles = set(), []
    total = 0
    async for d in links.find({"guild_id": member.guild.id, "user_id": member.id}):
        total += 1
        rid = d["role_id"]
        if rid in seen:
            continue
        seen.add(rid)
        role = member.guild.get_role(rid)
        if role and role in member.roles and not check_role(member.guild, role):
            roles.append(role)
    if not roles:
        if total == 0:
            return [], "ما عندك رول خاص مربوط اشتر رول بـ **50 نقطة** وكلم الإدارة"
        return [], "رولاتك الخاصة مو موجودة عندك حالياً أو غير مسموح بتعديلها كلم الإدارة"
    roles.sort(key=lambda r: -r.position)
    return roles, None


_AR_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي", "ـ": None})


def normalize_ar(text: str) -> str:
    """يوحّد الحروف العربية ويشيل التشكيل عشان الفلتر ما ينخدع"""
    text = re.sub(r"[\u064B-\u065F\u0670]", "", text)
    return text.translate(_AR_MAP).lower()


def validate_name(name: str):
    name = name.strip()
    if not name:
        return None, "الاسم فاضي"
    if len(name) > MAX_NAME_LEN:
        return None, f"الاسم طويل الحد الأقصى {MAX_NAME_LEN} حرف"
    if re.search(r"[@<>]|https?://|discord\.gg", name, re.I):
        return None, "الاسم فيه رموز أو روابط ممنوعة"
    low = normalize_ar(name)
    tokens = set(re.findall(r"\w+", low))
    for w in BANNED_WORDS:
        w = normalize_ar(w)
        if not w:
            continue
        if len(w) <= 3:
            if w in tokens:
                return None, "الاسم يحتوي كلمة ممنوعة"
        elif w in low:
            return None, "الاسم يحتوي كلمة ممنوعة"
    return name, None


def parse_hex(text: str):
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", text.strip())
    if not m:
        return None
    value = int(m.group(1), 16)
    return value if value != 0 else 0x010101


def can_gradient(guild: discord.Guild) -> bool:
    return GRADIENT_SUPPORTED and "ENHANCED_ROLE_COLORS" in guild.features


def role_color_text(role: discord.Role) -> str:
    """نص لون الرول (لون واحد أو لونين)"""
    if not role.color.value:
        return "افتراضي"
    text = f"#{role.color.value:06X}"
    second = getattr(role, "secondary_colour", None)
    if second is not None:
        text += f" + #{second.value:06X}"
    return text


def role_icon_text(role: discord.Role) -> str:
    if role.icon:
        return "صورة مخصصة"
    if role.unicode_emoji:
        return role.unicode_emoji
    return "بدون"


async def safe_edit(role: discord.Role, member: discord.Member, **kwargs):
    gate = await tag_gate(member)
    if gate:
        return None, gate
    err = check_role(role.guild, role)
    if err:
        return None, err
    try:
        new_role = await role.edit(reason=f"تعديل رول خاص بواسطة {member} ({member.id})", **kwargs)
        return new_role, None
    except discord.Forbidden:
        return None, "ما عندي صلاحية أعدل هذا الرول"
    except discord.HTTPException as e:
        return None, f"ديسكورد رفض التعديل : {e.text or e.status}"


async def send_log(guild, member, role, what, before, after):
    ch = guild.get_channel(LOG_CHANNEL_ID)
    if not ch:
        return
    e = discord.Embed(title="تعديل رول خاص", color=role.color if role.color.value else BRAND_COLOR,
                      timestamp=discord.utils.utcnow())
    e.add_field(name="العضو", value=f"{member.mention} (`{member.id}`)", inline=True)
    e.add_field(name="الرول", value=role.mention, inline=True)
    e.add_field(name="التعديل", value=what, inline=True)
    e.add_field(name="قبل", value=str(before), inline=True)
    e.add_field(name="بعد", value=str(after), inline=True)
    try:
        await ch.send(embed=e)
    except discord.HTTPException:
        pass


async def shares_for(guild: discord.Guild, role: discord.Role):
    if shares is None:
        return []
    out = []
    async for d in shares.find({"guild_id": guild.id, "role_id": role.id}):
        m = guild.get_member(d["user_id"])
        if m and role in m.roles:
            out.append(m)
        else:
            await shares.delete_one({"_id": d["_id"]})
    return out


def holders_for(role: discord.Role, owner_id: int) -> list:
    return [m for m in role.members if not m.bot and m.id != owner_id]


async def send_share_log(guild, owner, role, target, result):
    ch = guild.get_channel(LOG_CHANNEL_ID)
    if not ch:
        return
    e = discord.Embed(title="مشاركة رول خاص", color=role.color if role.color.value else BRAND_COLOR,
                      timestamp=discord.utils.utcnow())
    e.add_field(name="صاحب الرول", value=f"{owner.mention} (`{owner.id}`)", inline=True)
    e.add_field(name="الرول", value=role.mention, inline=True)
    e.add_field(name="الشخص", value=f"{target.mention} (`{target.id}`)" if target else "غير محدد", inline=True)
    e.add_field(name="النتيجة", value=result, inline=False)
    try:
        await ch.send(embed=e)
    except discord.HTTPException:
        pass


# ══════════════════════════════════════════════
#  شرط تاق السيرفر
# ══════════════════════════════════════════════
TAG_MSG = "حط تاق السيرفر للتحكم برولك الخاص"
TAG_DM = (
    "مرحبا\n"
    "نود ابلاغك بأن تم سحب جميع رولاتك الخاصه بسبب ازالة تاق السيرفر من حسابك\n"
    "من ضمن شروط الرول الخاص في راف وضع التاق\n"
    "في حال تم وضع التاق في حسابك مره اخرى سيتم ارجاع جميع رولاتك الخاصه بشكل تلقائي\n"
    "**by Rav**"
)
tag_locks: dict[int, asyncio.Lock] = {}
tag_logged: set[int] = set()


def tag_mode() -> str:
    if not TAG_SUPPORTED or links is None or tag_state is None:
        return "off"
    return TAG_ENFORCE if TAG_ENFORCE in ("off", "log", "on") else "log"


def member_has_tag(member) -> bool:
    pg = getattr(member, "primary_guild", None)
    if pg is None:
        pg = getattr(getattr(member, "_user", None), "primary_guild", None)
    return bool(pg and pg.id == member.guild.id and pg.identity_enabled)


async def fetch_fresh(guild: discord.Guild, user_id: int):
    try:
        return await guild.fetch_member(user_id)
    except discord.HTTPException:
        return None


async def send_tag_log(guild, member, title, result, roles=None, shared=None):
    ch = guild.get_channel(LOG_CHANNEL_ID)
    if not ch:
        return
    e = discord.Embed(title=title, color=BRAND_COLOR, timestamp=discord.utils.utcnow())
    e.add_field(name="العضو", value=f"{member.mention} (`{member.id}`)", inline=True)
    if roles:
        e.add_field(name="الرولات", value=" ".join(r.mention for r in roles)[:1000], inline=True)
    if shared:
        e.add_field(name="الأشخاص المشاركين", value=" ".join(shared)[:1000], inline=False)
    e.add_field(name="النتيجة", value=result, inline=False)
    try:
        await ch.send(embed=e)
    except discord.HTTPException:
        pass


async def tag_strip(guild: discord.Guild, member: discord.Member, held: list):
    key = f"{guild.id}:{member.id}"
    held_ids = [r.id for r in held]
    shared_docs = [d async for d in shares.find({"guild_id": guild.id, "role_id": {"$in": held_ids}})] if shares is not None else []

    old = await tag_state.find_one({"_id": key}) or {}
    all_roles = sorted(set(old.get("roles", [])) | set(held_ids))
    all_shared = {(s["role_id"], s["user_id"]) for s in old.get("shared", [])}
    all_shared |= {(d["role_id"], d["user_id"]) for d in shared_docs}
    await tag_state.update_one(
        {"_id": key},
        {"$set": {"guild_id": guild.id, "user_id": member.id, "roles": all_roles,
                  "shared": [{"role_id": r, "user_id": u} for r, u in sorted(all_shared)],
                  "at": discord.utils.utcnow()}},
        upsert=True,
    )

    problems = []
    try:
        await member.remove_roles(*held, reason="سحب الرولات الخاصة لأن تاق السيرفر انشال")
    except discord.HTTPException:
        problems.append("فشل سحب الرولات من صاحبها")

    dm_failed = False
    if not problems:
        try:
            await member.send(TAG_DM)
        except discord.HTTPException:
            dm_failed = True

    shared_names = []
    for d in shared_docs:
        role, target = guild.get_role(d["role_id"]), guild.get_member(d["user_id"])
        if role and target and role in target.roles:
            try:
                await target.remove_roles(role, reason="سحب رول مشترك لأن صاحبه شال تاق السيرفر")
                shared_names.append(target.mention)
            except discord.HTTPException:
                problems.append(f"فشل سحب الرول من {target.mention}")

    if not problems and shares is not None:
        await shares.delete_many({"guild_id": guild.id, "role_id": {"$in": held_ids}})
    result = "تم سحب الرولات" if not problems else "تم السحب جزئياً : " + " | ".join(problems)
    if dm_failed:
        result += " | ما قدرت أرسل له رسالة خاصة"
    await send_tag_log(guild, member, "سحب رولات بسبب التاق", result, roles=held, shared=shared_names)


async def tag_restore(guild: discord.Guild, member: discord.Member):
    key = f"{guild.id}:{member.id}"
    doc = await tag_state.find_one({"_id": key})
    if not doc:
        return
    await tag_state.delete_one({"_id": key})

    given, shared_names = [], []
    for rid in doc.get("roles", []):
        role = guild.get_role(rid)
        still_linked = await links.find_one({"guild_id": guild.id, "role_id": rid, "user_id": member.id})
        if role is None or not still_linked:
            continue
        if role not in member.roles:
            try:
                await member.add_roles(role, reason="إرجاع الرول الخاص بعد ما رجع تاق السيرفر")
            except discord.HTTPException:
                continue
        given.append(role)

    given_ids = {r.id for r in given}
    for s in doc.get("shared", []):
        role, target = guild.get_role(s["role_id"]), guild.get_member(s["user_id"])
        if role is None or target is None or role.id not in given_ids:
            continue
        if role not in target.roles:
            try:
                await target.add_roles(role, reason="إرجاع الرول المشترك بعد ما رجع تاق صاحبه")
            except discord.HTTPException:
                continue
        if shares is not None:
            await shares.update_one(
                {"guild_id": guild.id, "role_id": role.id, "user_id": target.id},
                {"$set": {"owner_id": member.id}},
                upsert=True,
            )
        shared_names.append(target.mention)

    await send_tag_log(guild, member, "إرجاع رولات بعد التاق", "تم إرجاع الرولات", roles=given, shared=shared_names)


async def tag_reconcile(guild: discord.Guild, user_id: int):
    mode = tag_mode()
    if mode == "off" or user_id in OWNER_IDS:
        return
    lock = tag_locks.setdefault(user_id, asyncio.Lock())
    async with lock:
        linked = [d async for d in links.find({"guild_id": guild.id, "user_id": user_id})]
        pending = await tag_state.find_one({"_id": f"{guild.id}:{user_id}"})
        if not linked and not pending:
            return
        fresh = await fetch_fresh(guild, user_id)
        if fresh is None:
            return

        if member_has_tag(fresh):
            tag_logged.discard(user_id)
            if pending and mode == "on":
                await tag_restore(guild, fresh)
            return

        held = []
        for d in linked:
            role = guild.get_role(d["role_id"])
            if role and role in fresh.roles and role < guild.me.top_role and role not in held:
                held.append(role)
        if not held:
            return

        if mode == "log":
            if user_id not in tag_logged:
                tag_logged.add(user_id)
                await send_tag_log(guild, fresh, "وضع التجربة : كان بينسحب", "ما انسحب شيء لأن TAG_ENFORCE على log",
                                   roles=held)
            return
        await tag_strip(guild, fresh, held)


async def tag_gate(member: discord.Member):
    if tag_mode() != "on" or member.id in OWNER_IDS:
        return None
    if not await links.find_one({"guild_id": member.guild.id, "user_id": member.id}):
        return None
    fresh = await fetch_fresh(member.guild, member.id) or member
    if not member_has_tag(fresh):
        return TAG_MSG
    if await tag_state.find_one({"_id": f"{member.guild.id}:{member.id}"}):
        async with tag_locks.setdefault(member.id, asyncio.Lock()):
            await tag_restore(member.guild, fresh)
        return "تم إرجاع رولاتك الخاصة اكتب تعديل مرة ثانية"
    return None


@bot.event
async def on_member_update(before: discord.Member, after: discord.Member):
    if tag_mode() == "off":
        return
    await tag_reconcile(after.guild, after.id)


async def tag_sweep():
    for guild in bot.guilds:
        ids = set(await links.distinct("user_id", {"guild_id": guild.id}))
        ids |= set(await tag_state.distinct("user_id", {"guild_id": guild.id}))
        for uid in ids:
            await tag_reconcile(guild, uid)
            await asyncio.sleep(0.4)


async def tag_sweep_loop():
    await bot.wait_until_ready()
    await asyncio.sleep(20)
    while not bot.is_closed():
        if tag_mode() != "off":
            try:
                await tag_sweep()
            except Exception as e:
                print(f"فشل فحص التاق : {e}")
        await asyncio.sleep(TAG_SWEEP_MINUTES * 60)


async def fetch_twemoji(char: str):
    code = "-".join(f"{ord(c):x}" for c in char if ord(c) != 0xFE0F)
    url = f"https://cdn.jsdelivr.net/gh/jdecked/twemoji@latest/assets/72x72/{code}.png"
    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.get(url, timeout=aiohttp.ClientTimeout(total=3)) as r:
                if r.status == 200:
                    return await r.read()
    except Exception:
        pass
    return None


async def make_preview(member: discord.Member, role: discord.Role):
    async def build():
        avatar = icon = None
        try:
            avatar = await member.display_avatar.replace(size=128, format="png").read()
        except Exception:
            pass
        try:
            if role.icon:
                icon = await role.icon.read()
            elif role.unicode_emoji:
                icon = await fetch_twemoji(role.unicode_emoji)
        except Exception:
            pass
        return await asyncio.to_thread(render_preview, role.name, role.color.value, member.display_name, avatar, icon)

    try:
        return await asyncio.wait_for(build(), timeout=5.0)
    except Exception as e:
        print(f"فشل توليد المعاينة : {e}")
        return None


def send_kwargs(payload: dict) -> dict:
    kw = dict(payload)
    atts = kw.pop("attachments", None)
    if atts:
        kw["files"] = atts
    return kw


def panel_embed(role: discord.Role, total: int = 1, thumb: bool = True) -> discord.Embed:
    desc = "عدّل رولك بنفسك من القائمة تحت, والمعاينة تتحدث مباشرة"
    if total > 1:
        desc += f"\nعندك **{total}** رولات خاصه, اختر الرول من القائمة الأولى"
    e = discord.Embed(
        title="لوحة تحكم رولك الخاص",
        description=desc,
        color=role.color if role.color.value else BRAND_COLOR,
    )
    e.add_field(name="الاسم", value=role.mention, inline=True)
    e.add_field(name="اللون", value=f"`{role_color_text(role)}`", inline=True)
    e.add_field(name="الأيقونة", value=role_icon_text(role), inline=True)
    if role.icon and thumb:
        e.set_thumbnail(url=role.icon.url)
    if not can_icons(role.guild):
        e.set_footer(text="الأيقونات غير متاحة حالياً في السيرفر")
    return e


# ══════════════════════════════════════════════
#  اللوحة (كلها قوائم منسدلة)
# ══════════════════════════════════════════════
def build_container(embed: discord.Embed, selects: list, image: bool = False):
    ui = discord.ui
    head = []
    if embed.title:
        head.append(f"## {embed.title}")
    if embed.description:
        head.append(embed.description)
    head_text = ui.TextDisplay("\n".join(head)) if head else None
    info_text = None
    if embed.fields:
        info_text = ui.TextDisplay("\n".join(f"**{f.name} :** {f.value}" for f in embed.fields))

    items = []
    if image:
        items.append(ui.MediaGallery(discord.MediaGalleryItem(IMAGE_URL)))
    thumb = embed.thumbnail.url if embed.thumbnail else None
    if thumb and (head_text or info_text):
        items.append(ui.Section(*[t for t in (head_text, info_text) if t], accessory=ui.Thumbnail(thumb)))
    else:
        if head_text:
            items.append(head_text)
        if info_text:
            items.append(ui.Separator())
            items.append(info_text)
    if embed.footer and embed.footer.text:
        items.append(ui.TextDisplay(f"-# {embed.footer.text}"))
    if selects:
        items.append(ui.Separator())
        for sel in selects:
            items.append(ui.ActionRow(sel))
    return ui.Container(*items, accent_colour=embed.colour)


class Screen(BaseView):
    def show(self, embed: discord.Embed, selects: list, image: bool = False):
        self.clear_items()
        self.embed = embed
        self.has_image = image
        if V2:
            self.add_item(build_container(embed, list(selects), image))
        else:
            if image:
                embed.set_image(url=IMAGE_URL)
            for sel in selects:
                self.add_item(sel)

    def payload(self) -> dict:
        d = {"view": self} if V2 else {"embed": self.embed, "view": self}
        if not self.has_image:
            d["attachments"] = []
        return d


class StaticScreen(Screen):
    def __init__(self, embed: discord.Embed, image: bool = False):
        super().__init__(timeout=None)
        self.show(embed, [], image)

    def payload(self) -> dict:
        d = {"view": self} if V2 else {"embed": self.embed, "view": None}
        if not self.has_image:
            d["attachments"] = []
        return d


class NameModal(discord.ui.Modal, title="تغيير اسم الرول"):
    new_name = discord.ui.TextInput(label="الاسم الجديد", min_length=1, max_length=MAX_NAME_LEN)

    def __init__(self, panel, role):
        super().__init__()
        self.panel = panel
        self.role = role
        self.new_name.default = role.name

    async def on_submit(self, interaction: discord.Interaction):
        name, err = validate_name(self.new_name.value)
        if err:
            return await interaction.response.send_message(err, ephemeral=True)
        if on_cooldown(interaction.user.id):
            return await interaction.response.send_message("هدّي شوي وجرب مرة ثانية", ephemeral=True)
        before = self.role.name
        await interaction.response.defer()
        new_role, err = await safe_edit(self.role, interaction.user, name=name)
        if err:
            return await interaction.followup.send(err, ephemeral=True)
        payload = await self.panel.render(interaction.user, new_role)
        await interaction.edit_original_response(**payload)
        await send_log(interaction.guild, interaction.user, new_role, "الاسم", before, name)


class HexModal(discord.ui.Modal, title="لون مخصص (HEX)"):
    code = discord.ui.TextInput(label="كود اللون", placeholder="#A3A1D1", min_length=6, max_length=7)
    code2 = discord.ui.TextInput(label="اللون الثاني (اختياري للتدرج)", placeholder="#FF6FA8",
                                 min_length=6, max_length=7, required=False)

    def __init__(self, panel, role):
        super().__init__()
        self.panel = panel
        self.role = role

    async def on_submit(self, interaction: discord.Interaction):
        value = parse_hex(self.code.value)
        if value is None:
            return await interaction.response.send_message("كود غير صحيح, مثال : `#A3A1D1`", ephemeral=True)
        value2 = None
        if self.code2.value.strip():
            value2 = parse_hex(self.code2.value)
            if value2 is None:
                return await interaction.response.send_message("كود اللون الثاني غير صحيح, مثال : `#FF6FA8`",
                                                               ephemeral=True)
            if not can_gradient(interaction.guild):
                return await interaction.response.send_message("اللونين غير متاحة حالياً في السيرفر", ephemeral=True)
        await apply_color(interaction, self.panel, self.role, value, value2)


async def apply_color(interaction, panel, role, value: int, value2: int | None = None):
    if on_cooldown(interaction.user.id):
        return await interaction.response.send_message("هدّي شوي وجرب مرة ثانية", ephemeral=True)
    before = role_color_text(role)
    kwargs = {"colour": discord.Colour(value)}
    if can_gradient(interaction.guild):
        kwargs["secondary_colour"] = None if value2 is None else discord.Colour(value2)
    await interaction.response.defer()
    new_role, err = await safe_edit(role, interaction.user, **kwargs)
    if err:
        return await interaction.followup.send(err, ephemeral=True)
    payload = await panel.render(interaction.user, new_role)
    await interaction.edit_original_response(**payload)
    after = f"#{value:06X}" + ("" if value2 is None else f" + #{value2:06X}")
    await send_log(interaction.guild, interaction.user, new_role, "اللون", before, after)


class ColorView(Screen):
    def __init__(self, panel, role, embed):
        super().__init__(timeout=300)
        self.panel = panel
        self.role = role
        options = [discord.SelectOption(label=n, value=h, description=f"#{h}") for n, h in PRESET_COLORS]
        options.append(discord.SelectOption(label="كود HEX مخصص", value="hex", description="اكتب كود لونك بنفسك"))
        options.append(discord.SelectOption(label="رجوع", value="back", description="الرجوع للوحة الرئيسية"))
        sel = discord.ui.Select(placeholder="اختر اللون المناسب لك", options=options)
        sel.callback = self.on_select
        self.show(embed, [sel], panel.image is not None)

    async def interaction_check(self, interaction):
        if interaction.user.id != self.panel.owner_id:
            await interaction.response.send_message("هذي اللوحة مو لك", ephemeral=True)
            return False
        return True

    async def on_select(self, interaction: discord.Interaction):
        value = interaction.data["values"][0]
        if value == "back":
            await interaction.response.defer()
            payload = await self.panel.render(interaction.user)
            return await interaction.edit_original_response(**payload)
        if value == "hex":
            return await interaction.response.send_modal(HexModal(self.panel, self.role))
        await apply_color(interaction, self.panel, self.role, int(value, 16))


class WithdrawView(Screen):
    def __init__(self, panel, role, members: list, embed):
        super().__init__(timeout=300)
        self.panel = panel
        self.role = role
        options = [
            discord.SelectOption(label=m.display_name[:100], value=str(m.id), description=f"@{m.name}"[:100])
            for m in members[:24]
        ]
        options.append(discord.SelectOption(label="رجوع", value="back", description="الرجوع للوحة الرئيسية"))
        sel = discord.ui.Select(placeholder="اختر الشخص اللي تبي تسحب منه الرول", options=options)
        sel.callback = self.on_select
        self.show(embed, [sel], panel.image is not None)

    async def interaction_check(self, interaction):
        if interaction.user.id != self.panel.owner_id:
            await interaction.response.send_message("هذي اللوحة مو لك", ephemeral=True)
            return False
        return True

    async def on_select(self, interaction: discord.Interaction):
        value = interaction.data["values"][0]
        if value == "back":
            await interaction.response.defer()
            payload = await self.panel.render(interaction.user)
            return await interaction.edit_original_response(**payload)

        if on_cooldown(interaction.user.id):
            return await interaction.response.send_message("هدّي شوي وجرب مرة ثانية", ephemeral=True)

        await interaction.response.defer()
        role = self.role
        target = interaction.guild.get_member(int(value))
        owned = await links.find_one({"guild_id": interaction.guild.id, "role_id": role.id, "user_id": interaction.user.id}) if links is not None else None
        if not owned or int(value) == interaction.user.id:
            note = "ما تقدر تسحب هذا الرول"
        elif target is None or role not in target.roles:
            if shares is not None:
                await shares.delete_many({"guild_id": interaction.guild.id, "role_id": role.id, "user_id": int(value)})
            note = "هذا الشخص ما عنده الرول أصلاً"
        else:
            try:
                await target.remove_roles(role, reason=f"سحب رول خاص بواسطة {interaction.user} ({interaction.user.id})")
            except discord.HTTPException:
                await send_share_log(interaction.guild, interaction.user, role, target,
                                     "فشل السحب (صلاحيات أو ترتيب)")
                note = "ما قدرت أسحب الرول, كلم الإدارة"
            else:
                if shares is not None:
                    await shares.delete_many({"guild_id": interaction.guild.id, "role_id": role.id, "user_id": target.id})
                left = len([m for m in holders_for(role, interaction.user.id) if m.id != target.id])
                await send_share_log(interaction.guild, interaction.user, role, target,
                                     f"تم السحب (باقي مع الرول : {left})")
                note = f"✅ تم سحب الرول {role.mention} من {target.mention}"

        payload = await self.panel.render(interaction.user, note=note)
        await interaction.edit_original_response(**payload)


async def send_order_log(guild, member, before: list, after: list):
    ch = guild.get_channel(LOG_CHANNEL_ID)
    if not ch:
        return
    e = discord.Embed(title="ترتيب رولات خاصة", color=BRAND_COLOR, timestamp=discord.utils.utcnow())
    e.add_field(name="العضو", value=f"{member.mention} (`{member.id}`)", inline=False)
    e.add_field(name="قبل", value="\n".join(f"{i}. {r.mention}" for i, r in enumerate(before, 1))[:1000], inline=True)
    e.add_field(name="بعد", value="\n".join(f"{i}. {r.mention}" for i, r in enumerate(after, 1))[:1000], inline=True)
    try:
        await ch.send(embed=e)
    except discord.HTTPException:
        pass


class OrderView(Screen):
    """ترتيب الرولات الخاصة : العضو يختار أي رول يكون الأول (اللي يظهر لونه في الشات) ثم الثاني وهكذا"""

    def __init__(self, panel, roles: list, chosen: list | None = None):
        super().__init__(timeout=300)
        self.panel = panel
        self.roles = list(roles)[:23]   # حد القائمة المنسدلة 25 خيار (نترك مكان لخيارين)
        self.chosen: list[int] = list(chosen or [])
        self.build()

    def build(self):
        remaining = [r for r in self.roles if r.id not in self.chosen]
        if len(remaining) == 1:
            self.chosen.append(remaining[0].id)
            remaining = []

        lines = [f"{i}. <@&{rid}>" for i, rid in enumerate(self.chosen, 1)]
        n = len(self.chosen) + 1
        if remaining:
            head = f"اختر الرول رقم **{n}** من القائمة تحت"
            if n == 1:
                head += "\nالرول الأول هو اللي يظهر لونه في الشات"
        else:
            head = "هذا الترتيب النهائي, اختر تأكيد لتطبيقه"
        desc = head + ("\n\n" + "\n".join(lines) if lines else "")
        embed = discord.Embed(title="ترتيب رولاتك الخاصة", description=desc, color=BRAND_COLOR)

        if remaining:
            options = [
                discord.SelectOption(label=r.name[:100], value=str(r.id), description=role_color_text(r)[:100])
                for r in remaining
            ]
            if self.chosen:
                options.append(discord.SelectOption(label="إعادة من البداية", value="reset",
                                                    description="امسح الاختيارات وابدأ من جديد"))
            options.append(discord.SelectOption(label="رجوع", value="back", description="الرجوع للوحة الرئيسية"))
            placeholder = f"اختر الرول رقم {n}"
        else:
            options = [
                discord.SelectOption(label="تأكيد الترتيب", value="confirm", description="طبّق الترتيب الجديد"),
                discord.SelectOption(label="إعادة من البداية", value="reset", description="امسح الاختيارات وابدأ من جديد"),
                discord.SelectOption(label="رجوع", value="back", description="الرجوع للوحة الرئيسية"),
            ]
            placeholder = "اختر ما تريد"
        sel = discord.ui.Select(placeholder=placeholder, options=options)
        sel.callback = self.on_select
        self.show(embed, [sel], self.panel.image is not None)

    async def interaction_check(self, interaction):
        if interaction.user.id != self.panel.owner_id:
            await interaction.response.send_message("هذي اللوحة مو لك", ephemeral=True)
            return False
        return True

    async def on_select(self, interaction: discord.Interaction):
        value = interaction.data["values"][0]
        if value == "back":
            await interaction.response.defer()
            payload = await self.panel.render(interaction.user)
            return await interaction.edit_original_response(**payload)
        if value == "reset":
            return await interaction.response.edit_message(**OrderView(self.panel, self.roles).payload())
        if value == "confirm":
            return await self.apply(interaction)

        if not value.isdigit() or int(value) in self.chosen or int(value) not in {r.id for r in self.roles}:
            return await interaction.response.defer()
        self.chosen.append(int(value))
        self.build()
        await interaction.response.edit_message(**self.payload())

    async def apply(self, interaction: discord.Interaction):
        if on_cooldown(interaction.user.id):
            return await interaction.response.send_message("هدّي شوي وجرب مرة ثانية", ephemeral=True)
        await interaction.response.defer()
        member, guild = interaction.user, interaction.guild

        fresh_roles, err = await get_user_roles(member)
        if err:
            return await interaction.followup.send(err, ephemeral=True)
        current_ids = {r.id for r in fresh_roles[:23]}
        if current_ids != set(self.chosen):
            return await interaction.followup.send("رولاتك تغيّرت, افتح ترتيب الرولات من جديد", ephemeral=True)

        # نجيب المواقع الحالية من ديسكورد مباشرة عشان ما نعتمد على الكاش
        try:
            fresh_map = {r.id: r for r in await guild.fetch_roles()}
        except discord.HTTPException:
            return await interaction.followup.send("ما قدرت أقرأ الرولات من ديسكورد, جرب مرة ثانية", ephemeral=True)
        ordered = [fresh_map[rid] for rid in self.chosen if rid in fresh_map]
        if len(ordered) != len(self.chosen):
            return await interaction.followup.send("أحد رولاتك ما عاد موجود, افتح ترتيب الرولات من جديد", ephemeral=True)
        for r in ordered:
            problem = check_role(guild, r)
            if problem:
                return await interaction.followup.send(problem, ephemeral=True)

        before = sorted(ordered, key=lambda r: -r.position)
        slots = sorted((r.position for r in ordered), reverse=True)
        if len(set(slots)) != len(slots):
            # مواقع مكررة (نادر) : نوزع مواقع متتالية من أعلى موقع
            top_slot = slots[0]
            slots = [top_slot - i for i in range(len(ordered))]

        if [r.id for r in before] == self.chosen:
            note = "الترتيب نفسه, ما تغيّر شي"
        else:
            try:
                await guild.edit_role_positions(
                    positions={r: p for r, p in zip(ordered, slots)},
                    reason=f"ترتيب رولات خاصة بواسطة {member} ({member.id})",
                )
            except discord.Forbidden:
                return await interaction.followup.send("ما عندي صلاحية أغير ترتيب الرولات", ephemeral=True)
            except discord.HTTPException as e:
                return await interaction.followup.send(f"ديسكورد رفض التعديل : {e.text or e.status}", ephemeral=True)
            await send_order_log(guild, member, before, ordered)
            note = f"تم ترتيب رولاتك والرول الأول الحين {ordered[0].mention}"
            await asyncio.sleep(1)   # ننتظر وصول التحديث للكاش قبل رسم اللوحة

        self.panel.selected_id = ordered[0].id
        payload = await self.panel.render(member, note=note)
        await interaction.edit_original_response(**payload)


class PanelView(Screen):
    def __init__(self, guild: discord.Guild, owner_id: int, roles: list):
        super().__init__(timeout=300)
        self.guild = guild
        self.owner_id = owner_id
        self.message: discord.Message | None = None
        self.selected_id = roles[0].id
        self.image: bytes | None = None
        self.rebuild(roles)

    def rebuild(self, roles: list, note: str | None = None):
        role = next((r for r in roles if r.id == self.selected_id), roles[0])
        self.selected_id = role.id
        selects = []
        if len(roles) > 1:
            opts = [
                discord.SelectOption(label=r.name[:100], value=str(r.id), default=(r.id == self.selected_id))
                for r in roles[:25]
            ]
            pick = discord.ui.Select(placeholder="اختر الرول الذي تريد تعديله", options=opts)
            pick.callback = self.on_pick
            selects.append(pick)

        options = [
            discord.SelectOption(label="تغيير الاسم", value="name", description="عدّل اسم رولك"),
            discord.SelectOption(label="تغيير اللون", value="color", description="ألوان جاهزة أو كود HEX"),
        ]
        if can_icons(self.guild):
            options.append(discord.SelectOption(label="تغيير الأيقونة", value="icon",
                                                description="صورة أو إيموجي بجانب اسم الرول"))
        options.append(discord.SelectOption(label="مشاركة الرول", value="share",
                                            description="اعطِ رولك لشخصين كحد أقصى"))
        options.append(discord.SelectOption(label="سحب الرول", value="withdraw",
                                            description="اسحب رولك من شخص أعطيته إياه"))
        if len(roles) >= 2:
            options.append(discord.SelectOption(label="ترتيب رولاتك الخاصة", value="order",
                                                description="حدد أي رول يظهر لونه في الشات"))
        options.append(discord.SelectOption(label="إعادة ضبط", value="reset",
                                            description="يرجع اللون الافتراضي ويشيل الأيقونة"))
        options.append(discord.SelectOption(label="إغلاق", value="close", description="إغلاق اللوحة"))
        main = discord.ui.Select(placeholder="اختر ما تريد تعديله", options=options)
        main.callback = self.on_main
        selects.append(main)

        has_image = self.image is not None
        embed = panel_embed(role, len(roles), thumb=not has_image)
        if note:
            embed.description = note
        self.show(embed, selects, has_image)

    async def render(self, member: discord.Member, updated: discord.Role | None = None, note: str | None = None):
        roles, err = await get_user_roles(member)
        if updated:
            roles = [updated if r.id == updated.id else r for r in roles]
        if not roles:
            return StaticScreen(discord.Embed(description=err, color=BRAND_COLOR)).payload()
        role = next((r for r in roles if r.id == self.selected_id), roles[0])
        self.selected_id = role.id
        self.image = await make_preview(member, role)
        self.rebuild(roles, note)
        return self.payload()

    def payload(self) -> dict:
        d = super().payload()
        if self.image:
            d["attachments"] = [discord.File(io.BytesIO(self.image), filename=IMAGE_NAME)]
        return d

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("هذي اللوحة مو لك اكتب `تعديل` عشان تفتح لوحتك", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.delete()
            except discord.HTTPException:
                pass

    async def on_pick(self, interaction: discord.Interaction):
        self.selected_id = int(interaction.data["values"][0])
        await interaction.response.defer()
        payload = await self.render(interaction.user)
        await interaction.edit_original_response(**payload)

    async def on_main(self, interaction: discord.Interaction):
        choice = interaction.data["values"][0]

        if choice == "close":
            if self.message:
                await interaction.response.defer()
                try:
                    await self.message.delete()
                except discord.HTTPException:
                    pass
            else:
                await interaction.response.edit_message(
                    **StaticScreen(discord.Embed(description="تم إغلاق اللوحة", color=BRAND_COLOR)).payload())
            return self.stop()

        roles, err = await get_user_roles(interaction.user)
        if err:
            return await interaction.response.send_message(err, ephemeral=True)
        role = next((r for r in roles if r.id == self.selected_id), roles[0])
        self.selected_id = role.id

        if choice == "name":
            return await interaction.response.send_modal(NameModal(self, role))

        if choice == "color":
            return await interaction.response.edit_message(
                **ColorView(self, role, panel_embed(role, len(roles), thumb=self.image is None)).payload())

        if choice == "order":
            if len(roles) < 2:
                return await interaction.response.send_message("عندك رول خاص واحد فقط ما يمديك ترتب", ephemeral=True)
            return await interaction.response.edit_message(**OrderView(self, roles).payload())

        if choice == "reset":
            if on_cooldown(interaction.user.id):
                return await interaction.response.send_message("هدّي شوي وجرب مرة ثانية", ephemeral=True)
            before = role_color_text(role) + " + " + role_icon_text(role)
            kwargs = {"colour": discord.Colour.default()}
            if can_gradient(interaction.guild):
                kwargs["secondary_colour"] = None
            if can_icons(interaction.guild):
                kwargs["display_icon"] = None
            await interaction.response.defer()
            new_role, err = await safe_edit(role, interaction.user, **kwargs)
            if err:
                return await interaction.followup.send(err, ephemeral=True)
            payload = await self.render(interaction.user, new_role)
            await interaction.edit_original_response(**payload)
            return await send_log(interaction.guild, interaction.user, new_role,
                                  "إعادة ضبط (اللون والأيقونة)", before, "افتراضي")

        if choice == "withdraw":
            members = holders_for(role, interaction.user.id)
            if not members:
                return await interaction.response.send_message("ما أحد عنده الرول غيرك", ephemeral=True)
            e = discord.Embed(
                title="سحب الرول",
                description=f"هذي الأشخاص اللي عندهم الرول {role.mention}\n"
                            + "\n".join(f"{m.mention}" for m in members[:24])
                            + "\n\nاختر من القائمة الشخص اللي تبي تسحب منه الرول",
                color=BRAND_COLOR,
            )
            return await interaction.response.edit_message(**WithdrawView(self, role, members, e).payload())

        if choice == "share":
            current = holders_for(role, interaction.user.id)
            if len(current) >= MAX_SHARES and interaction.user.id not in OWNER_IDS:
                await send_share_log(interaction.guild, interaction.user, role, None,
                                     f"رفض : الرول مع {len(current)} أشخاص (الحد {MAX_SHARES})")
                return await interaction.response.send_message(
                    "رولك مع شخصين سو سحب رول من شخص عشان تقدر تعطي شخص آخر", ephemeral=True)

            prompt = discord.Embed(
                title="مشاركة الرول",
                description=f"ارسل الحين في هذا الروم **منشن** الشخص اللي تبي تعطيه الرول {role.mention}\n"
                            f"المتبقي لك : **{max(MAX_SHARES - len(current), 0)}** من {MAX_SHARES}\n"
                            "عندك **60 ثانية**",
                color=BRAND_COLOR,
            )
            await interaction.response.edit_message(**StaticScreen(prompt, self.image is not None).payload())

            def check(m: discord.Message):
                return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

            try:
                msg = await bot.wait_for("message", check=check, timeout=60)
            except asyncio.TimeoutError:
                payload = await self.render(interaction.user)
                return await interaction.edit_original_response(**payload)

            target = None
            found = re.findall(r"<@!?(\d+)>", msg.content)
            if found:
                target = interaction.guild.get_member(int(found[0]))
            if target is None and msg.mentions:
                target = msg.mentions[0]
            try:
                await msg.delete()
            except discord.HTTPException:
                pass

            note = None
            if target is None:
                note = "ما لقيت منشن في رسالتك جرب من جديد"
            elif target.bot:
                note = "ما تقدر تعطي الرول لبوت"
            elif target.id == interaction.user.id:
                note = "الرول رولك أصلاً"
            elif role in target.roles:
                note = f"{target.mention} عنده الرول من قبل"
            else:
                current = holders_for(role, interaction.user.id)
                if len(current) >= MAX_SHARES and interaction.user.id not in OWNER_IDS:
                    await send_share_log(interaction.guild, interaction.user, role, target,
                                         f"رفض : الرول مع {len(current)} أشخاص (الحد {MAX_SHARES})")
                    note = "رولك مع شخصين سو سحب رول من شخص عشان تقدر تعطي شخص آخر"
                else:
                    try:
                        await target.add_roles(role, reason=f"مشاركة رول خاص من {interaction.user} ({interaction.user.id})")
                    except discord.HTTPException:
                        await send_share_log(interaction.guild, interaction.user, role, target,
                                             "فشل : ما قدرت أعطي الرول (صلاحيات أو ترتيب)")
                        note = "ما قدرت أعطي الرول كلم الإدارة"
                    else:
                        if shares is not None:
                            await shares.insert_one({"guild_id": interaction.guild.id, "role_id": role.id,
                                                     "owner_id": interaction.user.id, "user_id": target.id})
                        await send_share_log(interaction.guild, interaction.user, role, target,
                                             f"تم الإعطاء ({len(current) + 1}/{MAX_SHARES})")
                        note = f"✅ تم إعطاء {target.mention} الرول {role.mention} ({len(current) + 1}/{MAX_SHARES})"

            payload = await self.render(interaction.user, note=note)
            return await interaction.edit_original_response(**payload)

        if choice == "icon":
            prompt = discord.Embed(
                title="أيقونة الرول",
                description=f"ارسل الحين في هذا الروم **صورة** (PNG/JPG أقل من 256KB) أو **إيموجي** للرول {role.mention}\n"
                            "عندك **60 ثانية** وبحذف رسالتك بعد التطبيق",
                color=BRAND_COLOR,
            )
            await interaction.response.edit_message(**StaticScreen(prompt, self.image is not None).payload())

            def check(m: discord.Message):
                return m.author.id == interaction.user.id and m.channel.id == interaction.channel_id

            try:
                msg = await bot.wait_for("message", check=check, timeout=60)
            except asyncio.TimeoutError:
                payload = await self.render(interaction.user)
                return await interaction.edit_original_response(**payload)

            icon, err = await extract_icon(msg)
            try:
                await msg.delete()
            except discord.HTTPException:
                pass

            if not err and on_cooldown(interaction.user.id):
                err = "هدّي شوي وجرب مرة ثانية"
            new_role, before = None, role_icon_text(role)
            if not err:
                new_role, err = await safe_edit(role, interaction.user, display_icon=icon)
            payload = await self.render(interaction.user, new_role, note=err)
            await interaction.edit_original_response(**payload)
            if not err:
                await send_log(interaction.guild, interaction.user, new_role, "الأيقونة", before, role_icon_text(new_role))


async def extract_icon(msg: discord.Message):
    if msg.attachments:
        att = msg.attachments[0]
        if att.content_type not in ("image/png", "image/jpeg"):
            return None, "الصيغة لازم تكون PNG أو JPG"
        if att.size > 256 * 1024:
            return None, "حجم الصورة أكبر من 256KB"
        return await att.read(), None

    text = msg.content.strip()
    m = re.search(r"<a?:\w+:(\d+)>", text)
    if m:
        url = f"https://cdn.discordapp.com/emojis/{m.group(1)}.png?size=128"
        async with aiohttp.ClientSession() as s:
            async with s.get(url) as r:
                if r.status != 200:
                    return None, "ما قدرت أجيب صورة الإيموجي"
                return await r.read(), None

    if text and len(text) <= 8 and " " not in text and not any(c.isalnum() for c in text):
        return text, None
    return None, "ما فهمت الرسالة ارسل صورة أو إيموجي واحد فقط"


# ══════════════════════════════════════════════
#  فتح اللوحة
# ══════════════════════════════════════════════
async def open_panel(interaction: discord.Interaction):
    roles, err = await get_user_roles(interaction.user)
    if err:
        return await interaction.response.send_message(err, ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    panel = PanelView(interaction.guild, interaction.user.id, roles)
    payload = await panel.render(interaction.user)
    await interaction.followup.send(**send_kwargs(payload), ephemeral=True)


@bot.tree.command(name="تعديل", description="افتح لوحة تعديل رولك الخاص")
async def slash_edit(interaction: discord.Interaction):
    if interaction.channel_id != EDIT_CHANNEL_ID:
        return await interaction.response.send_message(f"استخدم الأمر في <#{EDIT_CHANNEL_ID}>", ephemeral=True)
    await open_panel(interaction)


# ══════════════════════════════════════════════
#  أوامر بدون بريفكس
# ══════════════════════════════════════════════
def is_staff(member: discord.Member) -> bool:
    if member.id in OWNER_IDS:
        return True
    p = member.guild_permissions
    return p.administrator or p.manage_roles


async def temp_reply(message: discord.Message, text: str, delay: float = 8):
    m = await message.reply(text, mention_author=False)
    await asyncio.sleep(delay)
    for x in (m, message):
        try:
            await x.delete()
        except discord.HTTPException:
            pass


# ══════════════════════════════════════════════
#  إنشاء الرول الخاص من التكت : خاص @عضو الاسم
# ══════════════════════════════════════════════
def is_ticket_admin(member: discord.Member) -> bool:
    if is_staff(member):
        return True
    return any(r.id in TICKET_ADMIN_ROLE_IDS for r in member.roles)


def is_ticket_channel(channel) -> bool:
    category_id = getattr(channel, "category_id", None)
    if category_id is None and getattr(channel, "parent", None) is not None:
        category_id = getattr(channel.parent, "category_id", None)
    if TICKET_CATEGORY_IDS and category_id in TICKET_CATEGORY_IDS:
        return True
    name = (getattr(channel, "name", "") or "").lower()
    return any(name.startswith(p) for p in TICKET_NAME_PREFIXES)


async def send_create_log(guild, admin, member, role, channel, name):
    ch = guild.get_channel(LOG_CHANNEL_ID)
    if not ch:
        return
    e = discord.Embed(title="إنشاء رول خاص", color=BRAND_COLOR, timestamp=discord.utils.utcnow())
    e.add_field(name="الأدمن", value=f"{admin.mention} (`{admin.id}`)", inline=True)
    e.add_field(name="العضو", value=f"{member.mention} (`{member.id}`)", inline=True)
    e.add_field(name="الرول", value=f"{role.mention} (`{name}`)", inline=True)
    e.add_field(name="التكت", value=channel.mention, inline=False)
    try:
        await ch.send(embed=e)
    except discord.HTTPException:
        pass


async def move_into_zone(guild: discord.Guild, role_id: int) -> discord.Role:
    for _ in range(3):
        fresh = {r.id: r for r in await guild.fetch_roles()}
        new, low, high = fresh[role_id], fresh[ZONE_BOTTOM_ROLE_ID], fresh[ZONE_TOP_ROLE_ID]
        if low.position < new.position < high.position:
            return new
        target = high.position - 1 if high.position - 1 > low.position else high.position
        await guild.edit_role_positions(
            positions={new: target}, reason="نقل الرول الخاص لمنطقة الرولات الخاصة"
        )
    fresh = {r.id: r for r in await guild.fetch_roles()}
    raise ValueError(
        f"ما قدرت أحط الرول داخل منطقة الرولات الخاصة (البداية {fresh[ZONE_BOTTOM_ROLE_ID].position}"
        f" | الرول {fresh[role_id].position} | النهاية {fresh[ZONE_TOP_ROLE_ID].position})")


async def handle_create_role(message: discord.Message, content: str):
    author, guild = message.author, message.guild
    is_owner = author.id in OWNER_IDS
    no_ping = discord.AllowedMentions.none()

    async def say(text: str, **kw):
        return await message.reply(text, mention_author=False, allowed_mentions=no_ping, **kw)

    ids = list(dict.fromkeys(int(x) for x in re.findall(r"<@!?(\d+)>", content)))
    in_ticket = is_ticket_channel(message.channel)

    if not is_ticket_admin(author):
        if ids and in_ticket:
            await say("ما عندك صلاحية تستخدم هذا الأمر", delete_after=6)
        return
    if not in_ticket and not is_owner:
        if ids:
            await say("الأمر يشتغل داخل التكتات فقط")
        return

    print(f"أمر خاص من {author} ({author.id}) في #{getattr(message.channel, 'name', '?')}")

    if not ids:
        return await say("لازم تمنشن العضو مثال : `خاص @عضو الاسم` (اختر العضو من القائمة اللي تطلع لك عند كتابة @)")
    if len(ids) > 1:
        return await say("منشن شخص واحد فقط")

    member = guild.get_member(ids[0])
    if member is None:
        try:
            member = await guild.fetch_member(ids[0])
        except discord.HTTPException:
            return await say("ما لقيت العضو في السيرفر")

    body = re.sub(r"<@!?\d+>", "", content[len("خاص"):])
    name, err = validate_name(" ".join(body.split()))
    if err:
        return await say(err)
    if member.bot:
        return await say("ما تقدر تسوي رول لبوت")
    if member.id == author.id and not is_owner:
        return await say("ما يمديك تعطي نفسك رول")
    if on_cooldown(-author.id, 3.0):
        return await say("هدّي شوي وجرب مرة ثانية")

    top, bottom = guild.get_role(ZONE_TOP_ROLE_ID), guild.get_role(ZONE_BOTTOM_ROLE_ID)
    if not top or not bottom:
        return await say("حدد `ZONE_TOP_ROLE_ID` و `ZONE_BOTTOM_ROLE_ID` أول")
    if not guild.me.guild_permissions.manage_roles:
        return await say("البوت ما عنده صلاحية إدارة الرولات")
    if guild.me.top_role.position <= top.position:
        return await say("رول البوت لازم يكون فوق فاصل الرولات الخاصة (الأعلى)")
    if len(guild.roles) >= 250:
        return await say("وصل السيرفر لحد الرولات (250) كلم الإدارة")
    if tag_mode() == "on" and member.id not in OWNER_IDS:
        fresh_member = await fetch_fresh(guild, member.id) or member
        if not member_has_tag(fresh_member):
            return await say(f"ما أقدر أعطي {member.mention} الرول الخاص لأنه مو حاط تاق السيرفر")

    role = None
    try:
        role = await guild.create_role(
            name=name, permissions=discord.Permissions.none(), colour=discord.Colour.default(),
            hoist=False, mentionable=False,
            reason=f"رول خاص أنشأه {author} ({author.id}) للعضو {member} ({member.id})",
        )
        role = await move_into_zone(guild, role.id)
        await member.add_roles(role, reason=f"رول خاص من {author} ({author.id})")
        if links is not None:
            await links.update_one(
                {"guild_id": guild.id, "role_id": role.id},
                {"$set": {"user_id": member.id}},
                upsert=True,
            )
    except (discord.HTTPException, ValueError) as e:
        if role is not None:
            try:
                await role.delete(reason="تراجع : فشل إعداد الرول الخاص")
            except discord.HTTPException:
                pass
            if links is not None:
                await links.delete_many({"guild_id": guild.id, "role_id": role.id})
        if isinstance(e, ValueError):
            detail = str(e)
        elif isinstance(e, discord.HTTPException):
            detail = f"ديسكورد رفض العملية ({e.text or e.status})"
        else:
            detail = "خطأ غير معروف"
        return await say(f"ما تم إنشاء الرول : {detail}")

    await send_create_log(guild, author, member, role, message.channel, name)
    text = f"تم إنشاء الرول {role.mention} وربطه بالعضو {member.mention}"
    if EDIT_CHANNEL_ID:
        text += f"\nيقدر يعدله بنفسه من <#{EDIT_CHANNEL_ID}> بكتابة تعديل"
    await message.reply(text, mention_author=False,
                        allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=[member]))


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or not message.guild:
        return
    content = message.content.strip()

    # ── أمر العضو: تعديل ──
    if content == "تعديل" and message.channel.id == EDIT_CHANNEL_ID:
        roles, err = await get_user_roles(message.author)
        if err:
            return await temp_reply(message, err)
        panel = PanelView(message.guild, message.author.id, roles)
        kw = send_kwargs(await panel.render(message.author))
        if V2:
            kw["allowed_mentions"] = discord.AllowedMentions.none()
        else:
            kw["content"] = message.author.mention
            kw["allowed_mentions"] = discord.AllowedMentions(users=[message.author])
        panel.message = await message.channel.send(**kw)
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        return

    # ── أمر أدمن التكت : خاص @عضو الاسم ──
    if re.match(r"^خاص(?=\s|<@|$)", content):
        try:
            await handle_create_role(message, content)
        except Exception:
            traceback.print_exc()
            try:
                await message.reply("صار خطأ غير متوقع حاول مرة ثانية", mention_author=False)
            except discord.HTTPException:
                pass
        return

    # ── أوامر الإدارة ──
    if not is_staff(message.author):
        return

    if content.startswith("ربط") and not content.startswith("ربط تلقائي"):
        if links is None:
            return await message.reply("قاعدة البيانات غير متصلة حالياً", mention_author=False)
        if not message.mentions or not message.role_mentions:
            return await message.reply("الاستخدام : `ربط @عضو @رول` (تقدر تربط أكثر من رول لنفس العضو)", mention_author=False)
        member, role = message.mentions[0], message.role_mentions[0]
        err = check_role(message.guild, role)
        if err:
            return await message.reply(err, mention_author=False)
        if role not in member.roles:
            return await message.reply("العضو ما عنده هذا الرول", mention_author=False)
        taken = await links.find_one({"guild_id": message.guild.id, "role_id": role.id})
        if taken and taken["user_id"] != member.id:
            return await message.reply(f"هذا الرول مربوط بعضو ثاني (<@{taken['user_id']}>)", mention_author=False)
        if taken:
            return await message.reply("هذا الرول مربوط بالعضو من قبل", mention_author=False)
        await links.update_one(
            {"guild_id": message.guild.id, "role_id": role.id},
            {"$set": {"user_id": member.id}},
            upsert=True,
        )
        count = await links.count_documents({"guild_id": message.guild.id, "user_id": member.id})
        return await message.reply(
            f"تم ربط {role.mention} بالعضو {member.mention} (مجموع رولاته المربوطة : {count})",
            mention_author=False)

    if content.startswith("فك الربط"):
        if links is None:
            return await message.reply("قاعدة البيانات غير متصلة حالياً", mention_author=False)
        if not message.mentions:
            return await message.reply(
                "الاستخدام : `فك الربط @عضو` (يفك كل رولاته) أو `فك الربط @عضو @رول` (رول واحد)",
                mention_author=False)
        member = message.mentions[0]
        flt = {"guild_id": message.guild.id, "user_id": member.id}
        if message.role_mentions:
            flt["role_id"] = message.role_mentions[0].id
        res = await links.delete_many(flt)
        txt = f"تم فك الربط ({res.deleted_count})" if res.deleted_count else "ما فيه ربط مطابق"
        return await message.reply(txt, mention_author=False)

    if content == "قائمة الرولات":
        if links is None:
            return await message.reply("قاعدة البيانات غير متصلة حالياً", mention_author=False)
        lines = []
        async for d in links.find({"guild_id": message.guild.id}):
            lines.append(f"<@{d['user_id']}> ← <@&{d['role_id']}>")
        if not lines:
            return await message.reply("ما فيه أي رول مربوط للحين", mention_author=False)
        chunk, chunks = "", []
        for ln in lines:
            if len(chunk) + len(ln) > 3800:
                chunks.append(chunk)
                chunk = ""
            chunk += ln + "\n"
        chunks.append(chunk)
        for i, c in enumerate(chunks[:10], 1):
            await message.channel.send(embed=discord.Embed(
                title=f"الرولات المربوطة ({len(lines)})" + (f" - {i}/{len(chunks)}" if len(chunks) > 1 else ""),
                description=c, color=BRAND_COLOR))
        return

    if content == "مسح تلقائي":
        if links is None:
            return await message.reply("قاعدة البيانات غير متصلة حالياً", mention_author=False)
        top = message.guild.get_role(ZONE_TOP_ROLE_ID)
        bottom = message.guild.get_role(ZONE_BOTTOM_ROLE_ID)
        if not top or not bottom:
            return await message.reply("حدد `ZONE_TOP_ROLE_ID` و `ZONE_BOTTOM_ROLE_ID` أول", mention_author=False)
        linked_roles = {d["role_id"] async for d in links.find({"guild_id": message.guild.id})}
        added, multi, skipped = 0, [], 0
        for role in message.guild.roles:
            if not (bottom.position < role.position < top.position) or role.id in linked_roles:
                continue
            if check_role(message.guild, role):
                skipped += 1
                continue
            owners = [m for m in role.members if not m.bot]
            if len(owners) == 1:
                await links.update_one(
                    {"guild_id": message.guild.id, "role_id": role.id},
                    {"$set": {"user_id": owners[0].id}},
                    upsert=True,
                )
                added += 1
            else:
                multi.append(role.mention)
        e = discord.Embed(title="نتيجة المسح التلقائي", color=BRAND_COLOR)
        e.add_field(name="تم ربطها", value=str(added), inline=True)
        e.add_field(name="رولات مرفوضة (صلاحيات/ترتيب)", value=str(skipped), inline=True)
        if multi:
            e.add_field(name=f"رولات فيها أكثر من عضو أو ما فيها أحد ({len(multi)})",
                        value=" ".join(multi)[:1000], inline=False)
            e.set_footer(text="هذي اربطها يدوي بأمر : ربط @عضو @رول")
        return await message.reply(embed=e, mention_author=False)


# ══════════════════════════════════════════════
#  تقييم أدمن التكت : أمر رايك + بطاقة صورة + إحصائيات تراكمية لكل أدمن
#  يحتاج ملفات الخط بجانب main.py : Lalezar-Regular.ttf و DejaVuSans-Bold.ttf و DejaVuSans.ttf
# ══════════════════════════════════════════════
import math
# ── رسم بطاقة التقييم (Pillow) ──
import glob
import datetime as _dt
from pymongo import ReturnDocument
from PIL import Image, ImageDraw, ImageFont, ImageFilter, features as _pil_features

try:
    import arabic_reshaper
    try:
        from bidi import get_display as _bidi_display          # إصدارات python-bidi الجديدة
    except ImportError:
        from bidi.algorithm import get_display as _bidi_display   # الإصدارات القديمة
    _HAS_SHAPER = True
except Exception:
    _HAS_SHAPER = False
_HAS_RAQM = _pil_features.check("raqm")

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_font_cache: dict = {}
CARD_W, CARD_H = 1280, 720
C_BRAND = (163, 161, 209)
C_WHITE = (245, 244, 252)
C_MUTED = (178, 175, 210)
C_GOLD = (243, 213, 138)


def _find_font(patterns):
    for d in (_BASE_DIR, os.path.join(_BASE_DIR, "fonts"), os.getcwd(), os.path.join(os.getcwd(), "fonts")):
        for p in patterns:
            hits = sorted(glob.glob(os.path.join(d, p)))
            if hits:
                return hits[0]
    return None


def _load_font(kind: str, size: int):
    key = (kind, size)
    if key in _font_cache:
        return _font_cache[key]
    if kind == "main":
        path = _find_font(["Lalezar*.ttf", "DejaVuSans-Bold.ttf"])
    else:
        path = _find_font(["DejaVuSans-Bold.ttf", "DejaVuSans.ttf"])
    try:
        font = ImageFont.truetype(path, size) if path else ImageFont.load_default()
    except Exception:
        font = ImageFont.load_default()
    _font_cache[key] = font
    return font


def _needs_fallback(text: str) -> bool:
    """الخط الأساسي يغطي العربي واللاتيني فقط أي رموز ثانية نرسمها بخط DejaVu"""
    for ch in text:
        o = ord(ch)
        if o < 0x250 or 0x600 <= o <= 0x6FF or 0x750 <= o <= 0x77F or 0xFB50 <= o <= 0xFDFF \
                or 0xFE70 <= o <= 0xFEFF or 0x2000 <= o <= 0x206F:
            continue
        return True
    return False


def _font_for(text: str, size: int):
    return _load_font("fallback" if _needs_fallback(text) else "main", size)


def _shape(text: str) -> str:
    if _HAS_RAQM:
        return text
    if _HAS_SHAPER:
        return _bidi_display(arabic_reshaper.reshape(text))
    return text


def _text_w(d, text: str, font) -> float:
    return d.textlength(_shape(text), font=font)


def _fit_font(d, text: str, size: int, max_w: int):
    while size > 14:
        f = _font_for(text, size)
        if _text_w(d, text, f) <= max_w:
            return f, text
        size -= 2
    f = _font_for(text, 14)
    while len(text) > 2 and _text_w(d, text + "…", f) > max_w:
        text = text[:-1]
    return f, text + "…"


def _put(d, xy, text: str, font, fill, anchor: str = "rm"):
    d.text(xy, _shape(text), font=font, fill=fill, anchor=anchor)


def _times_ar(n: int) -> str:
    if n == 1:
        return "مرة واحدة"
    if n == 2:
        return "مرتين"
    if 3 <= n <= 10:
        return f"{n} مرات"
    return f"{n} مرة"


def _round_rect(layer, box, radius, fill=None, outline=None, width=2):
    ImageDraw.Draw(layer).rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def _circle_avatar(data, size: int, letter: str):
    ss = 4
    big = size * ss
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, big - 1, big - 1), fill=255)
    mask = mask.resize((size, size), Image.LANCZOS)
    img = None
    if data:
        try:
            img = Image.open(io.BytesIO(data)).convert("RGBA").resize((size, size), Image.LANCZOS)
        except Exception:
            img = None
    if img is None:
        img = Image.new("RGBA", (size, size), C_BRAND + (255,))
        dd = ImageDraw.Draw(img)
        f = _font_for(letter, int(size * 0.5))
        dd.text((size / 2, size / 2), _shape(letter), font=f, fill=(40, 36, 78), anchor="mm")
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    return out


def _star_points(cx, cy, r_out, r_in):
    pts = []
    for i in range(10):
        ang = -math.pi / 2 + i * math.pi / 5
        r = r_out if i % 2 == 0 else r_in
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


def _sparkle(layer, cx, cy, r, alpha=150):
    d = ImageDraw.Draw(layer)
    pts = [(cx, cy - r), (cx + r * 0.22, cy - r * 0.22), (cx + r, cy), (cx + r * 0.22, cy + r * 0.22),
           (cx, cy + r), (cx - r * 0.22, cy + r * 0.22), (cx - r, cy), (cx - r * 0.22, cy - r * 0.22)]
    d.polygon(pts, fill=(235, 232, 255, alpha))


def render_rating_card(info: dict, admin_avatar, customer_avatar) -> bytes:
    """info : admin_name, admin_user, customer_name, customer_user, scores, avg, rounded,
    ticket_no, when, stats{tickets, rated, dist{1..5}, avg_all}"""
    W, H = CARD_W, CARD_H
    # خلفية متدرجة
    base = Image.new("RGBA", (W, H))
    bd = ImageDraw.Draw(base)
    top, bot = (27, 24, 48), (46, 38, 84)
    for y in range(H):
        t = y / (H - 1)
        bd.line([(0, y), (W, y)], fill=tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3)) + (255,))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((-160, -200, 520, 380), fill=(163, 161, 209, 70))
    gd.ellipse((760, 380, 1440, 960), fill=(130, 110, 200, 60))
    glow = glow.filter(ImageFilter.GaussianBlur(110))
    img = Image.alpha_composite(base, glow)

    panels = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    fill_p, edge_p = (255, 255, 255, 20), (163, 161, 209, 95)
    left_box = (36, 36, 396, 684)
    _round_rect(panels, left_box, 30, fill_p, edge_p)
    _round_rect(panels, (424, 150, 824, 300), 26, fill_p, edge_p)
    _round_rect(panels, (844, 150, 1244, 300), 26, fill_p, edge_p)
    _round_rect(panels, (424, 324, 1244, 544), 26, fill_p, edge_p)
    _round_rect(panels, (424, 568, 1244, 684), 26, fill_p, edge_p)
    # شرائح الإحصائيات
    tile_fill = (255, 255, 255, 18)
    _round_rect(panels, (56, 190, 208, 290), 20, tile_fill)
    _round_rect(panels, (224, 190, 376, 290), 20, tile_fill)
    for i in range(3):
        cy = 364 + i * 64
        _round_rect(panels, (560, cy - 13, 990, cy + 13), 13, (255, 255, 255, 32))
    for i in range(5):
        cy = 350 + i * 46 + 23
        _round_rect(panels, (160, cy - 8, 296, cy + 8), 8, (255, 255, 255, 30))
    img = Image.alpha_composite(img, panels)

    spark = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for (sx, sy, sr, sa) in [(410, 30, 9, 170), (1258, 300, 8, 130), (1258, 556, 11, 150),
                             (22, 360, 8, 120), (410, 702, 8, 120), (1110, 704, 9, 150), (1262, 40, 7, 110)]:
        _sparkle(spark, sx, sy, sr, sa)
    img = Image.alpha_composite(img, spark)

    d = ImageDraw.Draw(img)
    stats = info["stats"]
    dist = stats["dist"]

    # ── اللوحة اليسرى : إحصائيات الأدمن ──
    cx = 216
    _put(d, (cx, 76), "إحصائيات الأدمن", _load_font("main", 36), C_WHITE, "mm")
    f, t = _fit_font(d, info["admin_name"], 40, 310)
    _put(d, (cx, 128), t, f, C_BRAND, "mm")
    f, t = _fit_font(d, "@" + info["admin_user"], 24, 310)
    _put(d, (cx, 166), t, f, C_MUTED, "mm")

    for (tx0, tx1, num, label) in [(56, 208, stats["tickets"], "التكتات المستلمة"),
                                   (224, 376, stats["rated"], "عدد التقييمات")]:
        mid = (tx0 + tx1) // 2
        _put(d, (mid, 224), str(num), _load_font("main", 52), C_WHITE, "mm")
        _put(d, (mid, 266), label, _load_font("main", 22), C_MUTED, "mm")

    _put(d, (cx, 322), "توزيع التقييمات", _load_font("main", 28), C_WHITE, "mm")
    rated_n = max(stats["rated"], 1)
    for i, score in enumerate((5, 4, 3, 2, 1)):
        cy = 350 + i * 46 + 23
        n = dist.get(score, 0)
        _put(d, (376, cy), f"{score} من 5", _load_font("main", 26), C_WHITE, "rm")
        if n > 0:
            wfill = max(int(136 * n / rated_n), 12)
            d.rounded_rectangle((296 - wfill, cy - 8, 296, cy + 8), radius=8, fill=C_BRAND)
        _put(d, (56, cy), _times_ar(n) if n else "0", _load_font("main", 22), C_MUTED, "lm")

    d.line([(60, 594), (372, 594)], fill=(163, 161, 209, 80), width=2)
    _put(d, (376, 639), "المتوسط العام", _load_font("main", 28), C_WHITE, "rm")
    _put(d, (56, 639), f"{stats['avg_all']:.2f} / 5", _load_font("main", 34), C_GOLD, "lm")

    # ── الجهة اليمنى : رأس البطاقة ──
    _put(d, (1244, 74), "تقييم خدمة العملاء", _load_font("main", 58), C_WHITE, "rm")
    _put(d, (424, 66), "RAV", _load_font("main", 50), C_BRAND, "lm")
    d.text((428, 104), "STAFF RATING", font=_load_font("fallback", 15), fill=C_MUTED, anchor="lm")
    _put(d, (1244, 124), f"تكت رقم {info['ticket_no']}   |   {info['when']}", _load_font("main", 24), C_MUTED, "rm")

    # ── بطاقتا الأدمن والعميل ──
    for (box, label, name, user, avatar) in [
        ((844, 150, 1244, 300), "الأدمن", info["admin_name"], info["admin_user"], admin_avatar),
        ((424, 150, 824, 300), "العميل", info["customer_name"], info["customer_user"], customer_avatar),
    ]:
        x0, y0, x1, y1 = box
        av = _circle_avatar(avatar, 104, (name or "?")[:1])
        ring = Image.new("RGBA", (112, 112), (0, 0, 0, 0))
        ImageDraw.Draw(ring).ellipse((0, 0, 111, 111), outline=C_BRAND + (255,), width=3)
        ax = x1 - 22 - 104
        ay = y0 + (y1 - y0 - 104) // 2
        img.alpha_composite(ring, (ax - 4, ay - 4))
        img.alpha_composite(av, (ax, ay))
        tx = ax - 20
        d = ImageDraw.Draw(img)
        _put(d, (tx, y0 + 36), label, _load_font("main", 24), C_MUTED, "rm")
        f, t = _fit_font(d, name, 38, tx - x0 - 16)
        _put(d, (tx, y0 + 78), t, f, C_WHITE, "rm")
        f, t = _fit_font(d, "@" + user, 22, tx - x0 - 16)
        _put(d, (tx, y0 + 118), t, f, C_BRAND, "rm")

    # ── درجات النواحي الثلاث ──
    for i, (label, score) in enumerate(zip(RATING_CRITERIA, info["scores"])):
        cy = 364 + i * 64
        _put(d, (1214, cy), label, _load_font("main", 32), C_WHITE, "rm")
        wfill = int(430 * score / 5)
        d.rounded_rectangle((990 - wfill, cy - 13, 990, cy + 13), radius=13, fill=C_BRAND)
        _put(d, (458, cy), f"{score} / 5", _load_font("main", 32), C_GOLD, "lm")

    # ── التقييم العام ──
    _put(d, (1214, 604), "التقييم العام", _load_font("main", 34), C_WHITE, "rm")
    for i in range(5):
        scx, scy = 1214 - 24 - i * 56, 652
        filled = i < info["rounded"]
        d.polygon(_star_points(scx, scy, 22, 9), fill=C_GOLD if filled else (255, 255, 255, 38))
    _put(d, (460, 626), f"{info['avg']:.2f}", _load_font("main", 92), C_WHITE, "lm")
    _put(d, (452 + int(_text_w(d, f"{info['avg']:.2f}", _load_font("main", 92))) + 18, 640), "/ 5",
         _load_font("main", 36), C_MUTED, "lm")

    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()


# ── منطق التقييم : الأمر + القوائم + الإحصائيات + الإرسال بعد إغلاق التكت ──
RATING_COMMAND = "رايك"
RATING_ADMIN_ROLE_IDS = {1465057908554334220, 1425199301956599888}   # رولات أدمن التكت (غيرهم يتجاهلهم البوت)
RATINGS_CHANNEL_ID = 1570941057926172713          # روم إرسال التقييم بعد إقفال التكت
TICKET_LOG_CHANNEL_ID = 1550546365338099803       # لوق التكت (البوت يراقبه ليعرف إن التكت انقفل)
RATING_PING_HERE = True                           # منشن @here مع كل تقييم (False لإيقافه)
RATING_CRITERIA = ["أسلوب التعامل", "حل المشكلة", "سرعة الرد"]   # النواحي الثلاث
RATING_OPTIONS = [(5, "ممتاز"), (4, "جيد جدا"), (3, "جيد"), (2, "مقبول"), (1, "ضعيف")]
RATING_SWEEP_SECONDS = 60
RATING_MAX_ATTEMPTS = 5
RATING_TZ = _dt.timezone(_dt.timedelta(hours=3))

rating_tickets = mongo["rav_roles"]["rating_tickets"] if mongo is not None else None
rating_stats = mongo["rav_roles"]["rating_stats"] if mongo is not None else None
_rt_locks: dict[int, asyncio.Lock] = {}
_rating_sweep_started = False


def rt_lock(channel_id: int) -> asyncio.Lock:
    return _rt_locks.setdefault(channel_id, asyncio.Lock())


def rt_key(guild_id: int, channel_id: int) -> str:
    return f"{guild_id}:{channel_id}"


def is_rating_admin(member) -> bool:
    return any(r.id in RATING_ADMIN_ROLE_IDS for r in getattr(member, "roles", []))


def ticket_number(name) -> str:
    name = name or ""
    m = re.search(r"(\d+)\s*$", name) or re.search(r"(\d+)", name)
    return m.group(1) if m else (name or "?")


def person_info(member) -> dict:
    return {
        "id": member.id,
        "name": member.display_name,
        "user": member.name,
        "avatar": member.display_avatar.replace(size=256, format="png").url,
    }


def find_ticket_customer(channel, admin):
    """يحدد صاحب التكت من صلاحيات الروم (أول عضو عادي مضاف للتكت)"""
    for target, ow in getattr(channel, "overwrites", {}).items():
        if not isinstance(target, discord.Member) or target.bot or target.id == admin.id:
            continue
        if is_rating_admin(target) or is_staff(target):
            continue
        if ow.view_channel is False:
            continue
        return target
    return None


async def fetch_url_bytes(url: str):
    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.get(url, timeout=aiohttp.ClientTimeout(total=6)) as r:
                if r.status == 200:
                    return await r.read()
    except Exception:
        pass
    return None


async def rating_inc_tickets(guild_id: int, admin_id: int, delta: int):
    await rating_stats.update_one({"_id": f"{guild_id}:{admin_id}"}, {"$inc": {"tickets": delta}}, upsert=True)


class RatingView(discord.ui.View):
    """قوائم التقييم : العميل يختار درجة لكل ناحية ثم يضغط إرسال"""

    def __init__(self, guild_id: int, channel_id: int, customer, admin):
        super().__init__(timeout=6 * 3600)
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.customer_id = customer.id
        self.customer_mention = customer.mention
        self.admin_mention = admin.mention
        self.values: list = [None] * len(RATING_CRITERIA)
        self.build()

    def build_embed(self) -> discord.Embed:
        lines = [f"{label} : {f'{v} من 5' if v else 'لم يتم الاختيار'}"
                 for label, v in zip(RATING_CRITERIA, self.values)]
        desc = (f"{self.customer_mention} نرجو تقييم الأدمن {self.admin_mention} من القوائم تحت ثم اضغط إرسال التقييم\n\n"
                + "\n".join(lines))
        return discord.Embed(title="تقييم الخدمة", description=desc, color=BRAND_COLOR)

    def build(self):
        self.clear_items()
        for i, label in enumerate(RATING_CRITERIA):
            options = [discord.SelectOption(label=f"{score} من 5 - {txt}", value=str(score),
                                            default=(self.values[i] == score))
                       for score, txt in RATING_OPTIONS]
            sel = discord.ui.Select(placeholder=label, options=options, row=i)
            sel.callback = self._make_cb(i)
            self.add_item(sel)
        btn = discord.ui.Button(label="إرسال التقييم", style=discord.ButtonStyle.primary,
                                disabled=any(v is None for v in self.values), row=len(RATING_CRITERIA))
        btn.callback = self.on_submit
        self.add_item(btn)

    def _make_cb(self, i: int):
        async def cb(interaction: discord.Interaction):
            self.values[i] = int(interaction.data["values"][0])
            self.build()
            await interaction.response.edit_message(embed=self.build_embed(), view=self)
        return cb

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.customer_id:
            await interaction.response.send_message("هذا التقييم مو لك", ephemeral=True)
            return False
        return True

    async def on_submit(self, interaction: discord.Interaction):
        if any(v is None for v in self.values):
            return await interaction.response.send_message("اختر تقييم لكل القوائم أول", ephemeral=True)
        await interaction.response.defer()
        scores = list(self.values)
        avg = round(sum(scores) / len(scores), 2)
        rounded = min(5, max(1, int(avg + 0.5)))
        key = rt_key(self.guild_id, self.channel_id)
        async with rt_lock(self.channel_id):
            res = await rating_tickets.update_one(
                {"_id": key, "state": "requested"},
                {"$set": {"state": "rated", "scores": scores, "avg": avg, "rounded": rounded,
                          "rated_at": discord.utils.utcnow()}})
        if res.matched_count == 0:
            return await interaction.followup.send("تم تقييم هذا التكت مسبقا", ephemeral=True)
        self.stop()
        e = discord.Embed(title="تم استلام تقييمك", description="شكرا لك رأيك يساعدنا نطور الخدمة",
                          color=BRAND_COLOR)
        await interaction.edit_original_response(content=None, embed=e, view=None)


async def rating_request(message: discord.Message):
    """الأدمن كتب أمر التقييم داخل تكت"""
    guild, channel, admin = message.guild, message.channel, message.author
    if rating_tickets is None or rating_stats is None:
        return await message.reply("قاعدة البيانات غير متصلة حالياً", mention_author=False, delete_after=8)

    mentioned = [m for m in message.mentions if not m.bot and m.id != admin.id]
    customer = mentioned[0] if mentioned else find_ticket_customer(channel, admin)
    if customer is None:
        return await message.reply("ما قدرت أحدد العميل اكتب الأمر مع منشن العميل مثل : رايك @العميل",
                                   mention_author=False, delete_after=10)

    key = rt_key(guild.id, channel.id)
    async with rt_lock(channel.id):
        doc = await rating_tickets.find_one({"_id": key})
        if doc and doc.get("state") != "requested":
            return await message.reply("تم تقييم هذا التكت مسبقا", mention_author=False, delete_after=8)

        people = {"admin": person_info(admin), "customer": person_info(customer)}
        if doc is None:
            await rating_tickets.insert_one({
                "_id": key, "guild_id": guild.id, "channel_id": channel.id,
                "channel_name": getattr(channel, "name", ""), "state": "requested",
                "requested_at": discord.utils.utcnow(), **people})
            await rating_inc_tickets(guild.id, admin.id, 1)
        else:
            old_admin = doc["admin"]["id"]
            if old_admin != admin.id:
                await rating_inc_tickets(guild.id, old_admin, -1)
                await rating_inc_tickets(guild.id, admin.id, 1)
            await rating_tickets.update_one({"_id": key}, {"$set": people})
            if doc.get("panel_id"):
                try:
                    old = await channel.fetch_message(doc["panel_id"])
                    await old.delete()
                except discord.HTTPException:
                    pass

        view = RatingView(guild.id, channel.id, customer, admin)
        msg = await channel.send(
            content=customer.mention, embed=view.build_embed(), view=view,
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=[customer]))
        await rating_tickets.update_one({"_id": key}, {"$set": {"panel_id": msg.id}})

    try:
        await message.delete()
    except discord.HTTPException:
        pass


async def rating_finalize(guild_id: int, channel_id: int):
    """بعد إقفال التكت : يحدّث إحصائيات الأدمن ويرسل البطاقة في روم التقييمات (مرة واحدة فقط)"""
    if rating_tickets is None or rating_stats is None:
        return
    key = rt_key(guild_id, channel_id)
    doc = await rating_tickets.find_one_and_update(
        {"_id": key, "state": "rated", "attempts": {"$not": {"$gte": RATING_MAX_ATTEMPTS}}},
        {"$set": {"state": "sending"}})
    if not doc:
        return
    try:
        guild = bot.get_guild(guild_id)
        if guild is None:
            raise RuntimeError("السيرفر غير موجود في الكاش")

        snap = doc.get("snapshot")
        if snap is None:
            s = await rating_stats.find_one_and_update(
                {"_id": f"{guild_id}:{doc['admin']['id']}"},
                {"$inc": {"rated": 1, f"dist.{doc['rounded']}": 1, "sum_avg": doc["avg"]}},
                upsert=True, return_document=ReturnDocument.AFTER)
            snap = {"tickets": int(s.get("tickets", 0)), "rated": int(s.get("rated", 0)),
                    "dist": {str(i): int((s.get("dist") or {}).get(str(i), 0)) for i in range(1, 6)},
                    "sum_avg": float(s.get("sum_avg", 0.0))}
            await rating_tickets.update_one({"_id": key}, {"$set": {"snapshot": snap}})

        stats = {"tickets": max(snap["tickets"], 1), "rated": snap["rated"],
                 "dist": {i: snap["dist"][str(i)] for i in range(1, 6)},
                 "avg_all": snap["sum_avg"] / max(snap["rated"], 1)}
        admin_p, cust_p = doc["admin"], doc["customer"]
        info = {
            "admin_name": admin_p["name"], "admin_user": admin_p["user"],
            "customer_name": cust_p["name"], "customer_user": cust_p["user"],
            "scores": doc["scores"], "avg": doc["avg"], "rounded": doc["rounded"],
            "ticket_no": ticket_number(doc.get("channel_name")),
            "when": _dt.datetime.now(RATING_TZ).strftime("%Y/%m/%d"),
            "stats": stats,
        }
        a_bytes = await fetch_url_bytes(admin_p["avatar"])
        c_bytes = await fetch_url_bytes(cust_p["avatar"])
        png = await asyncio.to_thread(render_rating_card, info, a_bytes, c_bytes)

        ch = guild.get_channel(RATINGS_CHANNEL_ID) or await bot.fetch_channel(RATINGS_CHANNEL_ID)
        text = (("@here\n" if RATING_PING_HERE else "")
                + f"تقييم جديد للأدمن <@{admin_p['id']}> من العميل <@{cust_p['id']}> - تكت رقم {info['ticket_no']}")
        await ch.send(content=text, file=discord.File(io.BytesIO(png), filename="rating.png"),
                      allowed_mentions=discord.AllowedMentions(everyone=RATING_PING_HERE, users=False, roles=False))
        await rating_tickets.update_one({"_id": key}, {"$set": {"state": "done"}})
    except Exception:
        traceback.print_exc()
        await rating_tickets.update_one({"_id": key}, {"$set": {"state": "rated"}, "$inc": {"attempts": 1}})


def _message_text(message: discord.Message) -> str:
    parts = [message.content]
    for e in message.embeds:
        parts += [e.title, e.description, e.footer.text if e.footer else None, e.author.name if e.author else None]
        for f in e.fields:
            parts += [f.name, f.value]
    parts += [a.filename for a in message.attachments]
    return "\n".join(p for p in parts if p).lower()


async def rating_check_log(message: discord.Message):
    """رسالة جديدة في لوق التكت : إذا تخص تكت مقيَّم ننتظر إقفاله نرسل التقييم"""
    text = _message_text(message)
    if not text:
        return
    pending = [d async for d in rating_tickets.find({"guild_id": message.guild.id, "state": "rated"})]
    hits = []
    for d in pending:
        name = (d.get("channel_name") or "").lower()
        if str(d["channel_id"]) in text or (len(name) >= 4 and re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text)):
            hits.append(d)
    if not hits:
        # احتياط : اللوق ما فيه آيدي أو اسم الروم نطابق بآيدي العميل إذا عنده تكت واحد فقط
        by_customer = [d for d in pending if str(d["customer"]["id"]) in text]
        if len(by_customer) == 1:
            hits = by_customer
    for d in hits:
        asyncio.create_task(rating_finalize(d["guild_id"], d["channel_id"]))


async def rating_sweep_loop():
    """يلتقط التكتات اللي انحذفت والبوت كان طافي أو فاته الحدث"""
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            pending = [d async for d in rating_tickets.find(
                {"state": "rated", "attempts": {"$not": {"$gte": RATING_MAX_ATTEMPTS}}})]
            for d in pending:
                g = bot.get_guild(d["guild_id"])
                if g is not None and g.get_channel_or_thread(d["channel_id"]) is None:
                    await rating_finalize(d["guild_id"], d["channel_id"])
        except Exception:
            traceback.print_exc()
        await asyncio.sleep(RATING_SWEEP_SECONDS)


@bot.listen("on_ready")
async def rating_start_sweep():
    global _rating_sweep_started
    if rating_tickets is None or _rating_sweep_started:
        return
    _rating_sweep_started = True
    bot.rating_task = asyncio.create_task(rating_sweep_loop())


@bot.listen("on_guild_channel_delete")
async def rating_on_channel_delete(channel):
    if rating_tickets is not None:
        asyncio.create_task(rating_finalize(channel.guild.id, channel.id))


@bot.listen("on_message")
async def rating_on_message(message: discord.Message):
    if not message.guild:
        return
    if message.channel.id == TICKET_LOG_CHANNEL_ID:
        if rating_tickets is not None:
            try:
                await rating_check_log(message)
            except Exception:
                traceback.print_exc()
        return
    if message.author.bot:
        return
    if not re.fullmatch(rf"{re.escape(RATING_COMMAND)}(?:\s+<@!?\d+>)?", message.content.strip()):
        return
    if not is_rating_admin(message.author) or not is_ticket_channel(message.channel):
        return
    try:
        await rating_request(message)
    except Exception:
        traceback.print_exc()


# ══════════════════════════════════════════════
#  أمر استلام : الأدمن يستلم التكت والبوت يعلن ذلك ويمنشنه
# ══════════════════════════════════════════════
# الكلمات تُكتب بصيغة موحدة (بدون همزات) لأن الرسالة تُوحَّد بـ normalize_ar قبل المقارنة
CLAIM_TICKET_WORDS = {"استلام", "استلم", "استلام التكت", "استلم التكت"}


def match_command(content: str, words: set) -> bool:
    """يوحّد الحروف ويشيل المسافات الزايدة ثم يقارن مع الكلمات"""
    text = " ".join(normalize_ar(content.strip()).split())
    return text in words


async def handle_claim_ticket(message: discord.Message):
    channel, author = message.channel, message.author
    if not is_ticket_channel(channel):
        return
    if not (is_ticket_admin(author) or is_rating_admin(author)):
        return
    print(f"استلام تكت #{getattr(channel, 'name', '?')} ({channel.id}) بواسطة {author} ({author.id})")
    await channel.send(
        f"تم استلام التكت من قبل الاداري {author.mention}",
        allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=[author]))
    try:
        await message.delete()
    except discord.HTTPException:
        pass


@bot.listen("on_message")
async def claim_ticket_on_message(message: discord.Message):
    if message.author.bot or not message.guild:
        return
    if not match_command(message.content, CLAIM_TICKET_WORDS):
        return
    try:
        await handle_claim_ticket(message)
    except Exception:
        traceback.print_exc()


# ══════════════════════════════════════════════
#  أمر إنهاء : يقفل التكت ويحذف الروم
# ══════════════════════════════════════════════
# الكلمات بصيغة موحدة (بدون همزات) : إنهاء / أنهاء / انهاء كلها تتحول إلى "انهاء"
END_TICKET_WORDS = {
    "انهاء", "انها", "انهي",
    "انهاء التكت", "انها التكت", "انهي التكت",
}
END_TICKET_DELAY = 5   # ثواني الانتظار بين القفل والحذف
_ending_tickets: set[int] = set()


async def lock_ticket_channel(channel, guild, reason: str):
    """يمنع الكتابة في التكت (يقفله) قبل حذفه"""
    if isinstance(channel, discord.Thread):
        await channel.edit(locked=True, reason=reason)
        return
    for target in list(channel.overwrites):
        if isinstance(target, discord.Member) and not is_ticket_admin(target):
            ow = channel.overwrites_for(target)
            ow.send_messages = False
            ow.add_reactions = False
            await channel.set_permissions(target, overwrite=ow, reason=reason)
    ow = channel.overwrites_for(guild.default_role)
    ow.send_messages = False
    ow.add_reactions = False
    await channel.set_permissions(guild.default_role, overwrite=ow, reason=reason)


async def handle_end_ticket(message: discord.Message):
    channel, author, guild = message.channel, message.author, message.guild
    if not is_ticket_channel(channel):
        return
    if not (is_ticket_admin(author) or is_rating_admin(author)):
        return
    if channel.id in _ending_tickets:
        return

    me = guild.me
    perms = channel.permissions_for(me)
    needed = perms.manage_threads if isinstance(channel, discord.Thread) else perms.manage_channels
    if not needed:
        return await message.reply("ما عندي صلاحية إدارة الرومات لإنهاء هذا التكت", mention_author=False)

    _ending_tickets.add(channel.id)
    reason = f"إنهاء التكت بواسطة {author} ({author.id})"
    try:
        await message.reply(
            f"تم إنهاء التكت وسيتم قفل الروم وحذفه بعد {END_TICKET_DELAY} ثواني",
            mention_author=False, allowed_mentions=discord.AllowedMentions.none())
        try:
            await lock_ticket_channel(channel, guild, reason)
        except discord.HTTPException:
            traceback.print_exc()
        await asyncio.sleep(END_TICKET_DELAY)
        print(f"إنهاء تكت #{getattr(channel, 'name', '?')} ({channel.id}) بواسطة {author} ({author.id})")
        await channel.delete(reason=reason)
    except discord.HTTPException as e:
        _ending_tickets.discard(channel.id)
        traceback.print_exc()
        try:
            await channel.send(f"ما قدرت أحذف الروم : {e.text or e.status}")
        except discord.HTTPException:
            pass
    else:
        _ending_tickets.discard(channel.id)


@bot.listen("on_message")
async def end_ticket_on_message(message: discord.Message):
    if message.author.bot or not message.guild:
        return
    if not match_command(message.content, END_TICKET_WORDS):
        return
    try:
        await handle_end_ticket(message)
    except Exception:
        traceback.print_exc()


# ══════════════════════════════════════════════
#  التشغيل + سيرفر Keep-Alive
# ══════════════════════════════════════════════
async def start_web():
    async def ok(_):
        return web.Response(text="alive")
    app = web.Application()
    app.router.add_get("/", ok)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8080"))).start()


@bot.event
async def setup_hook():
    await bot.tree.sync()
    bot.tag_task = asyncio.create_task(tag_sweep_loop())
    print(f"وضع التاق : {tag_mode()}")


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} ({bot.user.id})")


async def main():
    discord.utils.setup_logging()
    if not TOKEN:
        raise RuntimeError("TOKEN فارغ! ضع توكن البوت في main.py داخل Wispbyte قبل التشغيل.")
    await start_web()
    delay = 900
    while True:
        try:
            await bot.login(TOKEN)
            break
        except discord.HTTPException as e:
            if e.status != 429:
                raise
            print(f"ديسكورد حاظر الاتصال مؤقتاً (429) نعيد المحاولة بعد {delay // 60} دقيقة")
            await asyncio.sleep(delay)
            delay = min(delay * 2, 3600)
    try:
        await bot.connect()
    finally:
        await bot.close()


asyncio.run(main())

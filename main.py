"""Aviakassa Telegram boti.

Oqim: salom -> qayerdan -> qayerga -> reys turi -> uchish sanasi
      -> (qaytish sanasi) -> bagaj -> narx + "Sotib olish" tugmasi.

Narxlar Aviasales (Travelpayouts) API'dan olinadi.
Kerakli muhit o'zgaruvchilari (Environment Variables):
    BOT_TOKEN  - BotFather bergan token
    TP_TOKEN   - Travelpayouts API token
    TP_MARKER  - Travelpayouts partner raqami (ixtiyoriy, daromad uchun)
    CURRENCY   - valyuta, standart: usd (masalan: usd, rub, eur)
"""
import calendar
import logging
import os
from datetime import date, timedelta

import httpx
from telegram import InlineKeyboardButton as Btn
from telegram import InlineKeyboardMarkup as Markup
from telegram import Update
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO
)
log = logging.getLogger("bobur-bot")

BOT_TOKEN = os.getenv("BOT_TOKEN")
TP_TOKEN = os.getenv("TP_TOKEN")
TP_MARKER = os.getenv("TP_MARKER", "")
CURRENCY = os.getenv("CURRENCY", "usd").lower()

API_URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
SITE_URL = "https://www.aviasales.com"

CITIES = {
    "TAS": "Toshkent",
    "SKD": "Samarqand",
    "BHK": "Buxoro",
    "AZN": "Andijon",
    "NMA": "Namangan",
    "FEG": "Farg'ona",
    "UGC": "Urganch",
    "NCU": "Nukus",
    "KSQ": "Qarshi",
    "TMJ": "Termiz",
    "IST": "Istanbul",
    "MOW": "Moskva",
    "LED": "Sankt-Peterburg",
    "DXB": "Dubay",
    "JED": "Jidda",
    "ALA": "Almati",
    "FRU": "Bishkek",
    "ICN": "Seul",
    "DEL": "Dehli",
}

BAGGAGE = {
    "none": "Bagajsiz (faqat qo'l yuki)",
    "20": "20 kg bagaj",
    "30": "30 kg bagaj",
}

MONTHS = [
    "Yanvar", "Fevral", "Mart", "Aprel", "May", "Iyun",
    "Iyul", "Avgust", "Sentabr", "Oktabr", "Noyabr", "Dekabr",
]
WEEKDAYS = ["Du", "Se", "Ch", "Pa", "Ju", "Sh", "Ya"]
MAX_DAYS_AHEAD = 330


def city_name(code: str) -> str:
    return CITIES.get(code, code)


def fmt_date(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d.%m.%Y")


async def send(update: Update, text: str, kb: Markup | None = None) -> None:
    """Tugma bosilgan bo'lsa xabarni tahrirlaydi, aks holda yangi xabar yuboradi."""
    query = update.callback_query
    if query:
        try:
            await query.edit_message_text(text, reply_markup=kb)
        except BadRequest as exc:
            log.debug("edit skipped: %s", exc)
    else:
        await update.effective_message.reply_text(text, reply_markup=kb)


# ---------- Klaviaturalar ----------

def city_kb(step: str, exclude: str | None = None) -> Markup:
    rows, row = [], []
    for code, name in CITIES.items():
        if code == exclude:
            continue
        row.append(Btn(name, callback_data=f"city:{step}:{code}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([Btn("✏️ Boshqa shahar (kod bilan)", callback_data=f"other:{step}")])
    return Markup(rows)


def calendar_kb(kind: str, year: int, month: int, min_date: date) -> Markup:
    rows = [[Btn(f"{MONTHS[month - 1]} {year}", callback_data="noop")]]
    rows.append([Btn(d, callback_data="noop") for d in WEEKDAYS])
    max_date = date.today() + timedelta(days=MAX_DAYS_AHEAD)
    for week in calendar.Calendar(0).monthdayscalendar(year, month):
        row = []
        for day in week:
            if day == 0:
                row.append(Btn(" ", callback_data="noop"))
                continue
            d = date(year, month, day)
            if d < min_date or d > max_date:
                row.append(Btn("·", callback_data="noop"))
            else:
                row.append(Btn(str(day), callback_data=f"day:{kind}:{d.isoformat()}"))
        rows.append(row)

    prev_y, prev_m = (year, month - 1) if month > 1 else (year - 1, 12)
    next_y, next_m = (year, month + 1) if month < 12 else (year + 1, 1)
    nav = []
    if (prev_y, prev_m) >= (min_date.year, min_date.month):
        nav.append(Btn("◀️", callback_data=f"cal:{kind}:{prev_y}-{prev_m}"))
    if (next_y, next_m) <= (max_date.year, max_date.month):
        nav.append(Btn("▶️", callback_data=f"cal:{kind}:{next_y}-{next_m}"))
    if nav:
        rows.append(nav)
    return Markup(rows)


# ---------- Qadamlar ----------

async def ask_from(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await send(update, "🛫 Qayerdan uchasiz?", city_kb("from"))


async def ask_to(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    ud = ctx.user_data
    await send(
        update,
        f"📍 Qayerdan: {city_name(ud['from'])}\n\n🛬 Qayerga uchasiz?",
        city_kb("to", exclude=ud["from"]),
    )


async def ask_trip(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    ud = ctx.user_data
    kb = Markup(
        [
            [Btn("➡️ Bir tomonga", callback_data="trip:oneway")],
            [Btn("🔁 Borib-qaytish", callback_data="trip:round")],
        ]
    )
    await send(
        update,
        f"✈️ {city_name(ud['from'])} → {city_name(ud['to'])}\n\nReys turini tanlang:",
        kb,
    )


async def ask_date(
    update: Update,
    ctx: ContextTypes.DEFAULT_TYPE,
    kind: str,
    year: int | None = None,
    month: int | None = None,
) -> None:
    ud = ctx.user_data
    min_date = date.today() if kind == "dep" else date.fromisoformat(ud["dep"])
    year = year or min_date.year
    month = month or min_date.month
    title = "📅 Uchish sanasini tanlang:" if kind == "dep" else "📅 Qaytish sanasini tanlang:"
    await send(update, title, calendar_kb(kind, year, month, min_date))


async def ask_bag(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    kb = Markup([[Btn(label, callback_data=f"bag:{key}")] for key, label in BAGGAGE.items()])
    await send(update, "🧳 Bagajni tanlang:", kb)


def buy_url(link: str) -> str:
    url = SITE_URL + link if link.startswith("/") else link
    if TP_MARKER:
        url += ("&" if "?" in url else "?") + f"marker={TP_MARKER}"
    return url


def fmt_price(value) -> str:
    return f"{int(round(float(value))):,}".replace(",", " ") + f" {CURRENCY.upper()}"


def fmt_duration(minutes) -> str:
    minutes = int(minutes)
    return f"{minutes // 60} soat {minutes % 60} daqiqa"


def fmt_transfers(n) -> str:
    return "To'g'ridan-to'g'ri" if not n else f"{n} ta almashinuv"


async def run_search(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    ud = ctx.user_data
    await send(update, "🔎 Eng yaxshi narxlar qidirilmoqda...")

    round_trip = ud.get("trip") == "round"
    params = {
        "origin": ud["from"],
        "destination": ud["to"],
        "departure_at": ud["dep"],
        "one_way": "false" if round_trip else "true",
        "currency": CURRENCY,
        "sorting": "price",
        "limit": 3,
        "token": TP_TOKEN,
    }
    if round_trip:
        params["return_at"] = ud["ret"]

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.get(API_URL, params=params)
            resp.raise_for_status()
            offers = resp.json().get("data", [])
    except Exception:
        log.exception("Narx qidirishda xatolik")
        await send(
            update,
            "⚠️ Narxlarni olishda xatolik bo'ldi. Birozdan keyin qayta urinib ko'ring.",
            Markup([[Btn("🔄 Qayta qidirish", callback_data="new")]]),
        )
        return

    header = f"✈️ {city_name(ud['from'])} → {city_name(ud['to'])}\n📅 Uchish: {fmt_date(ud['dep'])}\n"
    if round_trip:
        header += f"🔙 Qaytish: {fmt_date(ud['ret'])}\n"
    header += f"🧳 Bagaj: {BAGGAGE[ud['bag']]}\n"

    again = [Btn("🔄 Yangi qidiruv", callback_data="new")]
    if not offers:
        await send(
            update,
            header + "\n😔 Bu sanalar uchun chipta topilmadi. Boshqa sanalarni sinab ko'ring.",
            Markup([again]),
        )
        return

    lines, buttons = [header], []
    for i, offer in enumerate(offers, start=1):
        airline = f"{offer.get('airline', '')} {offer.get('flight_number', '')}".strip()
        block = [f"{i}) ✈️ {airline}"]
        if offer.get("departure_at"):
            block.append(f"   🕒 Uchish: {offer['departure_at'][:16].replace('T', ' ')}")
        if round_trip and offer.get("return_at"):
            block.append(f"   🔙 Qaytish: {offer['return_at'][:16].replace('T', ' ')}")
        block.append(f"   🔁 {fmt_transfers(offer.get('transfers'))}")
        if offer.get("duration"):
            block.append(f"   ⏱ Yo'lda: {fmt_duration(offer['duration'])}")
        block.append(f"   💰 Narx: {fmt_price(offer['price'])}")
        lines.append("\n".join(block))
        if offer.get("link"):
            buttons.append(
                [Btn(f"🛒 Sotib olish: {fmt_price(offer['price'])}", url=buy_url(offer["link"]))]
            )

    lines.append(
        "ℹ️ Narx — avia chipta narxi (Aviasales ma'lumoti). "
        "Bagaj bilan yakuniy narx to'lov sahifasida ko'rinadi."
    )
    buttons.append(again)
    await send(update, "\n\n".join(lines), Markup(buttons))


# ---------- Handlerlar ----------

async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    ctx.user_data.clear()
    name = update.effective_user.first_name if update.effective_user else "mehmon"
    kb = Markup([[Btn("✈️ Bilet qidirish", callback_data="new")]])
    await update.effective_message.reply_text(
        f"Assalomu alaykum, {name}! 👋\n"
        "Aviakassa botiga xush kelibsiz.\n\n"
        "Men sizga eng arzon aviachiptani topib beraman.",
        reply_markup=kb,
    )


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    data = query.data
    ud = ctx.user_data

    if data == "noop":
        return

    if data == "new":
        ud.clear()
        await ask_from(update, ctx)

    elif data.startswith("other:"):
        ud["await"] = data.split(":")[1]
        await send(
            update,
            "✏️ Shahar yoki aeroport kodini yozing (3 ta harf).\nMasalan: TAS, IST, DXB, SVO",
        )

    elif data.startswith("city:"):
        _, step, code = data.split(":")
        if step == "from":
            ud["from"] = code
            await ask_to(update, ctx)
        else:
            ud["to"] = code
            await ask_trip(update, ctx)

    elif data.startswith("trip:"):
        ud["trip"] = data.split(":")[1]
        await ask_date(update, ctx, "dep")

    elif data.startswith("cal:"):
        _, kind, ym = data.split(":")
        year, month = map(int, ym.split("-"))
        await ask_date(update, ctx, kind, year, month)

    elif data.startswith("day:"):
        _, kind, iso = data.split(":")
        if kind == "dep":
            ud["dep"] = iso
            if ud.get("trip") == "round":
                await ask_date(update, ctx, "ret")
            else:
                await ask_bag(update, ctx)
        else:
            ud["ret"] = iso
            await ask_bag(update, ctx)

    elif data.startswith("bag:"):
        ud["bag"] = data.split(":")[1]
        await run_search(update, ctx)


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    ud = ctx.user_data
    step = ud.get("await")
    if not step:
        await update.message.reply_text("Boshlash uchun /start ni bosing.")
        return

    code = update.message.text.strip().upper()
    if len(code) != 3 or not code.isalpha():
        await update.message.reply_text("Iltimos, 3 ta harfdan iborat kod yozing. Masalan: TAS")
        return
    if step == "to" and code == ud.get("from"):
        await update.message.reply_text("Uchish va qo'nish joyi bir xil bo'lmasligi kerak.")
        return

    ud.pop("await")
    if step == "from":
        ud["from"] = code
        await ask_to(update, ctx)
    else:
        ud["to"] = code
        await ask_trip(update, ctx)


def main() -> None:
    if not BOT_TOKEN or not TP_TOKEN:
        raise SystemExit("BOT_TOKEN va TP_TOKEN muhit o'zgaruvchilari o'rnatilmagan.")
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    log.info("Bot ishga tushdi")
    app.run_polling()


if __name__ == "__main__":
    main()

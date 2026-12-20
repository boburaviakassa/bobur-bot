"""
price_alerts.py - Narx kuzatuvi moduli (aiogram 3.x)

Mijoz yo'nalish + sana + (ixtiyoriy) maqsadli narxni kiritadi.
Bot har 3 soatda Aviasales (Travelpayouts API) dan narxni tekshiradi va
narx tushganda yoki maqsadli narxga yetganda mijozga xabar yuboradi.

O'rnatish:
    pip install aiogram aiohttp aiosqlite

.env / muhit o'zgaruvchilari:
    TP_TOKEN  = Travelpayouts API token (travelpayouts.com, bepul)
    TP_MARKER = Travelpayouts partner marker (komissiya uchun, ixtiyoriy)
    DB_PATH   = bot.db (ixtiyoriy)

Botga ulash (main.py ichida):
    from price_alerts import router as alerts_router, init_alerts_db, alert_worker
    dp.include_router(alerts_router)
    await init_alerts_db()
    asyncio.create_task(alert_worker(bot))

Menyuga tugma qo'shish: callback_data="alert:menu" bo'lgan tugma yoki /kuzat buyrug'i.

DIQQAT: get_lang() ni o'z botingizdagi til saqlash joyiga moslang.
"""
import asyncio
import logging
import os
import re
from datetime import date, datetime

import aiohttp
import aiosqlite
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramForbiddenError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message)

log = logging.getLogger("price_alerts")
router = Router()

DB_PATH = os.getenv("DB_PATH", "bot.db")
TP_TOKEN = os.getenv("TP_TOKEN", "")
TP_MARKER = os.getenv("TP_MARKER", "")
API_URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
CHECK_EVERY_SEC = 3 * 60 * 60   # har 3 soatda
MAX_ALERTS_PER_USER = 5
MIN_DROP = 0.03                 # kamida 3% tushsa xabar beramiz

POPULAR_ROUTES = [
    ("MOW", "KSQ"), ("KSQ", "MOW"),
    ("MOW", "TAS"), ("TAS", "MOW"),
    ("MOW", "SKD"), ("SKD", "MOW"),
    ("MOW", "BHK"), ("BHK", "MOW"),
]

T = {
    "uz": {
        "menu_title": "🔔 Narx kuzatuvi\nNarx tushganda sizga o'zim xabar beraman.",
        "btn_new": "➕ Yangi kuzatuv",
        "btn_list": "📋 Kuzatuvlarim",
        "btn_other": "✍️ Boshqa yo'nalish",
        "ask_route": "Yo'nalishni tanlang:",
        "ask_other": "Yo'nalishni shahar kodlari bilan yozing.\nMasalan: MOW KSQ",
        "bad_route": "❌ Format noto'g'ri. Masalan: MOW KSQ",
        "ask_date": "Uchish sanasini yozing (KK.OO.YYYY).\nMasalan: 28.12.2026",
        "bad_date": "❌ Sana noto'g'ri yoki o'tib ketgan. Masalan: 28.12.2026",
        "ask_price": "Qaysi narxdan arzon bo'lsa xabar beray? (₽ da, raqam)\nFaqat narx tushganda xabar kerak bo'lsa: 0",
        "bad_price": "❌ Faqat raqam yozing. Masalan: 9000 yoki 0",
        "saved": "✅ Kuzatuv yoqildi!\n✈️ {o} → {d}\n📅 {dt}\n🎯 Maqsad: {tp}\nNarx tushishi bilan xabar beraman.",
        "any_drop": "har qanday tushish",
        "limit": "❌ Eng ko'pi bilan {n} ta kuzatuv qo'yish mumkin. Eskisini o'chiring.",
        "none": "Hozircha kuzatuvlaringiz yo'q.",
        "list_title": "📋 Kuzatuvlaringiz (o'chirish uchun bosing):",
        "deleted": "🗑 Kuzatuv o'chirildi.",
        "drop": "🔔 Narx tushdi!",
        "target": "🎯 Maqsadli narxga yetdi!",
        "before": "oldin {p} ₽",
        "buy": "🎫 Sotib olish",
        "flight": "Reys",
        "now_found": "🎯 Hozirning o'zida {tp} ₽ dan arzon reyslar bor:",
        "now_none": "ℹ️ Hozircha {tp} ₽ ga reys yo'q. Eng arzoni: {p} ₽. Narx tushsa xabar beraman.",
        "no_data": "ℹ️ Hozircha bu sana uchun narx topilmadi. Paydo bo'lishi bilan xabar beraman.",
        "btn_search": "🔍 Narxni ko'rish",
        "search_head": "✈️ {o} → {d}, {dt}\nAviasales bo'yicha to'g'ri reyslar:",
        "search_none": "ℹ️ Bu sana uchun to'g'ri reys narxi topilmadi.",
        "search_alert": "🔔 Narx tushsa xabar bering",
    },
    "ru": {
        "menu_title": "🔔 Отслеживание цен\nЯ сам сообщу, когда цена снизится.",
        "btn_new": "➕ Новое отслеживание",
        "btn_list": "📋 Мои отслеживания",
        "btn_other": "✍️ Другое направление",
        "ask_route": "Выберите направление:",
        "ask_other": "Напишите направление кодами городов.\nНапример: MOW KSQ",
        "bad_route": "❌ Неверный формат. Например: MOW KSQ",
        "ask_date": "Напишите дату вылета (ДД.ММ.ГГГГ).\nНапример: 28.12.2026",
        "bad_date": "❌ Неверная или прошедшая дата. Например: 28.12.2026",
        "ask_price": "При какой цене сообщить? (в ₽, число)\nЕсли нужно только при снижении цены: 0",
        "bad_price": "❌ Напишите только число. Например: 9000 или 0",
        "saved": "✅ Отслеживание включено!\n✈️ {o} → {d}\n📅 {dt}\n🎯 Цель: {tp}\nСообщу, как только цена снизится.",
        "any_drop": "любое снижение",
        "limit": "❌ Максимум {n} отслеживаний. Удалите старое.",
        "none": "У вас пока нет отслеживаний.",
        "list_title": "📋 Ваши отслеживания (нажмите, чтобы удалить):",
        "deleted": "🗑 Отслеживание удалено.",
        "drop": "🔔 Цена снизилась!",
        "target": "🎯 Достигнута целевая цена!",
        "before": "было {p} ₽",
        "buy": "🎫 Купить",
        "flight": "Рейс",
        "now_found": "🎯 Прямо сейчас есть рейсы дешевле {tp} ₽:",
        "now_none": "ℹ️ Пока нет рейсов до {tp} ₽. Самый дешёвый: {p} ₽. Сообщу, если цена снизится.",
        "no_data": "ℹ️ Пока нет цен на эту дату. Сообщу, как только появятся.",
        "btn_search": "🔍 Посмотреть цены",
        "search_head": "✈️ {o} → {d}, {dt}\nПрямые рейсы по данным Aviasales:",
        "search_none": "ℹ️ На эту дату цен на прямые рейсы не найдено.",
        "search_alert": "🔔 Сообщить, если цена снизится",
    },
    "en": {
        "menu_title": "🔔 Price alerts\nI'll message you when the price drops.",
        "btn_new": "➕ New alert",
        "btn_list": "📋 My alerts",
        "btn_other": "✍️ Other route",
        "ask_route": "Choose a route:",
        "ask_other": "Write the route with city codes.\nExample: MOW KSQ",
        "bad_route": "❌ Wrong format. Example: MOW KSQ",
        "ask_date": "Enter the departure date (DD.MM.YYYY).\nExample: 28.12.2026",
        "bad_date": "❌ Invalid or past date. Example: 28.12.2026",
        "ask_price": "Notify me when the price is below? (in ₽, number)\nOnly on any price drop: 0",
        "bad_price": "❌ Numbers only. Example: 9000 or 0",
        "saved": "✅ Alert is on!\n✈️ {o} → {d}\n📅 {dt}\n🎯 Target: {tp}\nI'll notify you as soon as the price drops.",
        "any_drop": "any drop",
        "limit": "❌ Maximum {n} alerts. Delete an old one first.",
        "none": "You have no alerts yet.",
        "list_title": "📋 Your alerts (tap to delete):",
        "deleted": "🗑 Alert deleted.",
        "drop": "🔔 Price dropped!",
        "target": "🎯 Target price reached!",
        "before": "was {p} ₽",
        "buy": "🎫 Buy",
        "flight": "Flight",
        "now_found": "🎯 There are flights under {tp} ₽ right now:",
        "now_none": "ℹ️ No flights up to {tp} ₽ yet. Cheapest: {p} ₽. I'll notify you if it drops.",
        "no_data": "ℹ️ No prices for this date yet. I'll notify you once they appear.",
        "btn_search": "🔍 Check prices",
        "search_head": "✈️ {o} → {d}, {dt}\nDirect flights via Aviasales:",
        "search_none": "ℹ️ No direct-flight prices found for this date.",
        "search_alert": "🔔 Notify me if the price drops",
    },
}


async def get_lang(user_id: int) -> str:
    """O'zingizning til saqlash joyingizga moslang (users jadvali va h.k.)."""
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            cur = await db.execute("SELECT lang FROM users WHERE user_id=?", (user_id,))
            row = await cur.fetchone()
            if row and row[0] in T:
                return row[0]
    except Exception:
        pass
    return "uz"


# ----------------------------------------------------------------- DB
async def init_alerts_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                origin TEXT NOT NULL,
                dest TEXT NOT NULL,
                fly_date TEXT NOT NULL,
                target INTEGER NOT NULL DEFAULT 0,
                last_price INTEGER,
                active INTEGER NOT NULL DEFAULT 1
            )"""
        )
        await db.commit()


# ------------------------------------------------------------ handlers
class AlertFSM(StatesGroup):
    route = State()
    other_route = State()
    fly_date = State()
    price = State()


def menu_kb(t):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t["btn_search"], callback_data="px:start")],
        [InlineKeyboardButton(text=t["btn_new"], callback_data="alert:new")],
        [InlineKeyboardButton(text=t["btn_list"], callback_data="alert:list")],
    ])


@router.message(Command("kuzat"))
async def cmd_kuzat(m: Message, state: FSMContext):
    await state.clear()
    t = T[await get_lang(m.from_user.id)]
    await m.answer(t["menu_title"], reply_markup=menu_kb(t))


@router.callback_query(F.data == "alert:menu")
async def cb_menu(c: CallbackQuery, state: FSMContext):
    await state.clear()
    t = T[await get_lang(c.from_user.id)]
    await c.message.answer(t["menu_title"], reply_markup=menu_kb(t))
    await c.answer()


@router.callback_query(F.data == "alert:new")
async def cb_new(c: CallbackQuery, state: FSMContext):
    t = T[await get_lang(c.from_user.id)]
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT COUNT(*) FROM alerts WHERE user_id=? AND active=1", (c.from_user.id,))
        (cnt,) = await cur.fetchone()
    if cnt >= MAX_ALERTS_PER_USER:
        await c.message.answer(t["limit"].format(n=MAX_ALERTS_PER_USER))
        return await c.answer()
    rows = []
    for i in range(0, len(POPULAR_ROUTES), 2):
        rows.append([
            InlineKeyboardButton(text=f"{o} → {d}", callback_data=f"alert:r:{o}-{d}")
            for o, d in POPULAR_ROUTES[i:i + 2]
        ])
    rows.append([InlineKeyboardButton(text=t["btn_other"], callback_data="alert:other")])
    await state.set_state(AlertFSM.route)
    await c.message.answer(t["ask_route"], reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await c.answer()


@router.callback_query(F.data.startswith("alert:r:"))
async def cb_route(c: CallbackQuery, state: FSMContext):
    o, d = c.data.split(":")[2].split("-")
    await state.update_data(origin=o, dest=d)
    t = T[await get_lang(c.from_user.id)]
    await state.set_state(AlertFSM.fly_date)
    await c.message.answer(t["ask_date"])
    await c.answer()


@router.callback_query(F.data == "alert:other")
async def cb_other(c: CallbackQuery, state: FSMContext):
    t = T[await get_lang(c.from_user.id)]
    await state.set_state(AlertFSM.other_route)
    await c.message.answer(t["ask_other"])
    await c.answer()


@router.message(AlertFSM.other_route)
async def got_other_route(m: Message, state: FSMContext):
    t = T[await get_lang(m.from_user.id)]
    mt = re.match(r"^\s*([A-Za-z]{3})[\s\-–>→]+([A-Za-z]{3})\s*$", m.text or "")
    if not mt:
        return await m.answer(t["bad_route"])
    await state.update_data(origin=mt.group(1).upper(), dest=mt.group(2).upper())
    await state.set_state(AlertFSM.fly_date)
    await m.answer(t["ask_date"])


@router.message(AlertFSM.fly_date)
async def got_date(m: Message, state: FSMContext):
    t = T[await get_lang(m.from_user.id)]
    try:
        d = datetime.strptime((m.text or "").strip(), "%d.%m.%Y").date()
        if d < date.today():
            raise ValueError
    except ValueError:
        return await m.answer(t["bad_date"])
    await state.update_data(fly_date=d.isoformat())
    await state.set_state(AlertFSM.price)
    await m.answer(t["ask_price"])


@router.message(AlertFSM.price)
async def got_price(m: Message, state: FSMContext):
    t = T[await get_lang(m.from_user.id)]
    txt = (m.text or "").replace(" ", "")
    if not txt.isdigit():
        return await m.answer(t["bad_price"])
    target = int(txt)
    data = await state.get_data()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO alerts (user_id, origin, dest, fly_date, target) VALUES (?,?,?,?,?)",
            (m.from_user.id, data["origin"], data["dest"], data["fly_date"], target))
        await db.commit()
    await state.clear()
    dt = datetime.fromisoformat(data["fly_date"]).strftime("%d.%m.%Y")
    await m.answer(t["saved"].format(
        o=data["origin"], d=data["dest"], dt=dt,
        tp=f"{target} ₽" if target else t["any_drop"]))

    # Darhol tekshiramiz: mijoz aytgan narxga hozir reys bormi?
    async with aiohttp.ClientSession() as session:
        flights = await fetch_flights(session, data["origin"], data["dest"], data["fly_date"])
    if not flights:
        return await m.answer(t["no_data"])
    if target > 0:
        matching = [f for f in flights if f["price"] <= target]
        if matching:
            await m.answer(t["now_found"].format(tp=target) + "\n\n" + flights_text(t, matching),
                           reply_markup=flights_kb(t, matching))
        else:
            await m.answer(t["now_none"].format(tp=target, p=flights[0]["price"]))
    # boshlang'ich narxni saqlab qo'yamiz - keyingi tushishni solishtirish uchun
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE alerts SET last_price=? WHERE user_id=? AND origin=? AND dest=? "
            "AND fly_date=? AND last_price IS NULL",
            (flights[0]["price"], m.from_user.id, data["origin"], data["dest"], data["fly_date"]))
        await db.commit()


@router.callback_query(F.data == "alert:list")
async def cb_list(c: CallbackQuery):
    t = T[await get_lang(c.from_user.id)]
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT id, origin, dest, fly_date, target FROM alerts WHERE user_id=? AND active=1",
            (c.from_user.id,))
        rows = await cur.fetchall()
    if not rows:
        await c.message.answer(t["none"])
        return await c.answer()
    kb = []
    for i, o, d, fd, tg in rows:
        dt = datetime.fromisoformat(fd).strftime("%d.%m")
        label = f"🗑 {o}→{d} {dt}" + (f" ≤{tg}₽" if tg else "")
        kb.append([InlineKeyboardButton(text=label, callback_data=f"alert:del:{i}")])
    await c.message.answer(t["list_title"], reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
    await c.answer()


@router.callback_query(F.data.startswith("alert:del:"))
async def cb_del(c: CallbackQuery):
    t = T[await get_lang(c.from_user.id)]
    aid = int(c.data.split(":")[2])
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE alerts SET active=0 WHERE id=? AND user_id=?", (aid, c.from_user.id))
        await db.commit()
    await c.message.answer(t["deleted"])
    await c.answer()


# ------------------------------------------------- narxni ko'rish (Aviasales API)
class PriceFSM(StatesGroup):
    other_route = State()
    fly_date = State()


@router.message(Command("narx"))
async def cmd_narx(m: Message, state: FSMContext):
    await state.clear()
    await ask_search_route(m, m.from_user.id)


@router.callback_query(F.data == "px:start")
async def cb_px_start(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await ask_search_route(c.message, c.from_user.id)
    await c.answer()


async def ask_search_route(msg: Message, uid: int):
    t = T[await get_lang(uid)]
    rows = []
    for i in range(0, len(POPULAR_ROUTES), 2):
        rows.append([
            InlineKeyboardButton(text=f"{o} → {d}", callback_data=f"px:r:{o}-{d}")
            for o, d in POPULAR_ROUTES[i:i + 2]
        ])
    rows.append([InlineKeyboardButton(text=t["btn_other"], callback_data="px:other")])
    await msg.answer(t["ask_route"], reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("px:r:"))
async def cb_px_route(c: CallbackQuery, state: FSMContext):
    o, d = c.data.split(":")[2].split("-")
    await state.update_data(origin=o, dest=d)
    await state.set_state(PriceFSM.fly_date)
    t = T[await get_lang(c.from_user.id)]
    await c.message.answer(t["ask_date"])
    await c.answer()


@router.callback_query(F.data == "px:other")
async def cb_px_other(c: CallbackQuery, state: FSMContext):
    await state.set_state(PriceFSM.other_route)
    t = T[await get_lang(c.from_user.id)]
    await c.message.answer(t["ask_other"])
    await c.answer()


@router.message(PriceFSM.other_route)
async def px_got_route(m: Message, state: FSMContext):
    t = T[await get_lang(m.from_user.id)]
    mt = re.match(r"^\s*([A-Za-z]{3})[\s\-–>→]+([A-Za-z]{3})\s*$", m.text or "")
    if not mt:
        return await m.answer(t["bad_route"])
    await state.update_data(origin=mt.group(1).upper(), dest=mt.group(2).upper())
    await state.set_state(PriceFSM.fly_date)
    await m.answer(t["ask_date"])


@router.message(PriceFSM.fly_date)
async def px_got_date(m: Message, state: FSMContext):
    t = T[await get_lang(m.from_user.id)]
    try:
        d = datetime.strptime((m.text or "").strip(), "%d.%m.%Y").date()
        if d < date.today():
            raise ValueError
    except ValueError:
        return await m.answer(t["bad_date"])
    data = await state.get_data()
    await state.clear()
    async with aiohttp.ClientSession() as session:
        flights = await fetch_flights(session, data["origin"], data["dest"], d.isoformat())
    if not flights:
        return await m.answer(t["search_none"])
    head = t["search_head"].format(o=data["origin"], d=data["dest"], dt=d.strftime("%d.%m.%Y"))
    kb = flights_kb(t, flights)
    rows = list(kb.inline_keyboard) if kb else []
    rows.append([InlineKeyboardButton(text=t["search_alert"], callback_data="alert:new")])
    await m.answer(head + "\n\n" + flights_text(t, flights),
                   reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


# -------------------------------------------------------------- worker
async def fetch_flights(session: aiohttp.ClientSession, origin: str, dest: str,
                        fly_date: str, limit: int = 10):
    """Berilgan sana uchun to'g'ridan-to'g'ri reyslar, narx bo'yicha o'sish tartibida."""
    params = {
        "origin": origin, "destination": dest, "departure_at": fly_date,
        "direct": "true", "currency": "rub", "sorting": "price",
        "limit": limit, "token": TP_TOKEN,
    }
    try:
        async with session.get(API_URL, params=params,
                               timeout=aiohttp.ClientTimeout(total=20)) as r:
            if r.status != 200:
                log.warning("API status %s for %s-%s %s", r.status, origin, dest, fly_date)
                return []
            js = await r.json()
    except Exception as e:
        log.warning("API error: %s", e)
        return []
    flights = []
    for x in js.get("data") or []:
        link = ""
        if x.get("link"):
            link = "https://www.aviasales.ru" + x["link"]
            if TP_MARKER:
                link += ("&" if "?" in link else "?") + f"marker={TP_MARKER}"
        flights.append({
            "price": int(x["price"]),
            "flight": f'{x.get("airline", "")}{x.get("flight_number", "")}',
            "dep": (x.get("departure_at") or "")[:16].replace("T", " "),
            "link": link,
        })
    return flights


def flights_text(t, flights, limit=5):
    out = []
    for f in flights[:limit]:
        line = f"💰 {f['price']} ₽ · 🛫 {f['flight']} {f['dep']}"
        out.append(line)
    return "\n".join(out)


def flights_kb(t, flights, limit=3):
    rows = [[InlineKeyboardButton(text=f"{t['buy']} · {f['price']} ₽", url=f["link"])]
            for f in flights[:limit] if f["link"]]
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


async def check_all(bot: Bot):
    today = date.today().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE alerts SET active=0 WHERE fly_date < ?", (today,))
        await db.commit()
        cur = await db.execute(
            "SELECT id, user_id, origin, dest, fly_date, target, last_price "
            "FROM alerts WHERE active=1")
        rows = await cur.fetchall()

    groups = {}
    for r in rows:
        groups.setdefault((r[2], r[3], r[4]), []).append(r)

    async with aiohttp.ClientSession() as session:
        for (o, d, fd), items in groups.items():
            flights = await fetch_flights(session, o, d, fd)
            await asyncio.sleep(0.4)  # API ni qiynamaslik uchun
            if not flights:
                continue
            price = flights[0]["price"]
            for aid, uid, _, _, _, target, last in items:
                # mijoz aytgan narxga to'g'ri keladigan barcha reyslar
                matching = [f for f in flights if target > 0 and f["price"] <= target]
                hit_target = bool(matching) and (last is None or price < last)
                dropped = last is not None and price <= last * (1 - MIN_DROP)
                if hit_target:
                    await notify(bot, uid, o, d, fd, matching, last, True)
                elif dropped:
                    await notify(bot, uid, o, d, fd, flights, last, False)
                async with aiosqlite.connect(DB_PATH) as db:
                    await db.execute("UPDATE alerts SET last_price=? WHERE id=?", (price, aid))
                    await db.commit()


async def notify(bot: Bot, uid: int, o: str, d: str, fd: str, flights: list,
                 last, hit_target: bool):
    t = T[await get_lang(uid)]
    dt = datetime.fromisoformat(fd).strftime("%d.%m.%Y")
    lines = [
        t["target"] if hit_target else t["drop"], "",
        f"✈️ {o} → {d}",
        f"📅 {dt}",
    ]
    if last:
        lines.append("(" + t["before"].format(p=last) + ")")
    lines += ["", flights_text(t, flights)]
    kb = flights_kb(t, flights)
    try:
        await bot.send_message(uid, "\n".join(lines), reply_markup=kb)
    except TelegramForbiddenError:  # mijoz botni bloklagan
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE alerts SET active=0 WHERE user_id=?", (uid,))
            await db.commit()
    except Exception as e:
        log.warning("notify failed for %s: %s", uid, e)


async def alert_worker(bot: Bot):
    while True:
        try:
            await check_all(bot)
        except Exception:
            log.exception("check_all failed")
        await asyncio.sleep(CHECK_EVERY_SEC)

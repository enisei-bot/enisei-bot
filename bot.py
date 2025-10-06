# -*- coding: utf-8 -*-
"""
Енисей-Норд — сбор заявки в личке и пересылка в чат менеджеров.
Aiogram v3.7+ (parse_mode через DefaultBotProperties).
"""

import os
import asyncio
import logging
from datetime import datetime

from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, StateFilter
from aiogram.filters.command import CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import StatesGroup, State
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from aiogram.exceptions import (
    TelegramForbiddenError,
    TelegramBadRequest,
    TelegramNetworkError,
    TelegramNotFound,
)

# ---------------------- ЛОГИ ----------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)

# ---------------------- ENV -----------------------
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN пуст в .env")

RAW_GROUP_ID = os.getenv("MANAGER_CHAT_ID", "").strip()
if not RAW_GROUP_ID:
    raise RuntimeError("MANAGER_CHAT_ID пуст в .env")
try:
    GROUP_CHAT_ID = int(RAW_GROUP_ID)  # пример: -10027195860147
except ValueError:
    raise RuntimeError(f"MANAGER_CHAT_ID должен быть числом, сейчас: {RAW_GROUP_ID!r}")

# ---------------------- BOT/DP --------------------
bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML),
)

dp = Dispatcher(storage=MemoryStorage())

# ---------------------- FSM ----------------------
class LeadForm(StatesGroup):
    transport = State()
    route = State()
    cargo = State()
    places = State()
    weight_dims = State()
    door2door = State()
    addresses = State()
    contact = State()

# -------------------- КЛАВИАТУРЫ -----------------
TRANSPORT_KB = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="✈️ Авиа", callback_data="transport_avia")],
    [InlineKeyboardButton(text="🚢 Море",  callback_data="transport_sea")],
])

def yesno_kb(prefix: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Да",  callback_data=f"{prefix}_yes"),
        InlineKeyboardButton(text="Нет", callback_data=f"{prefix}_no"),
    ]])

# --------------- БЕЗОПАСНЫЕ ОТПРАВКИ --------------
async def safe_send_user(user_id: int, text: str, **kw) -> bool:
    """Отправка пользователю без падений на блок/таймаут/не найден."""
    try:
        await bot.send_message(chat_id=user_id, text=text, disable_web_page_preview=True, **kw)
        return True
    except (TelegramForbiddenError, TelegramNotFound, TelegramBadRequest) as e:
        logging.warning(f"user {user_id}: недоступен ({e.__class__.__name__})")
        return False
    except TelegramNetworkError as e:
        logging.warning(f"user {user_id}: сетевая ошибка: {e}")
        return False
    except Exception as e:
        logging.exception(f"user {user_id}: неожиданная ошибка отправки: {e}")
        return False

async def safe_send_group(chat_id: int, text: str, **kw) -> bool:
    """Отправка в чат менеджеров без падений."""
    try:
        await bot.send_message(chat_id=chat_id, text=text, **kw)
        return True
    except (TelegramForbiddenError, TelegramNotFound, TelegramBadRequest) as e:
        logging.warning(f"group {chat_id}: недоступен/бот не добавлен ({e.__class__.__name__})")
        return False
    except TelegramNetworkError as e:
        logging.warning(f"group {chat_id}: сетевая ошибка: {e}")
        return False
    except Exception as e:
        logging.exception(f"group {chat_id}: неожиданная ошибка отправки: {e}")
        return False

# --------------------- ХЭНДЛЕРЫ -------------------
WELCOME_TEXT = (
    "Выберите способ перевозки:"
)

@dp.message(Command("start"))
async def cmd_start(m: types.Message, state: FSMContext, command: CommandObject):
    # мгновенно отвечаем
    try:
        await m.answer(WELCOME_TEXT, reply_markup=TRANSPORT_KB)
    except (TelegramForbiddenError, TelegramNotFound):
        return
    except TelegramNetworkError:
        await safe_send_user(m.chat.id, "Сеть лагает, нажмите /start ещё раз.")
        return
    except Exception as e:
        logging.exception(f"/start send error: {e}")
        return

    await state.clear()
    await state.set_state(LeadForm.transport)

@dp.callback_query(StateFilter(LeadForm.transport), F.data.in_({"transport_avia", "transport_sea"}))
async def pick_transport(cb: types.CallbackQuery, state: FSMContext):
    transport = "Авиа" if cb.data == "transport_avia" else "Море"
    await state.update_data(transport=transport)
    await cb.answer()
    await safe_send_user(
        cb.from_user.id,
        "Укажите <b>маршрут</b> в формате:\n<b>Откуда → Куда</b>\nПример: <i>Москва → Дудинка</i>",
    )
    await state.set_state(LeadForm.route)

@dp.message(StateFilter(LeadForm.route))
async def ask_route(m: types.Message, state: FSMContext):
    await state.update_data(route=(m.text or "").strip())
    await m.answer(
        "Опишите <b>характер груза</b>:\n"
        "• Что именно\n"
        "• Опасность (UN/класс) / хрупкость\n"
        "• Упаковка (коробки/паллеты/ящики)\n"
        "Пример: <i>электроника, паллеты, неопасный</i>"
    )
    await state.set_state(LeadForm.cargo)

@dp.message(StateFilter(LeadForm.cargo))
async def ask_cargo(m: types.Message, state: FSMContext):
    await state.update_data(cargo=(m.text or "").strip())
    await m.answer(
        "Укажите <b>кол-во мест/паллет</b> и <b>штабелируемость</b> (да/нет).\n"
        "Пример: <i>4 паллеты, штабелируемые</i>"
    )
    await state.set_state(LeadForm.places)

@dp.message(StateFilter(LeadForm.places))
async def ask_places(m: types.Message, state: FSMContext):
    await state.update_data(places=(m.text or "").strip())
    await m.answer(
        "Укажите <b>вес (кг)</b> и <b>габариты (Д×Ш×В см)</b>.\n"
        "Пример: <i>120 кг, 80×60×50</i>"
    )
    await state.set_state(LeadForm.weight_dims)

@dp.message(StateFilter(LeadForm.weight_dims))
async def ask_weight_dims(m: types.Message, state: FSMContext):
    await state.update_data(weight_dims=(m.text or "").strip())
    await m.answer(
        "Нужна ли услуга <b>дверь-дверь</b> (забор/доставка по адресам)?",
        reply_markup=yesno_kb("d2d")
    )
    await state.set_state(LeadForm.door2door)

@dp.callback_query(StateFilter(LeadForm.door2door), F.data.in_({"d2d_yes", "d2d_no"}))
async def pick_d2d(cb: types.CallbackQuery, state: FSMContext):
    d2d = cb.data.endswith("yes")
    await state.update_data(door2door=("Да" if d2d else "Нет"))
    if d2d:
        await cb.message.answer(
            "Если нужен забор/доставка — укажите <b>адреса</b> (погрузка/выгрузка). "
            "Если нет — напишите «нет»."
        )
        await state.set_state(LeadForm.addresses)
    else:
        await cb.message.answer("Оставьте <b>контакт</b> (телефон / @telegram / email).")
        await state.set_state(LeadForm.contact)
    await cb.answer()

@dp.message(StateFilter(LeadForm.addresses))
async def ask_addresses(m: types.Message, state: FSMContext):
    await state.update_data(addresses=(m.text or "").strip())
    await m.answer("Оставьте <b>контакт</b> (телефон / @telegram / email).")
    await state.set_state(LeadForm.contact)

@dp.message(StateFilter(LeadForm.contact))
async def finalize_and_send(m: types.Message, state: FSMContext):
    await state.update_data(contact=(m.text or "").strip())
    data = await state.get_data()

    text = (
        "📦 <b>Новая заявка</b>\n"
        f"🕒 {datetime.now().strftime('%d.%m.%Y %H:%M')}\n"
        "────────────────────\n"
        f"🚚 Способ: <b>{data.get('transport','')}</b>\n"
        f"📍 Маршрут: <b>{data.get('route','')}</b>\n"
        f"📑 Характер: {data.get('cargo','')}\n"
        f"📦 Места/паллет: {data.get('places','')}\n"
        f"⚖️ Вес/габариты: {data.get('weight_dims','')}\n"
        f"🏠 Дверь-дверь: {data.get('door2door','')}\n"
        f"📫 Адреса: {data.get('addresses','нет')}\n"
        f"👤 Клиент: @{m.from_user.username or '—'} (id {m.from_user.id})\n"
        f"☎️ Контакт: <b>{data.get('contact','')}</b>\n"
    )

    ok = await safe_send_group(GROUP_CHAT_ID, text)
    if not ok:
        await m.answer("⚠️ Не удалось отправить менеджеру. Проверьте, добавлен ли бот в чат менеджеров.")
        return

    await safe_send_user(m.from_user.id, "✅ Заявка отправлена. Менеджер свяжется с вами.")
    # предложение оформить ещё одну
    await m.answer("Хотите оформить ещё одну заявку?", reply_markup=TRANSPORT_KB)
    await state.set_state(LeadForm.transport)

# ---------------------- RUN -----------------------
async def main():
    print("Бот запущен. Жду сообщения...")
    try:
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
            polling_timeout=20,
        )
    finally:
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())

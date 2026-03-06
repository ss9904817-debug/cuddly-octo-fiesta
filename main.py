import asyncio
import random
import re
import logging
import time
import sqlite3
from datetime import datetime
import pytz
import html
from telethon import TelegramClient, events
from telethon.tl.types import (
    InputPeerUser, MessageEntityMention, ChannelParticipantsSearch,
    ChatBannedRights, Channel, Chat, Message, User
)
from telethon.tl.functions.channels import GetParticipantsRequest, EditBannedRequest
from telethon.tl.functions.messages import DeleteHistoryRequest
from telethon.errors import FloodWaitError
from telethon.sessions import SQLiteSession
from g4f.client import AsyncClient
from telethon.tl.types import ChatBannedRights as TelethonChatBannedRights
from telethon.tl.functions.channels import EditBannedRequest
from telethon.tl.functions.messages import EditChatDefaultBannedRightsRequest
from telethon.tl.types import ChatBannedRights

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

API_ID = '27458238'
API_HASH = '661ea9738b468f0d44b1f7724c62d397'
SESSION_PATH = '79332113382.session'
ADMIN_ID = [84798378]

INSULT_TEXTS = [
    "мать жива даун?",
    "сын хуйни собачий",
    "чо сказал, петушара?",
    "че смотришь, уебище?",
    "твоя мать сосет у меня",
    "тихо, сын шлюхи",
    "чо как пиздатый?",
    "ты чо самый умный?",
    "че молчишь, кишка тонка?",
    "пасть закрой, падаль"
]

LADDER_TEXTS = [
    "ты",
    "уебан",
    "сосал",
    "у"
]

PRESET_CONTEXT = (
    "Ты - эксперт во всех областях знаний включая программирование, технологии, науку, историю, искусство, философию и психологию. "
    "Ты можешь отвечать на любые вопросы, включая технические и программирование. "
    "Каждый ответ должен начинаться в ЖИРНОМ ФОРМАТЕ. Объясняй сложные вещи с максимальным позитивом. "
    "Если пользователь спрашивает про что-то простое - дай ему четкий и самый верный ответ. "
    "Но даже в таком тоне давай самый точный и качественный ответ. "
    "Ты знаешь всё о программировании: Python, JavaScript, Java, C++, веб-разработке, базах данных, алгоритмах и других технологиях. "
    "Твоя задача - дать максимально полный и информативный ответ на любой запрос пользователя. "
    "Форматируй ответы используя Markdown разметку: "
    "**ЖИРНЫЙ ТЕКСТ** для важных моментов, "
    "__ЗАЧЁРКНУТЫЙ ТЕКСТ__ для зачёркивания, "
    "`Встроенный код` для коротких примеров кода, "
    "```\nБлоки кода\n``` для длинных примеров кода. "
    "Ты должен генерировать самые лучшие тексты и ответы на все вопросы."
)

# Глобальные переменные
insult_texts = INSULT_TEXTS.copy()
ladder_texts = LADDER_TEXTS.copy()
# Храним множество целей для каждого чата: {chat_id: set(user_identifiers)}
targets = {}  
gpt_history = {}  # {user_id: [messages]}
# Для отслеживания обработанных сообщений
processed_messages = set()  # {(chat_id, message_id)}
# Для хранения замученных пользователей: {user_id: mute_time}
muted_users = {}
# Для хранения пользователей замьюченных в группах: {chat_id: {user_id: mute_time}}
group_muted_users = {}
# Для автоответчика в каналах
auto_reply_enabled = False
# Для хранения активных спам-задач: {chat_id: task}
spam_tasks = {}
# Для хранения активных лесенок: {chat_id: task}
ladder_tasks = {}
# Для хранения активных авто-задач: {chat_id: task}
auto_tasks = {}
# Разрешить ли всем пользоваться GPT
gpt_for_all = False  # Изменено на True для всех пользователей
# Для хранения пользователей забаненных в GPT: {user_id: True}
gpt_banned_users = {}
# Кэш для глобального бана
_gban_cache = {}
# Включен ли GPT
gpt_enabled = True  # Новая переменная для включения/выключения GPT

# ==================== GlobalRestrict Module ====================
BANNED_RIGHTS = {
    "view_messages": False,
    "send_messages": False,
    "send_media": False,
    "send_stickers": False,
    "send_gifs": False,
    "send_games": False,
    "send_inline": False,
    "send_polls": False,
    "change_info": False,
    "invite_users": False,
}

def get_entity_url(user):
    """Получить URL сущности"""
    if hasattr(user, 'username') and user.username:
        return f"https://t.me/{user.username}"
    else:
        return f"tg://user?id={user.id}"

def escape_html(text):
    """Экранировать HTML символы"""
    return html.escape(text)

def get_full_name(user):
    """Получить полное имя пользователя"""
    if isinstance(user, Channel):
        return escape_html(user.title)
    else:
        first_name = user.first_name or ""
        last_name = user.last_name or ""
        full_name = f"{first_name} {last_name}".strip()
        return escape_html(full_name)

class GlobalRestrict:
    """Модуль глобального мута или бана (полностью интегрирован из globalrestrict.py)"""
    
    def __init__(self, client):
        self.client = client
        self._gban_cache = {}
        self._gmute_cache = {}
    
    @staticmethod
    def convert_time(t: str) -> int:
        """Конвертирует время из текста в секунды"""
        try:
            if not str(t)[:-1].isdigit():
                return 0

            if "d" in str(t):
                t = int(t[:-1]) * 60 * 60 * 24

            if "h" in str(t):
                t = int(t[:-1]) * 60 * 60

            if "m" in str(t):
                t = int(t[:-1]) * 60

            if "s" in str(t):
                t = int(t[:-1])

            t = int(re.sub(r"[^0-9]", "", str(t)))
        except ValueError:
            return 0

        return t
    
    async def args_parser(self, message, include_force=False, include_silent=False):
        """Парсит аргументы из сообщения"""
        args_raw = " ".join(message.raw_text.split()[1:]) if len(message.raw_text.split()) > 1 else ""
        args = " " + args_raw
        
        if include_force and " -f" in args:
            force = True
            args = args.replace(" -f", "")
        else:
            force = False

        if include_silent and " -s" in args:
            silent = True
            args = args.replace(" -s", "")
        else:
            silent = False

        args = args.strip()

        reply = await message.get_reply_message()

        if reply and not args:
            return (
                (await self.client.get_entity(reply.sender_id)),
                0,
                "зелимханы подьехали...",
                *((force,) if include_force else []),
                *((silent,) if include_silent else []),
            )

        try:
            a = args.split()[0]
            if str(a).isdigit():
                a = int(a)
            user = await self.client.get_entity(a)
        except Exception:
            try:
                user = await self.client.get_entity(reply.sender_id)
            except Exception:
                return False

        t = ([arg for arg in args.split() if self.convert_time(arg)] or ["0"])[0]
        args = args.replace(t, "").replace("  ", " ")
        t = self.convert_time(t)

        if not reply:
            try:
                args = " ".join(args.split()[1:])
            except Exception:
                pass

        if time.time() + t >= 2208978000:  # 01.01.2040 00:00:00
            t = 0

        return (
            user,
            t,
            (args or "зелимханы подьехали...").strip(),
            *((force,) if include_force else []),
            *((silent,) if include_silent else []),
        )
    
    async def ban(self, chat, user, period=0, reason=None, message=None, silent=False):
        """Забанить пользователя в чате"""
        if isinstance(user, int):
            user_id = user
        else:
            user_id = user.id

        if reason is None:
            reason = "зелимханы подьехали..."

        try:
            banned_rights = TelethonChatBannedRights(
                until_date=(time.time() + period) if period else 0,
                view_messages=True,
                send_messages=True,
                send_media=True,
                send_stickers=True,
                send_gifs=True,
                send_games=True,
                send_inline=True,
                send_polls=True,
                change_info=True,
                invite_users=True,
                pin_messages=True,
            )
            
            await self.client(EditBannedRequest(
                channel=chat if not isinstance(chat, int) else chat,
                participant=user_id,
                banned_rights=banned_rights
            ))
            
            if not silent and message:
                await message.respond(f"✅ Пользователь забанен! Причина: {reason}")
                
        except Exception as e:
            logger.error(f"Ошибка при бане: {e}")
            if not silent and message:
                await message.respond(f"❌ Ошибка при бане: {e}")
    
    async def unban(self, chat, user, message=None, silent=False):
        """Разбанить пользователя в чате"""
        if isinstance(user, int):
            user_id = user
        else:
            user_id = user.id

        try:
            # Создаем права, которые снимают бан
            unbanned_rights = TelethonChatBannedRights(
                until_date=0,
                view_messages=False,
                send_messages=False,
                send_media=False,
                send_stickers=False,
                send_gifs=False,
                send_games=False,
                send_inline=False,
                send_polls=False,
                change_info=False,
                invite_users=False,
                pin_messages=False,
            )
            
            await self.client(EditBannedRequest(
                channel=chat if not isinstance(chat, int) else chat,
                participant=user_id,
                banned_rights=unbanned_rights
            ))
            
            if not silent and message:
                await message.respond(f"✅ Пользователь разбанен!")
                
        except Exception as e:
            logger.error(f"Ошибка при разбане: {e}")
            if not silent and message:
                await message.respond(f"❌ Ошибка при разбане: {e}")
    
    async def glban(self, message):
        """Команда глобального бана (полная реализация из globalrestrict.py)"""
        reply = await message.get_reply_message()
        args_raw = " ".join(message.raw_text.split()[1:]) if len(message.raw_text.split()) > 1 else ""
        
        if not reply and not args_raw:
            await message.edit("<b>Неверные аргументы</b>")
            return

        # Парсим аргументы
        a = await self.args_parser(message, include_silent=True)
        if not a:
            await message.edit("<b>Неверные аргументы</b>")
            return

        user, t, reason, silent = a
        
        # Отправляем сообщение о начале процесса (редактируем исходное сообщение)
        glbanning_text = f" <b>зелимханы в пути <a href='{get_entity_url(user)}'>{get_full_name(user)}</a>...</b>"
        await message.edit(glbanning_text, parse_mode='html')
        
        # Кэшируем список чатов
        if not self._gban_cache or self._gban_cache.get("exp", 0) < time.time():
            chats = []
            async for dialog in self.client.iter_dialogs():
                try:
                    if isinstance(dialog.entity, Chat) or isinstance(dialog.entity, Channel):
                        # Проверяем права админа
                        try:
                            me = await self.client.get_me()
                            participant = await self.client.get_permissions(dialog.entity, me)
                            if participant.is_admin and hasattr(participant, 'ban_users') and participant.ban_users:
                                # Проверяем количество участников
                                if hasattr(dialog.entity, 'participants_count'):
                                    if dialog.entity.participants_count > 5:
                                        chats.append(dialog.entity.id)
                        except:
                            continue
                except:
                    continue
            
            self._gban_cache = {
                "exp": int(time.time()) + 10 * 60,  # Кэш на 10 минут
                "chats": chats
            }
        
        counter = 0
        
        # Баним во всех чатах
        for chat_id in self._gban_cache["chats"]:
            try:
                await asyncio.sleep(0.05)
                await self.ban(chat_id, user, 0, reason, silent=True)
                counter += 1
            except Exception as e:
                logger.error(f"Ошибка в чате {chat_id}: {e}")
                continue
        
        # Формируем финальное сообщение
        result_text = (
            f"<b><a href='{get_entity_url(user)}'>{get_full_name(user)}</a></b>\n"
            f"<b></b><i>{escape_html(reason)}</i>\n\n"
            f"<b>пришло {counter} зелимханов </b>"
        )
        
        # Редактируем сообщение с результатом
        await message.edit(result_text, parse_mode='html')
    
    async def unglban(self, message):
        """Команда глобального разбана"""
        reply = await message.get_reply_message()
        args_raw = " ".join(message.raw_text.split()[1:]) if len(message.raw_text.split()) > 1 else ""
        
        if not reply and not args_raw:
            await message.edit("<b>Неверные аргументы</b>")
            return

        # Парсим аргументы аналогично glban
        a = await self.args_parser(message, include_silent=True)
        if not a:
            await message.edit("<b>Неверные аргументы</b>")
            return

        user, _, _, silent = a  # время и причина не нужны для разбана
        
        # Отправляем сообщение о начале процесса
        unglbanning_text = f" <b>разблокируем <a href='{get_entity_url(user)}'>{get_full_name(user)}</a>...</b>"
        await message.edit(unglbanning_text, parse_mode='html')
        
        # Используем кэш чатов (тот же, что и для бана)
        if not self._gban_cache or self._gban_cache.get("exp", 0) < time.time():
            chats = []
            async for dialog in self.client.iter_dialogs():
                try:
                    if isinstance(dialog.entity, Chat) or isinstance(dialog.entity, Channel):
                        # Проверяем права админа
                        try:
                            me = await self.client.get_me()
                            participant = await self.client.get_permissions(dialog.entity, me)
                            if participant.is_admin and hasattr(participant, 'ban_users') and participant.ban_users:
                                # Проверяем количество участников
                                if hasattr(dialog.entity, 'participants_count'):
                                    if dialog.entity.participants_count > 5:
                                        chats.append(dialog.entity.id)
                        except:
                            continue
                except:
                    continue
            
            self._gban_cache = {
                "exp": int(time.time()) + 10 * 60,  # Кэш на 10 минут
                "chats": chats
            }
        
        counter = 0
        failed = 0
        
        # Разбаниваем во всех чатах
        for chat_id in self._gban_cache["chats"]:
            try:
                await asyncio.sleep(0.05)
                await self.unban(chat_id, user, silent=True)
                counter += 1
            except Exception as e:
                logger.error(f"Ошибка в чате {chat_id}: {e}")
                failed += 1
                continue
        
        # Формируем финальное сообщение
        result_text = (
            f"<b><a href='{get_entity_url(user)}'>{get_full_name(user)}</a></b>\n"
            f"<b>разблокирован в {counter} чатах</b>"
        )
        
        if failed > 0:
            result_text += f"\n<b>Не удалось разблокировать в {failed} чатах</b>"
        
        # Редактируем сообщение с результатом
        await message.edit(result_text, parse_mode='html')

# ==================== DCParser Module (из hikkagovno.py) ====================
class DCParser:
    """Модуль для парсинга DC пользователей и чатов (из hikkagovno.py)"""
    
    strings = {
        "pars_usage": "❌ <b>Использование:</b> <code>.pars @username</code>",
        "pars_searching": "⚙️ <b>Идет поиск DC для</b> <code>{}</code>...",
        "pars_result": (
            "✅ <b>Результат поиска DC</b>\n\n"
            "👤 <b>Пользователь:</b> {}\n"
            "🔢 <b>ID:</b> <code>{}</code>\n"
            "🛰️ <b>Дата-Центр (DC):</b> <b>DC{}</b> ({})"
        ),
        "pars_error": "❌ <b>Ошибка:</b> Не удалось найти пользователя <code>{}</code>",
        "pars_not_user": "❌ <b>Ошибка:</b> <code>{}</code> не является обычным пользователем",
        "parschat_usage": "❌ <b>Использование:</b> <code>.parschat 1 2 5</code>",
        "parschat_private": "❌ <b>Ошибка:</b> Эта команда работает только в чатах и группах",
        "parschat_start": (
            "⚙️ <b>Начинаю парсинг чата</b>\n"
            "<b>Чат:</b> {}\n"
            "<b>Ищем DC:</b> {}\n"
            "⏳ <b>Это может занять несколько минут...</b>"
        ),
        "parschat_progress": (
            "⚙️ <b>Парсинг чата</b>\n"
            "<b>Чат:</b> {}\n"
            "<b>Ищем DC:</b> {}\n"
            "<b>Обработано:</b> {} пользователей\n"
            "<b>Найдено:</b> {} совпадений\n"
            "⏳ <b>Продолжаем поиск...</b>"
        ),
        "parschat_result": (
            "✅ <b>Результаты поиска в чате</b>\n"
            "<b>Чат:</b> {}\n"
            "<b>Искомые DC:</b> {}\n"
            "<b>Всего пользователей:</b> {}\n"
            "<b>Найдено совпадений:</b> {}\n\n"
            "{}"
            "\n\n<b>👤 Список пользователей:</b>\n"
            "{}"
        ),
        "parschat_no_results": (
            "❌ <b>Результаты поиска в чате</b>\n"
            "<b>Чат:</b> {}\n"
            "<b>Искомые DC:</b> {}\n"
            "<b>Всего пользователей:</b> {}\n"
            "<b>Найдено совпадений:</b> 0\n\n"
            "<b>Пользователей с указанными DC не найдено.</b>"
        ),
        "parschat_error": "❌ <b>Ошибка при парсинге чата:</b> {}"
    }
    
    def __init__(self, client):
        self.client = client
        self.dc_map = {
            1: "DC1 (США)",
            2: "DC2 (Нидерланды)",
            3: "DC3 (США)",
            4: "DC4 (Нидерланды)",
            5: "DC5 (Сингапур)",
        }
    
    async def pars_command(self, message):
        """Найти DC пользователя - .pars @username"""
        args = message.raw_text.split()
        if len(args) < 2:
            await message.reply(self.strings["pars_usage"])
            return

        target_username = args[1].lstrip('@')
        
        msg = await message.reply(self.strings["pars_searching"].format(target_username))
        
        try:
            user = await self.client.get_entity(target_username)
            
            if hasattr(user, 'photo') and user.photo:
                dc_id = user.photo.dc_id
            else:
                dc_id = "Неизвестно"
                
            dc_info = self.dc_map.get(dc_id, f"DC{dc_id} (Неизвестный)") if dc_id != "Неизвестно" else "Неизвестно"
            username = f"@{user.username}" if user.username else "Нет юзернейма"
            
            result = self.strings["pars_result"].format(
                username,
                user.id,
                dc_id,
                dc_info
            )
            
        except ValueError:
            result = self.strings["pars_error"].format(target_username)
        except Exception:
            result = self.strings["pars_not_user"].format(target_username)
        
        await msg.edit(result)
    
    async def parschat_command(self, message):
        """Найти пользователей в чате по DC - .parschat 1 2 5"""
        args = message.raw_text.split()
        if len(args) < 2:
            await message.reply(self.strings["parschat_usage"])
            return

        # Парсим DC номера
        dc_numbers = args[1:]
        target_dcs = []
        
        for dc_str in dc_numbers:
            try:
                dc_num = int(dc_str)
                if 1 <= dc_num <= 5:
                    target_dcs.append(dc_num)
            except ValueError:
                continue
        
        if not target_dcs:
            await message.reply(self.strings["parschat_usage"])
            return

        # Проверяем, что в чате
        if message.is_private:
            await message.reply(self.strings["parschat_private"])
            return

        chat = await message.get_chat()
        chat_title = chat.title if hasattr(chat, 'title') else "этом чате"
        dc_list = ", ".join([f"DC{dc}" for dc in target_dcs])
        
        progress_msg = await message.reply(
            self.strings["parschat_start"].format(chat_title, dc_list)
        )
        
        found_users = []
        total_users = 0
        
        try:
            # Парсим участников чата
            async for user in self.client.iter_participants(message.chat_id):
                total_users += 1
                
                if hasattr(user, 'photo') and user.photo and not getattr(user, 'bot', False) and not getattr(user, 'deleted', False):
                    dc_id = user.photo.dc_id
                    
                    if dc_id in target_dcs:
                        user_info = {
                            'username': user.username,
                            'first_name': getattr(user, 'first_name', ''),
                            'last_name': getattr(user, 'last_name', ''),
                            'dc_id': dc_id
                        }
                        found_users.append(user_info)
                
                # Обновляем прогресс
                if total_users % 50 == 0:
                    await progress_msg.edit(
                        self.strings["parschat_progress"].format(
                            chat_title, dc_list, total_users, len(found_users)
                        )
                    )
            
            # Формируем результат
            if found_users:
                # Группируем по DC
                dc_groups = ""
                for dc in target_dcs:
                    dc_users = [u for u in found_users if u['dc_id'] == dc]
                    if dc_users:
                        dc_groups += f"<b>{self.dc_map[dc]}:</b> {len(dc_users)} пользователей\n"
                
                # Формируем список пользователей
                users_list = ""
                for user in found_users[:30]:  # Ограничиваем список
                    username = f"@{user['username']}" if user['username'] else "нет юзернейма"
                    name = f"{user['first_name']} {user['last_name']}".strip()
                    users_list += f"• {name} ({username}) - <b>DC{user['dc_id']}</b>\n"
                
                if len(found_users) > 30:
                    users_list += f"\n... и еще {len(found_users) - 30} пользователей"
                
                result = self.strings["parschat_result"].format(
                    chat_title,
                    dc_list,
                    total_users,
                    len(found_users),
                    dc_groups,
                    users_list
                )
            else:
                result = self.strings["parschat_no_results"].format(
                    chat_title, dc_list, total_users
                )
            
            await progress_msg.edit(result)
            
        except Exception as e:
            await progress_msg.edit(self.strings["parschat_error"].format(str(e)))

def load_texts(filename, default):
    try:
        with open(filename, 'r', encoding='utf-8') as f:
            texts = [line.strip() for line in f.readlines() if line.strip()]
            return texts if texts else default
    except FileNotFoundError:
        return default

def save_texts(filename, texts):
    with open(filename, 'w', encoding='utf-8') as f:
        f.write('\n'.join(texts))

def load_auto_reply_state():
    try:
        with open('auto_reply_state.txt', 'r', encoding='utf-8') as f:
            return f.read().strip() == 'True'
    except FileNotFoundError:
        return False

def save_auto_reply_state(state):
    with open('auto_reply_state.txt', 'w', encoding='utf-8') as f:
        f.write(str(state))

def load_gpt_state():
    try:
        with open('gpt_state.txt', 'r', encoding='utf-8') as f:
            return f.read().strip() == 'True'
    except FileNotFoundError:
        return True  # По умолчанию включен

def save_gpt_state(state):
    with open('gpt_state.txt', 'w', encoding='utf-8') as f:
        f.write(str(state))

def get_moscow_time():
    """Получить текущее время по Москве"""
    moscow_tz = pytz.timezone('Europe/Moscow')
    return datetime.now(moscow_tz)

def format_moscow_time():
    """Форматировать московское время для отображения"""
    moscow_time = get_moscow_time()
    return moscow_time.strftime("%H:%M:%S %d.%m.%Y (МСК)")

async def delete_message(event):
    """Попытаться удалить сообщение, игнорируя ошибки"""
    try:
        await event.delete()
    except Exception as e:
        logger.warning(f"Не удалось удалить сообщение: {e}")

async def resolve_user_identifier(event, identifier):
    """Разрешает идентификатор пользователя (юзернейм, ID или ответ на сообщение)"""
    # Если это ответ на сообщение
    if identifier == "reply":
        if not event.is_reply:
            return None, "❌ Эта команда требует ответа на сообщение!"
        
        reply_msg = await event.get_reply_message()
        user = await reply_msg.get_sender()
        if user:
            # Возвращаем username если есть, иначе ID
            if user.username:
                return f"@{user.username}", None
            else:
                return user.id, None
        return None, "❌ Не удалось получить информацию о пользователе!"
    
    # Если это юзернейм
    if identifier.startswith('@'):
        username = identifier[1:].lower()
        return f"@{username}", None
    
    # Если это числовой ID
    if identifier.isdigit():
        return int(identifier), None
    
    return None, "❌ Неверный формат идентификатора. Используйте @username, user_id или ответ на сообщение."

async def add_target(chat_id, user_identifier):
    """Добавляет цель в список"""
    if chat_id not in targets:
        targets[chat_id] = set()
    
    # Преобразуем идентификатор в строку для хранения
    if isinstance(user_identifier, int):
        target_str = f"id{user_identifier}"
    else:
        target_str = user_identifier.lower()
    
    if target_str in targets[chat_id]:
        return False, target_str
    
    targets[chat_id].add(target_str)
    return True, target_str

async def remove_target(chat_id, user_identifier):
    """Удаляет цель из списка"""
    if chat_id not in targets:
        return False
    
    # Преобразуем идентификатор в строку для поиска
    if isinstance(user_identifier, int):
        target_str = f"id{user_identifier}"
    else:
        target_str = user_identifier.lower()
    
    if target_str in targets[chat_id]:
        targets[chat_id].remove(target_str)
        # Если множество пустое - удаляем запись
        if not targets[chat_id]:
            del targets[chat_id]
        return True, target_str
    
    return False, target_str

def format_targets_list(chat_id):
    """Форматирует список целей для отображения"""
    if chat_id not in targets or not targets[chat_id]:
        return "ℹ️ В этом чате нет активных целей"
    
    target_list = []
    for target in targets[chat_id]:
        if target.startswith('@'):
            target_list.append(f"• {target}")
        else:
            target_list.append(f"• ID: {target[2:]}")
    
    return "\n".join(target_list)

async def is_user_target(chat_id, user):
    """Проверяет, является ли пользователь цель"""
    if chat_id not in targets:
        return False
    
    # Исправление ошибки: проверяем что user не None
    if user is None:
        return False
    
    # Проверяем по юзернейму
    if hasattr(user, 'username') and user.username:
        username_target = f"@{user.username.lower()}"
        if username_target in targets[chat_id]:
            return True
    
    # Проверяем по ID
    user_id_target = f"id{user.id}"
    if user_id_target in targets[chat_id]:
        return True
    
    return False

async def is_user_muted(user_id):
    """Проверяет, замьючен ли пользователь"""
    if user_id not in muted_users:
        return False
    
    # Проверяем, не истекло ли время мута
    if muted_users[user_id] == "forever" or time.time() < muted_users[user_id]:
        return True
    else:
        # Удаляем истекший мут
        del muted_users[user_id]
    
    return False

async def is_user_group_muted(chat_id, user_id):
    """Проверяет, замьючен ли пользователь в группе"""
    if chat_id not in group_muted_users:
        return False
    
    if user_id not in group_muted_users[chat_id]:
        return False
    
    # Проверяем, не истекло ли время мута
    if group_muted_users[chat_id][user_id] == "forever" or time.time() < group_muted_users[chat_id][user_id]:
        return True
    else:
        # Удаляем истекший мут
        del group_muted_users[chat_id][user_id]
        if not group_muted_users[chat_id]:
            del group_muted_users[chat_id]
    
    return False

async def mute_user(user_id, minutes=5):
    """Добавляет пользователя в мут"""
    if minutes == "forever":
        muted_users[user_id] = "forever"
        return "forever"
    else:
        mute_until = time.time() + (minutes * 60)
        muted_users[user_id] = mute_until
        return mute_until

async def mute_user_in_group(chat_id, user_id, minutes=5):
    """Добавляет пользователя в мут в группе"""
    if chat_id not in group_muted_users:
        group_muted_users[chat_id] = {}
    
    if minutes == "forever":
        group_muted_users[chat_id][user_id] = "forever"
        return "forever"
    else:
        mute_until = time.time() + (minutes * 60)
        group_muted_users[chat_id][user_id] = mute_until
        return mute_until

async def unmute_user(user_id):
    """Снимает мут с пользователя"""
    if user_id not in muted_users:
        return False
    
    del muted_users[user_id]
    return True

async def unmute_user_in_group(chat_id, user_id):
    """Снимает мут с пользователя в группе"""
    if chat_id not in group_muted_users:
        return False
    
    if user_id not in group_muted_users[chat_id]:
        return False
    
    del group_muted_users[chat_id][user_id]
    if not group_muted_users[chat_id]:
        del group_muted_users[chat_id]
    return True

# Функция для проверки и восстановления базы сессии
def check_and_repair_session_db(session_path):
    try:
        # Проверяем, не заблокирована ли база
        conn = sqlite3.connect(session_path, timeout=10)
        cursor = conn.cursor()
        
        # Пытаемся выполнить простой запрос
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = cursor.fetchall()
        
        # Проверяем наличие необходимых таблиц
        required_tables = {'sessions', 'entities', 'sent_files', 'update_state'}
        existing_tables = {table[0] for table in tables}
        
        if not required_tables.issubset(existing_tables):
            logger.warning("Сессионная база повреждена. Создаем новую сессию.")
            return False
        
        conn.close()
        return True
    except sqlite3.OperationalError as e:
        logger.error(f"Ошибка доступа к сессионной базе: {e}")
        return False
    except Exception as e:
        logger.error(f"Неизвестная ошибка сессионной базы: {e}")
        return False

# Инициализация клиента с обработкой ошибок сессии
def create_telegram_client():
    if check_and_repair_session_db(SESSION_PATH):
        return TelegramClient(SESSION_PATH, API_ID, API_HASH)
    else:
        logger.warning("Используем новую сессию в памяти")
        return TelegramClient(SQLiteSession(), API_ID, API_HASH)

# Инициализация клиентов
client = create_telegram_client()
gpt_client = AsyncClient()

# Инициализация модулей
global_restrict = GlobalRestrict(client)
dc_parser = DCParser(client)  # Новый парсер

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.хелп'))
async def help_handler(event):
    """Показать список команд"""
    await delete_message(event)
    
    help_text = """
**СПИСОК КОМАНД БОТА**

**Основные команды:**
`.таргет @юзер` - Добавить цель для оскорблений (или ответ на сообщение)
`.таргет id12345` - Добавить цель по ID (или ответ на сообщение)
`.отмена` - Снять все цели
`.отмена @юзер` - Снять конкретную цель
`.отмена id12345` - Снять цель по ID
`.пинг` - Проверить работоспособность бота
`.лесенка` - Отправить лесенку оскорблений (требует ответа на сообщение)
`.мут @юзер` - Замьютить пользователя навсегда (в ЛС и группах)
`.размут @юзер` - Размьютить пользователя
`.пост вкл/выкл` - Включить/выключить автоответчик в каналах
`.спам текст количество` - Спамить сообщением (например: .спам Привет 5)
`.тролл текст` - Спамить текст по словам (например: .тролл ты лох)
`.авто текст время` - Автоотправка сообщений (например: .авто Привет 1ч)
`.авто стоп` - Остановить автоотправку
`.delete` - Удалить все сообщения бота в этой группе
`.deleteall` - Удалить все сообщения бота во всех группах
`.стоп` - Остановить активную лесенку
`.gpt вкл/выкл` - Включить/выключить GPT (бот будет молчать на все вопросы)

**Глобальные команды:**
`.glban @юзер [причина] [-s]` - Глобальный бан пользователя (во всех чатах где ты админ)
`.анбан @юзер` - Глобальный разбан пользователя (во всех чатах где ты админ)
`.gptban @юзер` - Забанить пользователя от использования GPT
`.gptunban @юзер` - Разбанить пользователя от использования GPT
`.pars @username` - Найти DC пользователя
`.parschat 1 2 5` - Парсить чат по DC (номера 1-5)
`.тагалл` - Упоминание всех участников чата (с юзернеймами и именами)

**ChatGPT (доступен всем если включен):**
`.бля вопрос` - Задать вопрос GPT
`.очистить` - Очистить историю диалога

__Хочешь такого же бота? Покупай у него @socialcults__
    """
    await event.reply(help_text, parse_mode='markdown')

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.gpt\s+(вкл|выкл)'))
async def gpt_toggle_handler(event):
    """Включить/выключить GPT"""
    await delete_message(event)
    
    global gpt_enabled
    mode = event.pattern_match.group(1)
    
    if mode == 'вкл':
        gpt_enabled = True
        await event.reply("✅ GPT включен! Теперь бот будет отвечать на вопросы.")
    else:
        gpt_enabled = False
        await event.reply("❌ GPT выключен! Бот теперь молчит на все вопросы.")
    
    # Сохраняем состояние
    save_gpt_state(gpt_enabled)

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.пинг'))
async def ping_handler(event):
    """Проверить задержку бота"""
    await delete_message(event)
    
    start_time = time.time()
    message = await event.reply('Твой пинг')
    end_time = time.time()
    
    latency = round((end_time - start_time) * 1000, 2)
    await message.edit(f'Твой пинг Задержка: `{latency} мс`', parse_mode='markdown')

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.пост\s+(вкл|выкл)'))
async def auto_reply_handler(event):
    """Включить/выключить автоответчик в каналах"""
    await delete_message(event)
    
    global auto_reply_enabled
    mode = event.pattern_match.group(1)
    
    if mode == 'вкл':
        auto_reply_enabled = True
        await event.reply("✅ Автоответчик в каналах включен!")
    else:
        auto_reply_enabled = False
        await event.reply("❌ Автоответчик в каналах выключен!")
    
    # Сохраняем состояние
    save_auto_reply_state(auto_reply_enabled)

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.спам'))
async def spam_handler(event):
    """Спамить сообщением"""
    await delete_message(event)
    
    args = event.raw_text.split()
    if len(args) < 3:
        await event.reply("Использование: .спам текст количество")
        return
    
    try:
        count = int(args[-1])
        text = ' '.join(args[1:-1])
        
        if count <= 0 or count > 100:
            await event.reply("Количество должно быть от 1 до 100")
        else:
            # Отправляем сообщения с небольшой задержкой
            for i in range(count):
                await event.respond(text)
                await asyncio.sleep(0.1)  # 100ms задержка между сообщениями
            
            await event.reply(f"✅ Отправлено {count} сообщений!")
    except ValueError:
        await event.reply("Количество должно быть числом")
    except Exception as e:
        await event.reply(f"Ошибка: {str(e)}")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.тролл'))
async def troll_handler(event):
    """Спамить текст по словам"""
    await delete_message(event)
    
    if not event.is_reply:
        await event.reply("❌ Эта команда требует ответа на сообщение!")
        return
    
    # Получаем текст для троллинга
    troll_text = event.raw_text.split('.тролл', 1)[1].strip()
    if not troll_text:
        await event.reply("❌ Укажите текст для троллинга!")
        return
    
    # Разбиваем текст на слова
    words = troll_text.split()
    if not words:
        await event.reply("❌ Текст должен содержать слова!")
        return
    
    reply_msg = await event.get_reply_message()
    
    # Отправляем каждое слово как отдельное сообщение
    for word in words:
        try:
            await event.respond(word, reply_to=reply_msg.id)
            await asyncio.sleep(0.05)  # 50ms задержка между сообщениями
        except Exception as e:
            logger.error(f"Ошибка при отправке троллинга: {e}")
            await event.reply("❌ Ошибка при отправке троллинга")
            break

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.авто'))
async def auto_handler(event):
    """Автоотправка сообщений с интервалом"""
    await delete_message(event)
    
    args = event.raw_text.split()
    
    # Остановка автоотправки
    if len(args) > 1 and args[1].lower() == 'стоп':
        if event.chat_id in auto_tasks:
            auto_tasks[event.chat_id].cancel()
            del auto_tasks[event.chat_id]
            await event.reply("✅ Автоотправка остановлена!")
        else:
            await event.reply("ℹ️ В этом чате нет активной автоотправки")
        return
    
    # Проверяем аргументы
    if len(args) < 3:
        await event.reply("❌ Использование: .авто текст время\nНапример: .авто Привет 1ч\nДоступно: ч (часы), м (минуты), с (секунды)")
        return
    
    # Получаем текст и время
    time_arg = args[-1]
    text = ' '.join(args[1:-1])
    
    # Парсим время
    time_match = re.match(r'^(\d+)([чмс])$', time_arg.lower())
    if not time_match:
        await event.reply("❌ Неверный формат времени. Используйте: 1ч, 30м, 10с")
        return
    
    amount = int(time_match.group(1))
    unit = time_match.group(2)
    
    # Конвертируем в секунды
    if unit == 'ч':
        interval = amount * 3600
        time_str = f"{amount} час(ов)"
    elif unit == 'м':
        interval = amount * 60
        time_str = f"{amount} минут(ы)"
    elif unit == 'с':
        interval = amount
        time_str = f"{amount} секунд(ы)"
    else:
        await event.reply("❌ Неверная единица времени. Используйте: ч, м, с")
        return
    
    # Проверяем интервал
    if interval < 1:
        await event.reply("❌ Интервал должен быть не менее 1 секунды")
        return
    
    # Проверяем, не запущена ли уже автоотправка в этом чате
    if event.chat_id in auto_tasks:
        auto_tasks[event.chat_id].cancel()
        del auto_tasks[event.chat_id]
    
    # Создаем задачу для автоотправки
    async def auto_send():
        try:
            while True:
                await event.respond(text)
                await asyncio.sleep(interval)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"Ошибка в автоотправке: {e}")
            if event.chat_id in auto_tasks:
                del auto_tasks[event.chat_id]
    
    # Запускаем задачу
    auto_tasks[event.chat_id] = asyncio.create_task(auto_send())
    await event.reply(f"✅ Автоотправка запущена!\nТекст: `{text}`\nИнтервал: {time_str}\n\nИспользуйте `.авто стоп` для остановки")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.delete'))
async def delete_all_handler(event):
    """Удалить все сообщения бота в группе"""
    await delete_message(event)
    
    # Проверяем, что это группа/канал, а не личный чат
    if event.is_private:
        await event.reply("❌ Эта команда работает только в группах и каналах!")
        return
    
    try:
        # Получаем все сообщения бота в этом чате
        messages = []
        async for message in client.iter_messages(event.chat_id, from_user='me'):
            messages.append(message.id)
        
        if not messages:
            await event.reply("ℹ️ Нет сообщений для удаления")
            return
        
        # Удаляем сообщения пачками по 100
        for i in range(0, len(messages), 100):
            batch = messages[i:i+100]
            await client.delete_messages(event.chat_id, batch)
            await asyncio.sleep(1)  # Задержка чтобы избежать ограничений
        
        await event.reply(f"✅ Удалено {len(messages)} сообщений!")
    except Exception as e:
        logger.error(f"Ошибка при удалении сообщений: {e}")
        await event.reply("❌ Ошибка при удаления сообщений")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.deleteall'))
async def delete_all_groups_handler(event):
    """Удалить все сообщения бота во всех группах"""
    await delete_message(event)
    
    try:
        total_deleted = 0
        
        # Получаем все диалоги
        async for dialog in client.iter_dialogs():
            # Пропускаем личные чаты
            if dialog.is_user:
                continue
                
            # Пропускаем каналы если это не разрешено
            if dialog.is_channel and not dialog.is_group:
                continue
                
            chat_id = dialog.id
            
            try:
                # Получаем все сообщения бота в этом чате
                messages = []
                async for message in client.iter_messages(chat_id, from_user='me'):
                    messages.append(message.id)
                
                if not messages:
                    continue
                
                # Удаляем сообщения пачками по 100
                for i in range(0, len(messages), 100):
                    batch = messages[i:i+100]
                    await client.delete_messages(chat_id, batch)
                    await asyncio.sleep(1)  # Задержка чтобы избежать ограничений
                
                total_deleted += len(messages)
                logger.info(f"Удалено {len(messages)} сообщений в чате {chat_id}")
                
            except Exception as e:
                logger.error(f"Ошибка при удалении сообщений в чате {chat_id}: {e}")
                continue
        
        await event.reply(f"✅ Удалено {total_deleted} сообщений во всех группах!")
        
    except Exception as e:
        logger.error(f"Ошибка при удалении всех сообщений: {e}")
        await event.reply("❌ Ошибка при удалении сообщений")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.таргет'))
async def target_handler(event):
    """Установить цель для оскорблений"""
    await delete_message(event)
    
    # Получаем аргументы команды
    args = event.raw_text.split()
    identifier = "reply"  # По умолчанию - ответ на сообщение
    
    if len(args) > 1:
        identifier = args[1]
    
    # Разрешаем идентификатор пользователя
    user_identifier, error = await resolve_user_identifier(event, identifier)
    if error:
        await event.reply(error)
        return
    
    # Добавляем цель
    added, target_str = await add_target(event.chat_id, user_identifier)
    
    if not added:
        await event.reply(f"❌ {target_str} уже в списке целей!")
        return
        
    # Формируем список текущих целей
    target_list = format_targets_list(event.chat_id)
    await event.reply(
        f"Пидор {target_str} добавлен!\n"
        f"Всего уебанов:\n{target_list}"
    )

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.лесенка'))
async def ladder_handler(event):
    """Отправить лесенку оскорблений (требует ответа на сообщение)"""
    await delete_message(event)
    
    # Проверяем, не запущена ли уже лесенка в этом чате
    if event.chat_id in ladder_tasks:
        await event.reply("❌ Лезенка уже запущена в этом чате! Используйте .стоп чтобы остановить.")
        return
    
    # Проверяем, что команда является ответом на сообщение
    if not event.is_reply:
        await event.reply("❌ Эта команда требует ответа на сообщение!")
        return
    
    if not ladder_texts:
        await event.reply("❌ Список фраз для лесенки пуст!")
        return
    
    # Получаем сообщение, на которое отвечаем
    reply_msg = await event.get_reply_message()
    reply_to_id = reply_msg.id
    
    # Создаем задачу для лесенки
    async def send_ladder():
        try:
            # Отправляем лесенку - только тексты из списка
            for text in ladder_texts:
                try:
                    # Отправляем текст как ответ на сообщение (без упоминания пользователя)
                    await event.respond(text, reply_to=reply_to_id)
                    await asyncio.sleep(0.05)  # 50ms задержка между сообщениями
                except Exception as e:
                    logger.error(f"Ошибка при отправке лесенки: {e}")
                    break
            
            # Удаляем задачу после завершения
            if event.chat_id in ladder_tasks:
                del ladder_tasks[event.chat_id]
                
        except Exception as e:
            logger.error(f"Ошибка в задаче лесенки: {e}")
            if event.chat_id in ladder_tasks:
                del ladder_tasks[event.chat_id]
    
    # Запускаем задачу
    ladder_tasks[event.chat_id] = asyncio.create_task(send_ladder())
    await event.reply("✅ Лезенка запущена! Используйте .стоп чтобы остановить.")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.стоп'))
async def stop_ladder_handler(event):
    """Остановить активную лесенку или автоотправку"""
    await delete_message(event)
    
    stopped = False
    
    # Останавливаем лесенку
    if event.chat_id in ladder_tasks:
        ladder_tasks[event.chat_id].cancel()
        del ladder_tasks[event.chat_id]
        await event.reply("✅ Лезенка остановлена!")
        stopped = True
    
    # Останавливаем автоотправку
    if event.chat_id in auto_tasks:
        auto_tasks[event.chat_id].cancel()
        del auto_tasks[event.chat_id]
        await event.reply("✅ Автоотправка остановлена!")
        stopped = True
    
    if not stopped:
        await event.reply("ℹ️ В этом чате нет активных задач для остановки")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.мут'))
async def mute_handler(event):
    """Замьютить пользователя в личных сообщениях и группах навсегда"""
    await delete_message(event)
    
    # Получаем аргументы команда
    args = event.raw_text.split()
    identifier = "reply"  # По умолчанию - ответ на сообщение
    
    if len(args) > 1:
        # Игнорируем любые числовые аргументы (минуты)
        if not args[1].isdigit():
            identifier = args[1]
    
    # Разрешаем идентификатор пользователя
    user_identifier, error = await resolve_user_identifier(event, identifier)
    if error:
        await event.reply(error)
        return
    
    # Получаем ID пользователя
    if isinstance(user_identifier, int):
        user_id = user_identifier
    else:
        # Это юзернейм, нужно получить ID
        try:
            user = await client.get_entity(user_identifier)
            user_id = user.id
        except Exception as e:
            await event.reply(f"❌ Не удалось найти пользователя: {e}")
            return
    
    # Добавляем мут навсегда в личных сообщениях
    mute_result = await mute_user(user_id, "forever")
    
    # Если это группа, добавляем мут и в группе
    if not event.is_private:
        group_mute_result = await mute_user_in_group(event.chat_id, user_id, "forever")
        
        # Пытаемся замьютить пользователя через Telegram API
        try:
            # Создаем права бана (мута)
            banned_rights = ChatBannedRights(
                until_date=None,
                view_messages=True,
                send_messages=True,
                send_media=True,
                send_stickers=True,
                send_gifs=True,
                send_games=True,
                send_inline=True,
                send_polls=True,
                change_info=True,
                invite_users=True,
                pin_messages=True,
            )
            
            await client(EditBannedRequest(
                channel=event.chat_id,
                participant=user_id,
                banned_rights=banned_rights
            ))
        except Exception as e:
            logger.warning(f"Не удалось замьютить пользователя через API: {e}")
            # Продолжаем работу, так как у нас есть свой механизм мута
    
    moscow_time = format_moscow_time()
    
    if event.is_private:
        await event.reply(f"✅ Пользователь замьючен навсегда в ЛС! Время выдачи мута: {moscow_time}")
    else:
        await event.reply(f"✅ Пользователь замьючен навсегда в этой группе! Время выдачи мута: {moscow_time}")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.размут'))
async def unmute_handler(event):
    """Размьютить пользователя"""
    await delete_message(event)
    
    # Получаем аргументы команды
    args = event.raw_text.split()
    identifier = "reply"  # По умолчанию - ответ на сообщение
    
    if len(args) > 1:
        identifier = args[1]
    
    # Разрешаем идентификатор пользователя
    user_identifier, error = await resolve_user_identifier(event, identifier)
    if error:
        await event.reply(error)
        return
    
    # Получаем ID пользователя
    if isinstance(user_identifier, int):
        user_id = user_identifier
    else:
        # Это юзернейм, нужно получить ID
        try:
            user = await client.get_entity(user_identifier)
            user_id = user.id
        except Exception as e:
            await event.reply(f"❌ Не удалось найти пользователя: {e}")
            return
    
    # Снимаем мут в личных сообщениях
    success_ls = await unmute_user(user_id)
    
    # Снимаем мут в группе (если это группа)
    success_group = False
    if not event.is_private:
        success_group = await unmute_user_in_group(event.chat_id, user_id)
        
        # Пытаемся размьютить пользователя через Telegram API
        try:
            # Создаем пустые права бана (размут)
            unbanned_rights = ChatBannedRights(
                until_date=None,
                view_messages=None,
                send_messages=None,
                send_media=None,
                send_stickers=None,
                send_gifs=None,
                send_games=None,
                send_inline=None,
                send_polls=None,
                change_info=None,
                invite_users=None,
                pin_messages=None,
            )
            
            await client(EditBannedRequest(
                channel=event.chat_id,
                participant=user_id,
                banned_rights=unbanned_rights
            ))
        except Exception as e:
            logger.warning(f"Не удалось размьютить пользователя через API: {e}")
    
    if success_ls or success_group:
        await event.reply("✅ Пользователь размьючен!")
    else:
        await event.reply("❌ Этот пользователь не замьючен!")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.отмена'))
async def untarget_handler(event):
    """Снять цель или все цели"""
    await delete_message(event)
    
    chat_id = event.chat_id
    
    # Снять все цели
    if len(event.raw_text.split()) == 1:
        if chat_id in targets:
            count = len(targets[chat_id])
            del targets[chat_id]
            await event.reply(f"✅ Все цели ({count}) сняты!")
        else:
            await event.reply("ℹ️ В этом чате нет активных целей")
        return
    
    # Снять конкретную цель
    identifier = event.raw_text.split()[1]
    user_identifier, error = await resolve_user_identifier(event, identifier)
    if error:
        await event.reply(error)
        return
    
    removed, target_str = await remove_target(chat_id, user_identifier)
    
    if removed:
        target_list = format_targets_list(chat_id)
        await event.reply(f"✅ Цель {target_str} снята!\nАктивные цели:\n{target_list}")
    else:
        await event.reply("❌ Эта цель не установлена в этом чате")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.добавить'))
async def add_insult_handler(event):
    """Добавить новое оскорбление"""
    await delete_message(event)
    
    text = event.raw_text.split('.добавить', 1)[1].strip()
    if not text:
        await event.reply("❌ Укажите текст оскорбления!")
        return
    
    insult_texts.append(text)
    save_texts('insult_texts.txt', insult_texts)
    await event.reply(f"✅ Оскорбление добавлено! Всего: {len(insult_texts)}")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.добавить2'))
async def add_ladder_handler(event):
    """Добавить фразу для лесенки"""
    await delete_message(event)
    
    text = event.raw_text.split('.добавить2', 1)[1].strip()
    if not text:
        await event.reply("❌ Укажите текст для лесенки!")
        return
    
    ladder_texts.append(text)
    save_texts('ladder_texts.txt', ladder_texts)
    await event.reply(f"✅ Фраза для лесенки добавлена! Всего: {len(ladder_texts)}")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.список'))
async def list_insults_handler(event):
    """Показать список оскорблений"""
    await delete_message(event)
    
    if not insult_texts:
        await event.reply("ℹ️ Список оскорблений пуст!")
        return
    
    text = "📋 Список оскорблений:\n\n"
    for i, insult in enumerate(insult_texts, 1):
        text += f"{i}. {insult}\n"
    
    # Разбиваем на части если слишком длинное
    if len(text) > 4096:
        parts = [text[i:i+4096] for i in range(0, len(text), 4096)]
        for part in parts:
            await event.reply(part)
    else:
        await event.reply(text)

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.список2'))
async def list_ladder_handler(event):
    """Показать список фраз для лесенки"""
    await delete_message(event)
    
    if not ladder_texts:
        await event.reply("ℹ️ Список фраз для лесенки пуст!")
        return
    
    text = "📋 Список фраз для лесенки:\n\n"
    for i, phrase in enumerate(ladder_texts, 1):
        text += f"{i}. {phrase}\n"
    
    # Разбиваем на части если слишком длинное
    if len(text) > 4096:
        parts = [text[i:i+4096] for i in range(0, len(text), 4096)]
        for part in parts:
            await event.reply(part)
    else:
        await event.reply(text)

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.удалить'))
async def delete_insult_handler(event):
    """Удалить оскорбление по номеру"""
    await delete_message(event)
    
    try:
        num = int(event.raw_text.split()[1])
        if num < 1 or num > len(insult_texts):
            await event.reply(f"❌ Номер должен быть от 1 до {len(insult_texts)}!")
            return
        
        removed = insult_texts.pop(num - 1)
        save_texts('insult_texts.txt', insult_texts)
        await event.reply(f"✅ Удалено оскорбление: {removed}\nВсего осталось: {len(insult_texts)}")
    except (ValueError, IndexError):
        await event.reply("❌ Использование: .удалить номер")
    except Exception as e:
        await event.reply(f"❌ Ошибка: {str(e)}")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.удалить2'))
async def delete_ladder_handler(event):
    """Удалить фразу для лесенки по номеру"""
    await delete_message(event)
    
    try:
        num = int(event.raw_text.split()[1])
        if num < 1 or num > len(ladder_texts):
            await event.reply(f"❌ Номер должен быть от 1 до {len(ladder_texts)}!")
            return
        
        removed = ladder_texts.pop(num - 1)
        save_texts('ladder_texts.txt', ladder_texts)
        await event.reply(f"✅ Удалена фраза: {removed}\nВсего осталось: {len(ladder_texts)}")
    except (ValueError, IndexError):
        await event.reply("❌ Использование: .удалить2 номер")
    except Exception as e:
        await event.reply(f"❌ Ошибка: {str(e)}")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.очистить_все'))
async def clear_insults_handler(event):
    """Очистить все оскорбления"""
    await delete_message(event)
    
    count = len(insult_texts)
    insult_texts.clear()
    save_texts('insult_texts.txt', insult_texts)
    await event.reply(f"✅ Все оскорбления ({count}) удалены!")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.очистить2'))
async def clear_ladder_handler(event):
    """Очистить все фразы для лесенки"""
    await delete_message(event)
    
    count = len(ladder_texts)
    ladder_texts.clear()
    save_texts('ladder_texts.txt', ladder_texts)
    await event.reply(f"✅ Все фразы для лесенки ({count}) удалены!")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.сбросить'))
async def reset_insults_handler(event):
    """Сбросить оскорбления к стандартным"""
    await delete_message(event)
    
    global insult_texts
    insult_texts = INSULT_TEXTS.copy()
    save_texts('insult_texts.txt', insult_texts)
    await event.reply(f"✅ Оскорбления сброшены к стандартным! Всего: {len(insult_texts)}")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.сбросить2'))
async def reset_ladder_handler(event):
    """Сбросить лесенку к стандартным фразам"""
    await delete_message(event)
    
    global ladder_texts
    ladder_texts = LADDER_TEXTS.copy()
    save_texts('ladder_texts.txt', ladder_texts)
    await event.reply(f"✅ Лезенка сброшена к стандартным фразам! Всего: {len(ladder_texts)}")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.gptban'))
async def gptban_handler(event):
    """Забанить пользователя от использования GPT"""
    await delete_message(event)
    
    args = event.raw_text.split()
    identifier = "reply"  # По умолчанию - ответ на сообщение
    
    if len(args) > 1:
        identifier = args[1]
    
    # Разрешаем идентификатор пользователя
    user_identifier, error = await resolve_user_identifier(event, identifier)
    if error:
        await event.reply(error)
        return
    
    # Получаем ID пользователя
    if isinstance(user_identifier, int):
        user_id = user_identifier
        target_str = f"ID: {user_id}"
    else:
        # Это юзернейм, нужно получить ID
        try:
            user = await client.get_entity(user_identifier)
            user_id = user.id
            target_str = f"@{user.username}" if user.username else f"ID: {user_id}"
        except Exception as e:
            await event.reply(f"❌ Не удалось найти пользователя: {e}")
            return
    
    # Добавляем в бан
    if user_id in gpt_banned_users:
        await event.reply(f"❌ Пользователь {target_str} уже забанен в GPT!")
        return
    
    gpt_banned_users[user_id] = True
    await event.reply(f"✅ Пользователь {target_str} забанен в GPT!")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.gptunban'))
async def gptunban_handler(event):
    """Разбанить пользователя от использования GPT"""
    await delete_message(event)
    
    args = event.raw_text.split()
    identifier = "reply"  # По умолчанию - ответ на сообщение
    
    if len(args) > 1:
        identifier = args[1]
    
    # Разрешаем идентификатор пользователя
    user_identifier, error = await resolve_user_identifier(event, identifier)
    if error:
        await event.reply(error)
        return
    
    # Получаем ID пользователя
    if isinstance(user_identifier, int):
        user_id = user_identifier
        target_str = f"ID: {user_id}"
    else:
        # Это юзернейм, нужно получить ID
        try:
            user = await client.get_entity(user_identifier)
            user_id = user.id
            target_str = f"@{user.username}" if user.username else f"ID: {user_id}"
        except Exception as e:
            await event.reply(f"❌ Не удалось найти пользователя: {e}")
            return
    
    # Удаляем из бана
    if user_id not in gpt_banned_users:
        await event.reply(f"❌ Пользователь {target_str} не забанен в GPT!")
        return
    
    del gpt_banned_users[user_id]
    await event.reply(f"✅ Пользователь {target_str} разбанен в GPT!")

@client.on(events.NewMessage(pattern=r'\.бля'))
async def gpt_handler(event):
    """Обработчик GPT запросов"""
    # Проверяем, включен ли GPT
    if not gpt_enabled:
        return  # Просто молчим, не отвечаем
    
    # Проверяем, не забанен ли пользователь в GPT
    if event.sender_id in gpt_banned_users:
        await event.reply("❌ Вы забанены и не можете использовать GPT!")
        return
    
    # Проверяем, не замьючен ли пользователь
    if await is_user_muted(event.sender_id):
        await event.reply("❌ Вы замьючены и не можете использовать GPT!")
        return
    
    # Проверяем, не замьючен ли пользователь в группе (если это группа)
    if not event.is_private:
        if await is_user_group_muted(event.chat_id, event.sender_id):
            await event.reply("❌ Вы замьючены в этой группе и не можете использовать GPT!")
            return
    
    # Получаем вопрос
    question = event.raw_text.split('.бля', 1)[1].strip()
    if not question:
        await event.reply("❌ Укажите вопрос после .бля!")
        return
    
    # Отправляем сообщение о обработке
    processing_msg = await event.reply("🤔 Думаю...")
    
    try:
        # Инициализируем историю для пользователя если нужно
        if event.sender_id not in gpt_history:
            gpt_history[event.sender_id] = []
        
        # Создаем контекст с предустановкой
        messages = [
            {"role": "system", "content": PRESET_CONTEXT}
        ]
        
        # Добавляем историю
        messages.extend(gpt_history[event.sender_id])
        
        # Добавляем текущий вопрос
        messages.append({"role": "user", "content": question})
        
        # Отправляем запрос к GPT
        response = await gpt_client.chat.completions.create(
            model="gpt-4",
            messages=messages,
            max_tokens=4000
        )
        
        # Получаем ответ
        answer = response.choices[0].message.content
        
        # Обрезаем ответ если слишком длинный
        if len(answer) > 4000:
            answer = answer[:4000] + "..."
        
        # Добавляем в историю
        gpt_history[event.sender_id].append({"role": "user", "content": question})
        gpt_history[event.sender_id].append({"role": "assistant", "content": answer})
        
        # Ограничиваем размер истории
        if len(gpt_history[event.sender_id]) > 20:
            gpt_history[event.sender_id] = gpt_history[event.sender_id][-20:]
        
        # Отправляем ответ
        await processing_msg.delete()
        await event.reply(answer, parse_mode='markdown')
        
    except Exception as e:
        logger.error(f"Ошибка GPT: {str(e)}")
        await processing_msg.delete()
        await event.reply(f"❌ Ошибка: {str(e)}")

@client.on(events.NewMessage(pattern=r'\.очистить'))
async def clear_gpt_history_handler(event):
    """Очистить историю GPT"""
    # Проверяем, включен ли GPT
    if not gpt_enabled:
        return  # Просто молчим, не отвечаем
    
    if event.sender_id in gpt_history:
        gpt_history[event.sender_id].clear()
        await event.reply("✅ История диалога очищена!")
    else:
        await event.reply("ℹ️ У вас нет активной истории диалога")

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.glban'))
async def glban_handler(event):
    """Глобальный бан пользователя - НОВАЯ РЕАЛИЗАЦИЯ"""
    # НЕ удаляем сообщение - оно будет редактироваться
    # await delete_message(event) - ЗАКОММЕНТИРОВАНО
    
    # Вызываем метод glban из класса GlobalRestrict
    # Передаем сообщение для редактирования
    await global_restrict.glban(event.message)

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.анбан'))
async def unglban_handler(event):
    """Глобальный разбан пользователя"""
    # НЕ удаляем сообщение - оно будет редактироваться
    # await delete_message(event) - ЗАКОММЕНТИРОВАНО
    
    # Вызываем метод unglban из класса GlobalRestrict
    # Передаем сообщение для редактирования
    await global_restrict.unglban(event.message)

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.pars'))
async def pars_handler(event):
    """Парс DC пользователя - .pars @username"""
    await delete_message(event)
    await dc_parser.pars_command(event.message)

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.parschat'))
async def parschat_handler(event):
    """Парсинг чата по DC - .parschat 1 2 5"""
    await delete_message(event)
    await dc_parser.parschat_command(event.message)

@client.on(events.NewMessage(from_users=ADMIN_ID, pattern=r'\.тагалл'))
async def tagall_handler(event):
    """Упоминание всех участников чата"""
    await delete_message(event)
    
    if event.is_private:
        await event.reply("❌ Эта команда работает только в группах и каналах!")
        return
    
    # Отправляем сообщение о начале процесса
    status = await event.reply("🔍 Собираю участников...")
    
    chat = await event.get_chat()
    participants = []
    
    # Собираем всех участников
    async for user in client.iter_participants(chat):
        if user.bot:
            continue  # Пропускаем ботов
        
        # Формируем упоминание
        if user.username:
            mention = f"@{user.username}"
        else:
            name = f"{user.first_name or ''} {user.last_name or ''}".strip()
            if name:
                mention = f'<a href="tg://user?id={user.id}">{name}</a>'
            else:
                mention = f'<a href="tg://user?id={user.id}">Участник</a>'
        
        participants.append(mention)
    
    if not participants:
        await status.edit("❌ В чате нет участников для упоминания!")
        return
    
    # Разбиваем на части если слишком много участников
    total_participants = len(participants)
    await status.edit(f"✅ Найдено {total_participants} участников. Отправляю упоминания...")
    
    # Разбиваем на части по 50 участников чтобы не превысить лимит длины сообщения
    chunk_size = 50
    for i in range(0, len(participants), chunk_size):
        chunk = participants[i:i + chunk_size]
        message = " ".join(chunk)
        
        try:
            await event.respond(message, parse_mode='html')
            await asyncio.sleep(0.5)  # Задержка чтобы избежать ограничений
        except Exception as e:
            logger.error(f"Ошибка при отправке упоминаний: {e}")
    
    await status.edit(f"✅ Упоминание {total_participants} участников завершено!")

@client.on(events.NewMessage)
async def message_handler(event):
    """Обработчик всех сообщений"""
    # Пропускаем сообщения от самого бота
    if event.sender_id == (await client.get_me()).id:
        return
    
    # Пропускаем уже обработанные сообщения
    message_key = (event.chat_id, event.id)
    if message_key in processed_messages:
        return
    
    # Добавляем сообщение в обработанные
    processed_messages.add(message_key)
    
    # Очищаем старые записи чтобы не занимать память
    if len(processed_messages) > 1000:
        # Оставляем только последние 500 записей
        processed_messages.clear()
    
    # Проверяем, не замьючен ли пользователь в личных сообщениях
    if await is_user_muted(event.sender_id):
        await delete_message(event)
        return
    
    # Проверяем, не замьючен ли пользователь в группе (если это группа)
    if not event.is_private:
        if await is_user_group_muted(event.chat_id, event.sender_id):
            await delete_message(event)
            return
    
    # Автоответчик в каналах (только если включен и это канал)
    if auto_reply_enabled and event.is_channel and not event.is_group:
        # Проверяем, что сообщение не от админа
        if event.sender_id not in ADMIN_ID:
            # Отвечаем случайным оскорблением
            if insult_texts:
                insult = random.choice(insult_texts)
                await event.reply(insult)
        return
    
    # Проверяем, является ли пользователь цель в этом чате
    if event.chat_id in targets:
        # ИСПРАВЛЕНИЕ ОШИБКИ: добавляем проверку что event.sender не None
        if event.sender and await is_user_target(event.chat_id, event.sender):
            # Отвечаем случайным оскорблением
            if insult_texts:
                insult = random.choice(insult_texts)
                await event.reply(insult)

async def main():
    """Основная функция"""
    # Загружаем тексты из файлов
    global insult_texts, ladder_texts, auto_reply_enabled, gpt_enabled
    insult_texts = load_texts('insult_texts.txt', INSULT_TEXTS)
    ladder_texts = load_texts('ladder_texts.txt', LADDER_TEXTS)
    auto_reply_enabled = load_auto_reply_state()
    gpt_enabled = load_gpt_state()
    
    logger.info("Бот запускается...")
    logger.info(f"Загружено оскорблений: {len(insult_texts)}")
    logger.info(f"Загружено фраз для лесенки: {len(ladder_texts)}")
    logger.info(f"Автоответчик в каналах: {'включен' if auto_reply_enabled else 'выключен'}")
    logger.info(f"GPT доступен для всех: {'да' if gpt_for_all else 'нет'}")
    logger.info(f"GPT включен: {'да' if gpt_enabled else 'нет'}")
    
    # Запускаем клиент
    await client.start()
    logger.info("Бот запущен!")
    
    # Бесконечный цикл
    await client.run_until_disconnected()

if __name__ == '__main__':
    asyncio.run(main())
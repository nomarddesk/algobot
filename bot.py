import asyncio
import logging
import os
import sqlite3
import time
from pathlib import Path
from urllib.parse import quote
from contextlib import suppress
from weakref import WeakValueDictionary

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env')
TOKEN = os.getenv('BOT_TOKEN', '').strip()
SUPPORT = os.getenv('SUPPORT_USERNAME', 'forexalgosupport').strip().lstrip('@')
SUPPORT_MESSAGE = "hello, im interested in the trading bot, how can i get access to it?"
DB_PATH = Path(os.getenv('DB_PATH', str(ROOT / 'data' / 'bot.sqlite3')))
INTRO_SECONDS = max(3, int(os.getenv('INTRO_SECONDS', '8')))
STORY_SECONDS = max(5, int(os.getenv('STORY_SECONDS', '20')))
REMINDER_SECONDS = 4 * 60 * 60
MAX_REMINDERS = max(1, int(os.getenv('MAX_REMINDERS', '3')))
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('algolabs')
dp = Dispatcher()
locks = WeakValueDictionary()

WELCOME = (
    "<b>You're one click away from exploring automated trading with AlgoLabs.</b>\n\n"
    "Would you like to start with a free trial or a paid package?\n\n"
    "Trading involves risk, including loss of capital. Earnings are not guaranteed."
)
INTRO = (
    '<b>Welcome to AlgoLabs!</b>\n\n'
    'AlgoLabs is automated trading software designed to help users automate their trading strategies.\n\n'
    'Here are three client updates supplied by AlgoLabs.'
)
STORIES = [
    (
        'client_1.png',
        '<b>CLIENT RESULT:</b>\n\n'
        '🔥 <b>15 Days of Trading Progress!</b>\n\n'
        'Another client update! Our client shares a 15-day trading snapshot showing <b>$1,132.00 in reported profit</b> (before the displayed swap and commission).\n\n'
        'Consistent monitoring and reviewing account activity are important parts of the trading journey. 📊\n\n'
        'Every update brings another opportunity to learn and track progress!'
    ),
    (
        'client_2.png',
        '<b>CLIENT UPDATE:</b>\n\n'
        'Staying connected to your trading activity, even away from your desk! 📲\n\n'
        'One of our clients has enabled MT5 mobile notifications and received 7 alerts while away.\n\n'
        "Today's shared result:\n💰 <b>$156.70 reported profit</b> (before the displayed swap and commission).\n\n"
        'Convenience meets real-time account updates. Another client milestone worth sharing! 📈'
    ),
    (
        'client_3.png',
        '<b>CLIENT UPDATE:</b>\n\n'
        'Three accounts. Three different balances. One focused trading journey! 📊\n\n'
        'Our client is keeping a close eye on individual account performance, exposure and drawdown instead of simply combining the numbers.\n\n'
        'Latest account: <b>$661 reported balance</b> 🔥\n\n'
        'A smarter approach to tracking every detail of the trading journey!'
    ),
]
DISCLOSURE = '\n\n<i>Client-supplied example; not independently verified or necessarily typical. Past performance does not guarantee future results. Trading may result in losses.</i>'
QUESTION = (
    '<b>Would you like to explore AlgoLabs for your own trading strategy?</b>\n\n'
    'Results vary and similar profits are not guaranteed.'
)

class Store:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute('PRAGMA journal_mode=WAL')
        self.conn.execute('''CREATE TABLE IF NOT EXISTS users (
            chat_id INTEGER PRIMARY KEY, stage TEXT NOT NULL DEFAULT 'welcome',
            package TEXT NOT NULL DEFAULT '', last_message INTEGER,
            next_due REAL, reminder_due REAL, reminder_count INTEGER NOT NULL DEFAULT 0,
            reminders INTEGER NOT NULL DEFAULT 0, decision TEXT NOT NULL DEFAULT ''
        )''')
        self.conn.commit()

    def get(self, chat_id):
        self.conn.execute('INSERT OR IGNORE INTO users(chat_id) VALUES (?)', (chat_id,))
        self.conn.commit()
        return self.conn.execute('SELECT * FROM users WHERE chat_id=?', (chat_id,)).fetchone()

    def set(self, chat_id, **values):
        self.get(chat_id)
        if values:
            self.conn.execute('UPDATE users SET ' + ', '.join(f'{k}=?' for k in values) + ' WHERE chat_id=?', (*values.values(), chat_id))
            self.conn.commit()

    def due(self):
        now = time.time()
        return self.conn.execute('''SELECT chat_id FROM users WHERE
            (next_due IS NOT NULL AND next_due<=?) OR
            (reminders=1 AND reminder_due IS NOT NULL AND reminder_due<=?)
            ORDER BY COALESCE(next_due, reminder_due) LIMIT 50''', (now, now)).fetchall()

store = None

def lock_for(chat_id):
    lock = locks.get(chat_id)
    if lock is None:
        lock = asyncio.Lock()
        locks[chat_id] = lock
    return lock

def cb(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)

def kb(*buttons):
    return InlineKeyboardMarkup(inline_keyboard=[[button] for button in buttons])

def contact_button(package):
    text = 'Message support — paid package' if package == 'paid' else 'Message support — free 60-day trial'
    return InlineKeyboardButton(text=text, url=f'https://t.me/{SUPPORT}?text={quote(SUPPORT_MESSAGE, safe="")}')

def contact_keyboard(row):
    toggle = cb('Stop reminders', 'reminders_off') if row['reminders'] else cb('Remind me every 4 hours', 'reminders_on')
    return kb(contact_button(row['package']), toggle, cb('I have contacted support', 'contacted'), cb('Start again', 'restart'))

async def remove_old(bot, chat_id, message_id):
    if not message_id:
        return
    try:
        await bot.delete_message(chat_id, message_id)
    except TelegramBadRequest as exc:
        log.info('Could not delete old message in %s: %s', chat_id, exc)
        # Expired messages cannot be deleted. Remove obsolete keyboard if possible.
        with suppress(TelegramBadRequest, TelegramForbiddenError):
            await bot.edit_message_reply_markup(chat_id=chat_id, message_id=message_id, reply_markup=None)
    except TelegramForbiddenError:
        pass

async def replace(bot, chat_id, stage, text, markup=None, photo=None, delay=None):
    old = store.get(chat_id)['last_message']
    if photo:
        sent = await bot.send_photo(chat_id, FSInputFile(ROOT / 'images' / photo), caption=text, reply_markup=markup)
    else:
        sent = await bot.send_message(chat_id, text, reply_markup=markup)
    store.set(chat_id, stage=stage, last_message=sent.message_id,
              next_due=(time.time() + delay) if delay else None)
    if old != sent.message_id:
        try:
            await remove_old(bot, chat_id, old)
        except Exception:
            log.exception('Old message cleanup failed')

async def welcome(bot, chat_id):
    store.set(chat_id, package='', decision='', next_due=None, reminders=0,
              reminder_due=None, reminder_count=0)
    await replace(bot, chat_id, 'welcome', WELCOME,
        kb(cb('Yes, free trial', 'free'), cb('No, paid package', 'paid')))

async def intro(bot, chat_id):
    await replace(bot, chat_id, 'intro', INTRO, kb(cb('View client updates', 'next')), delay=INTRO_SECONDS)

async def story(bot, chat_id, number):
    photo, caption = STORIES[number-1]
    await replace(bot, chat_id, f'story{number}', caption + DISCLOSURE,
                  kb(cb('Next' if number < 3 else 'Continue', 'next')), photo=photo, delay=STORY_SECONDS)

async def question(bot, chat_id):
    await replace(bot, chat_id, 'question', QUESTION,
                  kb(cb('Yes, sign me up', 'yes'), cb('No, I will think about it', 'think')))

async def advance(bot, chat_id):
    stage = store.get(chat_id)['stage']
    if stage == 'intro':
        await story(bot, chat_id, 1)
    elif stage == 'story1':
        await story(bot, chat_id, 2)
    elif stage == 'story2':
        await story(bot, chat_id, 3)
    elif stage == 'story3':
        await question(bot, chat_id)

async def contact(bot, chat_id, reminder=False):
    row = store.get(chat_id)
    if row['package'] == 'paid':
        call = f'Message @{SUPPORT} for paid package information.'
    else:
        call = f'Message @{SUPPORT} for a <b>FREE 60 DAY TRIAL!</b>'
    headline = '<b>AlgoLabs reminder</b>' if reminder else ('<b>Ready to get started?</b>' if row['decision'] == 'yes' else '<b>Take your time.</b>')
    if row['reminders']:
        note = f'Four-hour reminders enabled. {max(0, MAX_REMINDERS - row["reminder_count"])} remaining. You can stop them anytime.'
    elif reminder and row['reminder_count'] >= MAX_REMINDERS:
        note = 'This is your final scheduled reminder. You can enable a new reminder cycle if you wish.'
    else:
        note = f'Optional: enable a reminder every four hours (up to {MAX_REMINDERS}).'
    text = f'{headline}\n\n{call}\n\n{note}\n\n<i>Trading involves risk. Earnings are not guaranteed.</i>'
    await replace(bot, chat_id, 'contact', text, contact_keyboard(row))

@dp.message(CommandStart(), F.chat.type == ChatType.PRIVATE)
async def start(message: Message, bot: Bot):
    async with lock_for(message.chat.id):
        await welcome(bot, message.chat.id)
        with suppress(TelegramBadRequest, TelegramForbiddenError):
            await bot.delete_message(message.chat.id, message.message_id)

@dp.message(Command('stop'), F.chat.type == ChatType.PRIVATE)
async def stop(message: Message, bot: Bot):
    chat_id = message.chat.id
    async with lock_for(chat_id):
        store.set(chat_id, reminders=0, reminder_due=None, next_due=None)
        await replace(bot, chat_id, 'stopped', 'Reminders stopped. Use /start if you want to return.', kb(cb('Start again', 'restart')))
        with suppress(TelegramBadRequest, TelegramForbiddenError):
            await bot.delete_message(chat_id, message.message_id)

@dp.callback_query(F.message.chat.type == ChatType.PRIVATE)
async def button(query: CallbackQuery, bot: Bot):
    await query.answer()
    chat_id = query.message.chat.id
    async with lock_for(chat_id):
        row = store.get(chat_id)
        if query.message.message_id != row['last_message']:
            return
        action, stage = query.data, row['stage']
        if action == 'restart':
            await welcome(bot, chat_id)
        elif stage == 'welcome' and action in ('free', 'paid'):
            store.set(chat_id, package=action)
            await intro(bot, chat_id)
        elif action == 'next' and stage in ('intro', 'story1', 'story2', 'story3'):
            await advance(bot, chat_id)
        elif stage == 'question' and action in ('yes', 'think'):
            store.set(chat_id, decision=action)
            await contact(bot, chat_id)
        elif stage == 'contact' and action == 'reminders_on':
            store.set(chat_id, reminders=1, reminder_count=0, reminder_due=time.time()+REMINDER_SECONDS)
            await contact(bot, chat_id)
        elif stage == 'contact' and action in ('reminders_off', 'contacted'):
            store.set(chat_id, reminders=0, reminder_due=None)
            if action == 'contacted':
                await replace(bot, chat_id, 'stopped', f'Thank you! Continue your conversation with @{SUPPORT}. Reminders are stopped.', kb(contact_button(row['package']), cb('Start again', 'restart')))
            else:
                await contact(bot, chat_id)

async def process_due(bot, chat_id):
    async with lock_for(chat_id):
        row = store.get(chat_id)
        now = time.time()
        try:
            if row['next_due'] is not None and row['next_due'] <= now:
                await advance(bot, chat_id)
            elif row['reminders'] and row['reminder_due'] is not None and row['reminder_due'] <= now:
                if row['stage'] != 'contact':
                    store.set(chat_id, reminders=0, reminder_due=None)
                    return
                count = row['reminder_count'] + 1
                active = count < MAX_REMINDERS
                # Persist schedule after successful send; display remaining using updated state.
                store.set(chat_id, reminder_count=count, reminders=int(active), reminder_due=now+REMINDER_SECONDS if active else None)
                try:
                    await contact(bot, chat_id, reminder=True)
                except Exception:
                    store.set(chat_id, reminder_count=row['reminder_count'], reminders=1, reminder_due=now+60)
                    raise
        except TelegramForbiddenError:
            store.set(chat_id, reminders=0, reminder_due=None, next_due=None)
        except TelegramRetryAfter as exc:
            retry = time.time()+exc.retry_after+1
            if row['next_due'] is not None:
                store.set(chat_id, next_due=retry)
            elif row['reminders']:
                store.set(chat_id, reminder_due=retry)
        except Exception:
            log.exception('Scheduled delivery failed for chat %s', chat_id)
            if row['next_due'] is not None:
                store.set(chat_id, next_due=time.time()+60)
            elif row['reminders']:
                store.set(chat_id, reminder_due=time.time()+60)

async def scheduler(bot):
    while True:
        due = []
        try:
            due = store.due()
            # One task per distinct chat, with bounded batch size.
            if due:
                await asyncio.gather(*(process_due(bot, r['chat_id']) for r in due))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception('Scheduler error')
        await asyncio.sleep(1 if due else 3)

async def main():
    global store
    if not TOKEN:
        raise SystemExit('Set BOT_TOKEN in your environment or .env file first.')
    if not SUPPORT.isascii() or not SUPPORT.replace('_', '').isalnum():
        raise SystemExit('Invalid SUPPORT_USERNAME.')
    for file, _ in STORIES:
        if not (ROOT/'images'/file).is_file():
            raise SystemExit(f'Missing image: {file}')
    store = Store(DB_PATH)
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    task = None
    try:
        await bot.delete_webhook(drop_pending_updates=False)
        task = asyncio.create_task(scheduler(bot))
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types(), close_bot_session=False)
    finally:
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await bot.session.close()
        store.conn.close()

if __name__ == '__main__':
    asyncio.run(main())

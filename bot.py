import asyncio
import logging
import json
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
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message, BusinessConnection
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env')
TOKEN = os.getenv('BOT_TOKEN', '').strip()
SUPPORT = os.getenv('SUPPORT_USERNAME', 'forexalgosupport').strip().lstrip('@')
SUPPORT_ACCOUNT_ID = int(os.getenv('SUPPORT_ACCOUNT_ID', '0') or '0')
SUPPORT_MESSAGE = "hello, im interested in the trading bot, how can i get access to it?"
DB_PATH = Path(os.getenv('DB_PATH', str(ROOT / 'data' / 'bot.sqlite3')))
INTRO_SECONDS = max(3, int(os.getenv('INTRO_SECONDS', '8')))
REMINDER_SECONDS = 4 * 60 * 60
REMINDER_STEP_SECONDS = 3
REMINDER_MESSAGES = (
    "Hey,",
    "hello, you’re online?",
    "you forget something again",
    "message admin now and get access to the trading bot now.",
)
MAX_REMINDERS = max(0, int(os.getenv('MAX_REMINDERS', '3')))
# 0 means unlimited rounds; positive values retain the configured cap.
SCHEDULER_POLL_SECONDS = 0.25
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('algolabs')
dp = Dispatcher()
locks = WeakValueDictionary()

WELCOME = (
    "<b>You're one click away from exploring automated trading with AlgoLabs.</b>\n\n"
    "Would you like to start with a free trial or a paid package?"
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
QUESTION = (
    '<b>Would you like to try AlgoLabs with your own trading strategy?</b>'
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
        if 'proof_ids' not in {r[1] for r in self.conn.execute('PRAGMA table_info(users)')}:
            self.conn.execute("ALTER TABLE users ADD COLUMN proof_ids TEXT NOT NULL DEFAULT '[]'")
        if 'reminder_step' not in {r[1] for r in self.conn.execute('PRAGMA table_info(users)')}:
            self.conn.execute("ALTER TABLE users ADD COLUMN reminder_step INTEGER NOT NULL DEFAULT 0")
        self.conn.execute("""CREATE TABLE IF NOT EXISTS analytics (
            chat_id INTEGER PRIMARY KEY, started_at REAL, free_at REAL, paid_at REAL,
            yes_at REAL, contact_at REAL, confirmed_at REAL, confirmation_source TEXT
        )""")
        self.conn.execute("""CREATE TABLE IF NOT EXISTS support_connections (
            connection_id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL, enabled INTEGER NOT NULL
        )""")
        # Backfill only states actually present in V5; unknown historical timestamps remain 0.
        self.conn.execute("""INSERT OR IGNORE INTO analytics(chat_id, started_at, free_at, paid_at, yes_at, contact_at)
            SELECT chat_id, 0, CASE WHEN package='free' THEN 0 END,
            CASE WHEN package='paid' THEN 0 END, CASE WHEN decision='yes' THEN 0 END,
            CASE WHEN stage='contact' OR decision IN ('yes','think') OR reminder_count>0 THEN 0 END FROM users""")
        # Repair active legacy records without a due timestamp; never revive opt-outs.
        self.conn.execute("""UPDATE users SET reminder_due=?
            WHERE reminders=1 AND reminder_due IS NULL AND stage!='stopped'""", (time.time()+REMINDER_SECONDS,))
        self.conn.commit()

    def reminder_stats(self):
        return self.conn.execute("""SELECT
            COALESCE(SUM(reminders=1 AND reminder_due IS NOT NULL),0) AS active,
            COALESCE(SUM(reminders=1 AND reminder_due<=?),0) AS due,
            COALESCE(SUM(reminders=1 AND reminder_step>0),0) AS in_progress,
            COALESCE(SUM(reminder_count),0) AS rounds
            FROM users""", (time.time(),)).fetchone()

    def event(self, chat_id, field):
        if field not in ('started_at','free_at','paid_at','yes_at','contact_at'):
            raise ValueError('Invalid event')
        self.conn.execute('INSERT OR IGNORE INTO analytics(chat_id) VALUES (?)', (chat_id,))
        self.conn.execute(f'UPDATE analytics SET {field}=COALESCE({field},?) WHERE chat_id=?', (time.time(), chat_id))
        self.conn.commit()

    def confirm(self, chat_id, source):
        result = self.conn.execute("""UPDATE analytics SET confirmed_at=?, confirmation_source=?
            WHERE chat_id=? AND started_at IS NOT NULL AND confirmed_at IS NULL""", (time.time(), source, chat_id))
        self.conn.commit()
        return bool(result.rowcount)

    def eligible(self, chat_id, exact_draft=False):
        r = self.conn.execute('SELECT started_at,contact_at FROM analytics WHERE chat_id=?',(chat_id,)).fetchone()
        return bool(r and r['started_at'] is not None and (r['contact_at'] is not None or exact_draft))

    def connection(self, connection):
        self.conn.execute('INSERT OR REPLACE INTO support_connections VALUES (?,?,?)',
                          (connection.id, connection.user.id, int(connection.is_enabled)))
        self.conn.commit()

    def stats(self):
        excluded = {r[0] for r in self.conn.execute("SELECT owner_id FROM support_connections")}
        if SUPPORT_ACCOUNT_ID:
            excluded.add(SUPPORT_ACCOUNT_ID)
        clause = ' WHERE started_at IS NOT NULL'
        if excluded:
            clause += ' AND chat_id NOT IN (' + ','.join('?' for _ in excluded) + ')'
        return self.conn.execute("""SELECT COUNT(*) AS total, COUNT(free_at) AS free,
            COUNT(paid_at) AS paid, COUNT(yes_at) AS yes, COUNT(contact_at) AS contact,
            COUNT(confirmed_at) AS confirmed,
            COALESCE(SUM(CASE WHEN confirmation_source='business' THEN 1 ELSE 0 END),0) AS automatic,
            COALESCE(SUM(CASE WHEN confirmation_source='manual' THEN 1 ELSE 0 END),0) AS manual,
            COALESCE(SUM(CASE WHEN confirmed_at>=? THEN 1 ELSE 0 END),0) AS last24
            FROM analytics""" + clause, (time.time()-86400,*sorted(excluded))).fetchone()

    def get(self, chat_id):
        self.conn.execute('INSERT OR IGNORE INTO users(chat_id) VALUES (?)', (chat_id,))
        self.conn.commit()
        return self.conn.execute('SELECT * FROM users WHERE chat_id=?', (chat_id,)).fetchone()

    def set(self, chat_id, **values):
        self.get(chat_id)
        if values:
            self.conn.execute('UPDATE users SET ' + ', '.join(f'{k}=?' for k in values) + ' WHERE chat_id=?', (*values.values(), chat_id))
            self.conn.commit()

    def due(self, in_flight=()):
        now = time.time()
        excluded = ''
        if in_flight:
            excluded = ' AND chat_id NOT IN (' + ','.join('?' for _ in in_flight) + ')'
        return self.conn.execute('''SELECT chat_id FROM users WHERE
            ((next_due IS NOT NULL AND next_due<=?) OR
            (reminders=1 AND reminder_due IS NOT NULL AND reminder_due<=?))'''
            + excluded + ' ORDER BY MIN(COALESCE(next_due, 1e20), COALESCE(reminder_due, 1e20)) LIMIT 50',
            (now, now, *in_flight)).fetchall()

store = None

def lock_for(chat_id):
    lock = locks.get(chat_id)
    if lock is None:
        lock = asyncio.Lock()
        locks[chat_id] = lock
    return lock

def cb(text, data):
    return InlineKeyboardButton(text=text, callback_data=data, style='success' if data in ('free', 'yes') else None)

def kb(*buttons):
    return InlineKeyboardMarkup(inline_keyboard=[[button] for button in buttons])

def contact_button(package):
    return InlineKeyboardButton(text='Proceed', style='success', url=f'https://t.me/{SUPPORT}?text={quote(SUPPORT_MESSAGE, safe="")}')

def contact_keyboard(row, reminder=False):
    buttons = [contact_button(row['package'])]
    return kb(*buttons)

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

async def clean_messages(bot, chat_id, ids):
    for message_id in dict.fromkeys(ids):
        if message_id:
            try:
                await asyncio.wait_for(remove_old(bot, chat_id, message_id), timeout=5)
            except Exception:
                log.exception('Old message cleanup failed')

async def replace(bot, chat_id, stage, text, markup=None, delay=None):
    row = store.get(chat_id)
    old = [row['last_message'], *json.loads(row['proof_ids'])]
    sent = await bot.send_message(chat_id, text, reply_markup=markup)
    store.set(chat_id, stage=stage, last_message=sent.message_id, proof_ids='[]',
              next_due=(time.time() + delay) if delay else None)
    await clean_messages(bot, chat_id, [i for i in old if i != sent.message_id])

async def welcome(bot, chat_id):
    store.event(chat_id, 'started_at')
    confirmed = store.conn.execute('SELECT confirmed_at FROM analytics WHERE chat_id=?', (chat_id,)).fetchone()
    active = not (confirmed and confirmed['confirmed_at'] is not None)
    store.set(chat_id, package='', decision='', next_due=None, reminders=int(active),
              reminder_due=time.time()+REMINDER_SECONDS if active else None,
              reminder_count=0, reminder_step=0)
    await replace(bot, chat_id, 'welcome', WELCOME,
        kb(cb('Yes, free trial', 'free'), cb('No, paid package', 'paid')))

async def intro(bot, chat_id):
    await replace(bot, chat_id, 'intro', INTRO, delay=INTRO_SECONDS)

async def send_proofs(bot, chat_id):
    # Separate photos in one automatic batch, so each has its own visible caption.
    # Keep all three visible beside the signup question until the user advances.
    row = store.get(chat_id)
    proof_ids = json.loads(row['proof_ids'])
    for photo, caption in STORIES[len(proof_ids):]:
        sent = await bot.send_photo(chat_id, FSInputFile(ROOT / 'images' / photo),
                                    caption=caption)
        proof_ids.append(sent.message_id)
        store.set(chat_id, proof_ids=json.dumps(proof_ids))
    sent = await bot.send_message(chat_id, QUESTION,
                                  reply_markup=kb(cb('Yes, sign me up', 'yes'), cb('No, I will think about it', 'think')))
    store.set(chat_id, stage='question', last_message=sent.message_id, next_due=None)
    await clean_messages(bot, chat_id, [row['last_message']])

async def advance(bot, chat_id):
    stage = store.get(chat_id)['stage']
    if stage in ('intro', 'story1', 'story2', 'story3'):
        await send_proofs(bot, chat_id)
    else:
        store.set(chat_id, next_due=None)

async def contact(bot, chat_id, reminder=False):
    row = store.get(chat_id)
    text = '<b>Ready to get started?</b>\n\nMessage Our admin for a <b>FREE 60 DAY TRIAL!</b>'
    await replace(bot, chat_id, 'contact', text, contact_keyboard(row, reminder=reminder))
    store.event(chat_id, 'contact_at')

def support_owner(connection):
    if SUPPORT_ACCOUNT_ID:
        return connection.user.id == SUPPORT_ACCOUNT_ID
    return (connection.user.username or "").casefold() == SUPPORT.casefold()


def report_keyboard():
    return kb(InlineKeyboardButton(text='Refresh Report', callback_data='admin_report', style='success'))


def report_text():
    r = store.stats()
    rs = store.reminder_stats()
    rate = 100*r['confirmed']/r['total'] if r['total'] else 0
    connected = bool(store.conn.execute(
        'SELECT 1 FROM support_connections WHERE enabled=1 AND (?=0 OR owner_id=?) LIMIT 1',
        (SUPPORT_ACCOUNT_ID, SUPPORT_ACCOUNT_ID)).fetchone())
    status = 'Connected (selected chats only)' if connected else 'Not connected / automatic tracking not verified'
    return (f'<b>AlgoLabs — Conversion Report</b>\n\n'
            f"Total bot users: <b>{r['total']:,}</b>\n"
            f"Free trial selected: <b>{r['free']:,}</b>\n"
            f"Paid package selected: <b>{r['paid']:,}</b>\n"
            f"Yes, sign me up: <b>{r['yes']:,}</b>\n"
            f"Reached support screen: <b>{r['contact']:,}</b>\n\n"
            f"Actually messaged support (confirmed): <b>{r['confirmed']:,}</b>\n"
            f"Automatically confirmed: {r['automatic']:,}\n"
            f"Manually confirmed: {r['manual']:,}\n"
            f"New confirmations, last 24h: {r['last24']:,}\n"
            f'Support conversion rate: <b>{rate:.2f}%</b>\n\n'
            f"Active reminders: {rs['active']:,}\n"
            f"Reminder users currently due: {rs['due']:,}\n"
            f"Reminder sequences in progress: {rs['in_progress']:,}\n"
            f"Completed reminder rounds: {rs['rounds']:,}\n\n"
            f'Business tracking: {status}\n'
            'Unique users, all-time; package selections can overlap. '
            'Unobserved support messages and URL clicks are not counted.')


@dp.message(Command('WHATSTHEREPORTS', ignore_case=True), F.chat.type == ChatType.PRIVATE)
async def report_command(message: Message):
    # Deliberately public aggregate statistics, no user-level information.
    await message.answer(report_text(), reply_markup=report_keyboard())


@dp.callback_query(F.data == 'admin_report', F.message.chat.type == ChatType.PRIVATE)
async def report_callback(query: CallbackQuery):
    await query.answer()
    try:
        await query.message.edit_text(report_text(), reply_markup=report_keyboard())
    except TelegramBadRequest as exc:
        if 'message is not modified' not in str(exc).lower():
            raise


@dp.business_connection()
async def business_connection(connection: BusinessConnection):
    if support_owner(connection):
        store.connection(connection)


@dp.business_message()
async def support_incoming(message: Message, bot: Bot):
    # Never store message content; only count unique inbound contacts from funnel users.
    sender = message.from_user
    if not message.business_connection_id or not sender:
        return
    if message.chat.type != ChatType.PRIVATE or sender.is_bot or sender.id != message.chat.id:
        return
    if sender.id == SUPPORT_ACCOUNT_ID:
        return
    exact = (message.text or '').strip().casefold() == SUPPORT_MESSAGE.casefold()
    if not store.eligible(sender.id, exact_draft=exact):
        return
    # Validate the connection against Telegram, including after a reconnect or restart.
    connection = await bot.get_business_connection(message.business_connection_id)
    if not support_owner(connection) or sender.id == connection.user.id:
        return
    store.connection(connection)
    if connection.is_enabled:
        store.confirm(sender.id, 'business')
        # Stop follow-ups once actual support contact is observed.
        async with lock_for(sender.id):
            store.set(sender.id, reminders=0, reminder_due=None, reminder_step=0)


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
        store.set(chat_id, reminders=0, reminder_due=None, next_due=None, reminder_step=0)
        await replace(bot, chat_id, 'stopped', 'Reminders stopped.')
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
            store.event(chat_id, action + '_at')
            await intro(bot, chat_id)
        elif stage == 'question' and action in ('yes', 'think'):
            store.set(chat_id, decision=action)
            if action == 'yes':
                store.event(chat_id, 'yes_at')
            await contact(bot, chat_id)
        elif stage == 'contact' and action in ('reminders_off', 'contacted'):
            store.set(chat_id, reminders=0, reminder_due=None, reminder_step=0)
            await replace(bot, chat_id, 'stopped', 'Reminders stopped.')

@dp.message(Command('testreminder', ignore_case=True), F.chat.type == ChatType.PRIVATE)
async def test_reminder(message: Message, bot: Bot):
    """An explicit, self-only test. No effect on other users."""
    chat_id = message.chat.id
    async with lock_for(chat_id):
        row = store.get(chat_id)
        # Prevent a reporter who never used the funnel being silently enrolled.
        if not store.conn.execute(
            'SELECT 1 FROM analytics WHERE chat_id=? AND started_at IS NOT NULL', (chat_id,)
        ).fetchone():
            await message.answer('Send /start first, then /testreminder.')
            return
        # Explicit test restarts the reminder cycle in this chat only.
        store.set(chat_id, reminders=1, reminder_count=0, reminder_step=0,
                  reminder_due=time.time(), next_due=None)
        log.info('Self-test requested for chat %s', chat_id)
        with suppress(TelegramBadRequest, TelegramForbiddenError):
            await bot.delete_message(chat_id, message.message_id)


async def deliver_reminder_step(bot, chat_id, row):
    step = min(max(row['reminder_step'], 0), len(REMINDER_MESSAGES)-1)
    last = step == len(REMINDER_MESSAGES)-1
    markup = kb(contact_button(row['package'])) if last else None
    old = [row['last_message'], *json.loads(row['proof_ids'])]
    sent = await bot.send_message(chat_id, REMINDER_MESSAGES[step], reply_markup=markup)
    delivered_at = time.time()
    # Save the next step and the new message ID together, before cleanup.
    # This avoids repeating an already-delivered step after slow deletion/restarts.
    fields = dict(stage='contact' if last else 'reminder',
                  last_message=sent.message_id, proof_ids='[]', next_due=None)
    if last:
        count = row['reminder_count'] + 1
        active = MAX_REMINDERS == 0 or count < MAX_REMINDERS
        fields.update(reminder_step=0, reminder_count=count, reminders=int(active),
                      reminder_due=delivered_at+REMINDER_SECONDS if active else None)
    else:
        fields.update(reminder_step=step+1, reminder_due=delivered_at+REMINDER_STEP_SECONDS)
    store.set(chat_id, **fields)
    if last:
        store.event(chat_id, 'contact_at')
    log.info('Reminder sent chat=%s step=%d/%d round=%d next_due=%s',
             chat_id, step+1, len(REMINDER_MESSAGES), row['reminder_count']+1,
             fields['reminder_due'])
    await clean_messages(bot, chat_id, [i for i in old if i != sent.message_id])


async def process_due(bot, chat_id):
    async with lock_for(chat_id):
        row = store.get(chat_id)
        now = time.time()
        field = None
        try:
            if row['next_due'] is not None and row['next_due'] <= now:
                field = 'next_due'
                await advance(bot, chat_id)
            elif row['reminders'] and row['reminder_due'] is not None and row['reminder_due'] <= now:
                field = 'reminder_due'
                await deliver_reminder_step(bot, chat_id, row)
        except TelegramForbiddenError:
            log.info('Delivery forbidden chat=%s; stopping reminders', chat_id)
            store.set(chat_id, reminders=0, reminder_due=None, next_due=None, reminder_step=0)
        except TelegramRetryAfter as exc:
            if field:
                store.set(chat_id, **{field: time.time()+exc.retry_after+1})
            log.warning('Telegram rate limit chat=%s; retry in %ss', chat_id, exc.retry_after)
        except Exception:
            log.exception('Scheduled delivery failed for chat %s', chat_id)
            if field:
                store.set(chat_id, **{field: time.time()+30})


async def scheduler(bot):
    # Independent tasks: a slow or rate-limited chat cannot delay every user's timer.
    in_flight = {}
    log.info('Reminder scheduler started interval=%ss step=%ss max_rounds=%s active=%s',
             REMINDER_SECONDS, REMINDER_STEP_SECONDS, MAX_REMINDERS, store.reminder_stats()['active'])
    try:
        while True:
            try:
                for chat_id, task in list(in_flight.items()):
                    if task.done():
                        in_flight.pop(chat_id)
                        try:
                            task.result()
                        except Exception:
                            log.exception('Reminder task failed chat=%s', chat_id)
                capacity = max(0, 50-len(in_flight))
                if capacity:
                    for row in store.due(tuple(in_flight))[:capacity]:
                        chat_id = row['chat_id']
                        in_flight[chat_id] = asyncio.create_task(process_due(bot, chat_id))
            except Exception:
                log.exception('Scheduler error')
            await asyncio.sleep(SCHEDULER_POLL_SECONDS)
    finally:
        for task in in_flight.values():
            task.cancel()
        await asyncio.gather(*in_flight.values(), return_exceptions=True)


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

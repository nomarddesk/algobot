"""Offline regression test: production scheduler with a simulated Telegram bot."""
import ast
import asyncio
import json
import logging
import sqlite3
import tempfile
import time
import unittest
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote
from weakref import WeakValueDictionary

# Load only the production definitions exercised here, without an API token
# or an installed Telegram SDK.
class TelegramBadRequest(Exception): pass
class TelegramForbiddenError(Exception): pass
class TelegramRetryAfter(Exception):
    retry_after = 2
class InlineKeyboardButton:
    def __init__(self, **kwargs): self.__dict__.update(kwargs)
class InlineKeyboardMarkup(InlineKeyboardButton): pass

namespace = dict(globals())
namespace.update(SUPPORT_ACCOUNT_ID=0, SUPPORT='forexalgosupport',
                 SUPPORT_MESSAGE='hello', MAX_REMINDERS=3,
                 REMINDER_SECONDS=14400, REMINDER_STEP_SECONDS=3,
                 SCHEDULER_POLL_SECONDS=.01, log=logging.getLogger('test'),
                 locks=WeakValueDictionary())
names = {'Store','lock_for','kb','cb','contact_button','remove_old','clean_messages',
         'deliver_reminder_step','process_due','scheduler','report_text'}
tree = ast.parse(Path(__file__).with_name('bot.py').read_text())
nodes = [n for n in tree.body if
         (isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and n.name in names)
         or (isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='REMINDER_MESSAGES' for t in n.targets))]
exec(compile(ast.Module(body=nodes,type_ignores=[]),'bot.py','exec'),namespace)

class FakeBot:
    def __init__(self): self.sent=[]; self.deleted=[]; self.fail_chat=None; self.slow_chat=None
    async def send_message(self,chat_id,text,reply_markup=None):
        if chat_id == self.fail_chat:
            self.fail_chat=None
            raise TelegramRetryAfter()
        if chat_id == self.slow_chat:
            await asyncio.sleep(.5)
        self.sent.append((chat_id,text,reply_markup,time.monotonic()))
        return SimpleNamespace(message_id=100+len(self.sent))
    async def delete_message(self,chat_id,message_id):
        self.deleted.append((chat_id,message_id))

class ReminderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/'test.db'
        self.store=namespace['store']=namespace['Store'](self.path)
        namespace['REMINDER_STEP_SECONDS']=3
        namespace['MAX_REMINDERS']=3
        self.bot=FakeBot()
    async def asyncTearDown(self):
        self.store.conn.close(); self.temp.cleanup()
    def enroll(self,chat=1,**kw):
        self.store.event(chat,'started_at')
        fields=dict(last_message=10,reminders=1,reminder_due=time.time()-1)
        fields.update(kw)
        self.store.set(chat,**fields)
    async def test_sequence_and_restart(self):
        self.enroll()
        for i in range(4):
            self.store.set(1,reminder_due=time.time()-1)
            await namespace['process_due'](self.bot,1)
            row=self.store.get(1)
            self.assertEqual(row['reminder_step'],(i+1)%4)
            self.assertAlmostEqual(row['reminder_due']-time.time(),3 if i<3 else 14400,delta=.5)
            if i==1:
                self.store.conn.close()
                self.store=namespace['store']=namespace['Store'](self.path)
        self.assertEqual([s[1] for s in self.bot.sent],list(namespace['REMINDER_MESSAGES']))
        self.assertEqual(self.bot.deleted,[(1,10),(1,101),(1,102),(1,103)])
        self.assertEqual(self.bot.sent[-1][2].inline_keyboard[0][0].style,'success')
        self.assertEqual(self.store.get(1)['reminder_count'],1)
    async def test_scheduler_and_independent_chats(self):
        namespace['REMINDER_STEP_SECONDS']=.05
        self.enroll(1); self.enroll(2); self.bot.slow_chat=1
        task=asyncio.create_task(namespace['scheduler'](self.bot))
        try:
            deadline=time.monotonic()+1
            while len([s for s in self.bot.sent if s[0]==2])<4 and time.monotonic()<deadline:
                await asyncio.sleep(.01)
            self.assertEqual([s[1] for s in self.bot.sent if s[0]==2],list(namespace['REMINDER_MESSAGES']))
            self.assertGreater(self.store.get(2)['reminder_due']-time.time(),14398)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task
    async def test_retry_keeps_correct_step(self):
        self.enroll(1,next_due=time.time()+100)
        self.bot.fail_chat=1
        await namespace['process_due'](self.bot,1)
        self.assertAlmostEqual(self.store.get(1)['reminder_due']-time.time(),3,delta=.5)
        self.assertGreater(self.store.get(1)['next_due']-time.time(),99)
        self.assertEqual(self.store.get(1)['reminder_step'],0)
    async def test_cap_and_optout(self):
        self.enroll(1,reminder_count=2,reminder_step=3)
        await namespace['process_due'](self.bot,1)
        self.assertEqual(self.store.get(1)['reminders'],0)
        self.assertIsNone(self.store.get(1)['reminder_due'])
        self.enroll(2,reminders=0,stage='stopped')
        await namespace['process_due'](self.bot,2)
        self.assertEqual(len(self.bot.sent),1)
    async def test_repair_active_schedule_only(self):
        self.enroll(1,reminder_due=None)
        self.enroll(2,reminders=0,reminder_due=None,stage='stopped')
        self.store.conn.close()
        self.store=namespace['store']=namespace['Store'](self.path)
        self.assertAlmostEqual(self.store.get(1)['reminder_due']-time.time(),14400,delta=.5)
        self.assertIsNone(self.store.get(2)['reminder_due'])

if __name__=='__main__': unittest.main(verbosity=2)

# AlgoLabs Telegram bot

Python 3.12 / aiogram / SQLite. Long polling: run a single worker, not a web server.

## Local setup
1. Create a bot using @BotFather and copy the token privately.
2. Install Python 3.12, open this directory in a terminal, and run `python -m venv .venv`.
3. Activate with `source .venv/bin/activate` (macOS/Linux) or `.venv\Scripts\activate` (Windows).
4. Run `pip install -r requirements.txt`.
5. Copy `.env.example` to `.env`, then replace the BOT_TOKEN value with your actual token. Never commit or share that token.
6. Run `python bot.py`. Open the bot in Telegram and send /start.

## Railway deployment
1. Extract the ZIP and push the contents of this directory to a private GitHub repository, with Dockerfile and bot.py at the repository root. Do not upload a real .env file.
2. Create a Railway project from that GitHub repo. The Dockerfile builds the worker.
3. Set service variables: BOT_TOKEN (actual token), SUPPORT_USERNAME=forexalgosupport, DB_PATH=/app/data/bot.sqlite3.
4. Attach a persistent volume at `/app/data` so reminders and user progress survive redeploys. Keep one replica. No public domain or HTTP health check is required for polling.
5. Deploy, check logs for polling, and send /start. Do not run a local copy with the same token concurrently.

## Flow
/start -> free/paid -> intro (8 seconds) -> all three photo updates automatically, with individual captions -> signup question -> support link. No Next buttons and no delay between the three photos. All three photos and the question stay visible together until the next step, when they are deleted. Other steps replace the previous bot message after the new message sends successfully. Telegram generally limits message deletion to 48 hours; old keyboards are removed if possible. Positive buttons (Yes and Proceed) use Telegram’s native `success` (green) style to match the supplied example; negative buttons use the default client theme. Exact pink and fixed white require a separate Mini App; update Telegram if native colored styles do not render.

Both choices lead to the same free 60-day trial contact screen, using the prefilled draft: “hello, im interested in the trading bot, how can i get access to it?” The user must press Send in the support chat. No standalone boilerplate risk disclaimer is displayed. Client captions retain factual context: reported figures and gross profit before displayed costs. The signup question invites users to try the software without promising similar returns.

Reminders start automatically on /start without an announcement. After four hours the bot sends four messages separately: “Hey,”, “hello, you’re online?”, “you forget something again”, and “message admin now and get access to the trading bot now.” The last message includes the green Proceed link. The bot replaces its previous message after each successful delivery, scheduling each next step for three seconds later. After the last message, the next round is scheduled four hours later. Up to three complete rounds by default (MAX_REMINDERS). The database persists the current reminder step and due time. Scheduler polling and Telegram rate limits can introduce small delays. Users can still opt out with /stop, and confirmed support contacts stop receiving follow-ups. Restarting with /start resets the flow. Existing users retain their schedule and progress. Old messages beyond Telegram's deletion limit may remain.

## Content
Edit WELCOME, INTRO, STORIES, QUESTION and contact() in bot.py. Images are in images/. The supplied results are labeled as reported, unverified examples; gross profit and balance are not interchangeable. Confirm the testimonials, permissions, amounts, currency and 60-day offer before publishing. No monthly earnings promise is made. This bot is an onboarding and contact funnel, not trading execution or automatic trial activation.

## Configuration
- INTRO_SECONDS: default 8
- MAX_REMINDERS: default 3
- SUPPORT_USERNAME: default forexalgosupport (without @)
- DB_PATH: persistent SQLite location

## V8 reminder fix and immediate test
Replace the repository files with this ZIP and redeploy the **single** long-running Railway worker. Keep the volume mounted at /app/data and DB_PATH=/app/data/bot.sqlite3.
- Send /start, then /testreminder from your own Telegram chat. The four messages should appear approximately 3 seconds apart, with previous bot messages removed. The last has the existing green Proceed link. No other user is affected.
- The test starts a new reminder cycle in your own chat only. The next round is due four hours after the last message.
- Send /WHATSTHEREPORTS to see active reminders, due users, sequences in progress and completed rounds.
- Railway logs should show "Reminder scheduler started" at launch and "Reminder sent ... step=1/4" through "step=4/4".
- V7 stopped automatically after the configured MAX_REMINDERS (3 by default). V8 preserves previous schedules and does not silently restart exhausted, blocked, confirmed or opted-out users; /start begins a fresh cycle for unconfirmed users. Active legacy records with missing due timestamps are repaired. MAX_REMINDERS=0 allows ongoing rounds for active users, while /stop and confirmed support contact still stop them. Do not run more than one worker.
- If you see no "Reminder scheduler started" log, or see polling conflicts, restart the service and check that there is only one active deployment with this token.

## Checks
Run `python -m py_compile bot.py` for syntax. Live test with your own token: verify both branches, all three images automatically, cleanup, contact link, automatic reminders and opt-out, restart and /stop. Run python test_reminders.py for offline scheduler regression tests. Use /testreminder for immediate live verification without changing the four-hour interval.

## V7 public aggregate reporting

Send `/WHATSTHEREPORTS` in a private chat with the bot. Anyone can view the aggregate report and refresh it; no ADMIN_IDS variable or admin panel is required. No individual user IDs, usernames, or support chat content are shown. The old manual confirmation command is no longer exposed; historical confirmed contacts remain in the database.

For actual support-message counting, enable Business Mode in @BotFather and connect this bot from @forexalgosupport under Telegram Settings > Telegram Business > Chatbots (or connected bots). Grant access to relevant private chats. By default the bot verifies the Business connection owner's username against SUPPORT_USERNAME; optionally retain SUPPORT_ACCOUNT_ID as a stronger numeric identity check. No numeric ID is required for the report itself. The bot only counts a unique incoming contact from a funnel user who reached the support screen or sent the exact prefilled draft. It never stores the support message content. Confirmed contacts stop receiving reminders. Historical or inaccessible conversations cannot be recovered, and ordinary URL button clicks cannot be measured as actual messages. A disconnected report may undercount. Package selections can overlap. Keep the existing SQLite volume when upgrading.

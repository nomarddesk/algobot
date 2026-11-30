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

Reminders start automatically on /start without an announcement in the welcome message. The first arrives four hours later, including for users who abandon the funnel, with up to three reminders by default. No reminder control appears in the normal onboarding flow. Users can stop with /stop or the Stop reminders button on follow-up messages. Telegram does not notify this bot whether a user actually sends a message to support, so opening the support link does not stop reminders. Restart resets the flow and reminder schedule. Existing users retain their prior reminder preferences until /start. The worker must be online for deliveries; overdue messages are processed after restart without a backlog. The SQLite schema migrates automatically to track all three proof messages.

## Content
Edit WELCOME, INTRO, STORIES, QUESTION and contact() in bot.py. Images are in images/. The supplied results are labeled as reported, unverified examples; gross profit and balance are not interchangeable. Confirm the testimonials, permissions, amounts, currency and 60-day offer before publishing. No monthly earnings promise is made. This bot is an onboarding and contact funnel, not trading execution or automatic trial activation.

## Configuration
- INTRO_SECONDS: default 8
- MAX_REMINDERS: default 3
- SUPPORT_USERNAME: default forexalgosupport (without @)
- DB_PATH: persistent SQLite location

## Checks
Run `python -m py_compile bot.py` for syntax. Live test with your own token: verify both branches, all three images automatically, cleanup, contact link, automatic reminders and opt-out, restart and /stop. For an accelerated local reminder test temporarily change REMINDER_SECONDS to 15, and restore it to 4 * 60 * 60 before deployment.

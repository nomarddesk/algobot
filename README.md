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
/start -> free/paid -> intro (8 seconds) -> three photo updates (20 seconds each) -> decision -> direct support link. Next buttons let users advance early. The previous bot message is deleted only after a new message sends successfully. Telegram generally limits message deletion to 48 hours; old keyboards are removed if possible when deletion fails. Native buttons use plain text without heart emojis. Telegram does not expose custom pink or fixed white inline button backgrounds; neutral buttons follow the user's Telegram theme. Exact pink and white branding would require a separate Telegram Mini App interface.

Free users see the 60-day trial contact; paid users see a paid-package inquiry. Both reach the same support handle with the prefilled draft: “hello, im interested in the trading bot, how can i get access to it?” The user must press Send in the support chat. The same draft is used by reminder contact buttons. Reminders are opt-in at the contact screen; sent every four hours, up to three by default. Users can stop with /stop, Stop reminders, or I have contacted support. The URL button itself does not tell the bot whether users actually contacted the support account. Restart resets the flow and reminders. The worker must be online for deliveries; overdue messages are processed after a restart, without sending a backlog of reminders.

## Content
Edit WELCOME, INTRO, STORIES, QUESTION and contact() in bot.py. Images are in images/. The supplied results are labeled as reported, unverified examples; gross profit and balance are not interchangeable. Confirm the testimonials, permissions, amounts, currency and 60-day offer before publishing. No monthly earnings promise is made. This bot is an onboarding and contact funnel, not trading execution or automatic trial activation.

## Configuration
- INTRO_SECONDS: default 8
- STORY_SECONDS: default 20
- MAX_REMINDERS: default 3
- SUPPORT_USERNAME: default forexalgosupport (without @)
- DB_PATH: persistent SQLite location

## Checks
Run `python -m py_compile bot.py` for syntax. Live test with your own token: verify both branches, all three images, Next, contact link, reminder opt-in/opt-out, restart and /stop. For an accelerated local reminder test temporarily change REMINDER_SECONDS to 15, and restore it to 4 * 60 * 60 before deployment.

# Telegram Bot Setup Guide

This guide explains how to create a Telegram bot and get the required credentials for alert notifications.

## Step 1: Create a Bot

1. Open Telegram and search for **@BotFather**.
2. Send the command `/newbot`.
3. Follow the prompts:
   - Choose a **display name** (e.g. "Instagram Monitor").
   - Choose a **username** ending in `bot` (e.g. `my_ig_monitor_bot`).
4. BotFather will reply with your **bot token** — a string like:
   ```
   123456789:ABCdefGhIjKlMnOpQrStUvWxYz
   ```
5. Save this as `TELEGRAM_BOT_TOKEN` in your `.env` file.

## Step 2: Get Your Chat ID

1. Start a conversation with your new bot (search for it by username and press **Start**).
2. Send any message to the bot (e.g. "hello").
3. Open this URL in your browser (replace `<TOKEN>` with your bot token):
   ```
   https://api.telegram.org/bot<TOKEN>/getUpdates
   ```
4. Look for `"chat":{"id":` in the response — that number is your **chat ID**.
5. Save this as `TELEGRAM_CHAT_ID` in your `.env` file.

### Using a Group Chat

If you prefer alerts in a group:

1. Add the bot to the group.
2. Send a message in the group.
3. Use the `/getUpdates` URL above — the group chat ID is a **negative number** (e.g. `-1001234567890`).

## Step 3: Configure `.env`

```env
TELEGRAM_BOT_TOKEN=123456789:ABCdefGhIjKlMnOpQrStUvWxYz
TELEGRAM_CHAT_ID=987654321
```

## Step 4: Test

Run the test notification command:

```powershell
python -m instagram_downloader test-notify
```

You should see:
```
📡 Sending test notifications...

  ✅ telegram: ok
```

## Troubleshooting

| Problem | Solution |
|---------|----------|
| `error: HTTP 401` | Bot token is invalid — recreate with BotFather |
| `error: HTTP 400` | Chat ID is wrong — redo Step 2 |
| `skipped` | Token or chat ID not set in `.env` |
| No message received | Make sure you started a conversation with the bot first |

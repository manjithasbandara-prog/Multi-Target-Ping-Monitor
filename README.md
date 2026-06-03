# "Is It Down?" - Multi-Target Ping Monitor

Continuously monitors a list of IP addresses or domains and alerts when a host stops responding or its latency crosses a threshold.

## Features

- Monitors multiple targets in one loop
- Detects outages after consecutive failures
- Flags latency spikes above a configurable threshold
- Sends alerts to Discord webhooks or Telegram bot chats
- Works on Windows and Unix-like systems using the built-in `ping` command

## Quick Start

1. Install Python 3.10 or newer.
2. Run the monitor:

```bash
python monitor.py 8.8.8.8 1.1.1.1 --interval 5 --latency-threshold 150
```

If you want alerts, set one of the following environment variables before starting it:

- Discord: `DISCORD_WEBHOOK_URL`
- Telegram: `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`

## Example

```bash
set DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
python monitor.py 8.8.8.8 your-router.local example.com
```

## CLI Options

- `--interval`: seconds between polling rounds
- `--timeout`: ping timeout in seconds
- `--latency-threshold`: latency threshold in milliseconds
- `--failure-threshold`: consecutive failures before a host is marked down
- `--cooldown`: minimum seconds between repeated alerts for the same host

## Notes

The script uses the local `ping` command instead of a third-party dependency, which keeps setup simple and avoids extra installs.
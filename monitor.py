#!/usr/bin/env python3
"""Multi-target ping monitor with optional webhook alerts.

Continuously checks one or more hosts, reports latency spikes, and sends
notifications to Discord or Telegram when a host goes down or recovers.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable
from urllib import parse, request


def utc_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def parse_targets(values: list[str]) -> list[str]:
    targets: list[str] = []
    for value in values:
        for item in value.split(","):
            cleaned = item.strip()
            if cleaned:
                targets.append(cleaned)
    return targets


def ping_once(host: str, timeout_seconds: int) -> tuple[bool, float | None, str]:
    system = platform.system().lower()
    if system == "windows":
        command = ["ping", "-n", "1", "-w", str(max(1, timeout_seconds) * 1000), host]
    else:
        command = ["ping", "-c", "1", "-W", str(max(1, timeout_seconds)), host]

    start = time.perf_counter()
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return False, None, "ping command is not available on this system"

    elapsed_ms = (time.perf_counter() - start) * 1000
    output = f"{completed.stdout}\n{completed.stderr}".lower()
    success = completed.returncode == 0

    if success:
        return True, elapsed_ms, output

    if "time=" in output or "time<" in output:
        return True, elapsed_ms, output

    return False, None, output


def extract_ping_latency(output: str) -> float | None:
    for token in output.replace("=", " ").replace("<", " ").split():
        if token.endswith("ms"):
            raw_value = token[:-2]
            try:
                return float(raw_value)
            except ValueError:
                continue
    return None


def build_message(title: str, host: str, detail: str) -> str:
    return f"[{utc_now()}] {title} - {host}: {detail}"


def send_discord(webhook_url: str, message: str) -> None:
    payload = json.dumps({"content": message}).encode("utf-8")
    req = request.Request(
        webhook_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with request.urlopen(req, timeout=10) as response:
        response.read()


def send_telegram(bot_token: str, chat_id: str, message: str) -> None:
    api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    form_data = parse.urlencode({"chat_id": chat_id, "text": message}).encode("utf-8")
    req = request.Request(api_url, data=form_data, method="POST")
    with request.urlopen(req, timeout=10) as response:
        response.read()


@dataclass
class Notifier:
    discord_webhook_url: str | None = None
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None

    def notify(self, message: str) -> None:
        errors: list[str] = []
        sent = False

        if self.discord_webhook_url:
            try:
                send_discord(self.discord_webhook_url, message)
                sent = True
            except Exception as exc:  # pragma: no cover - network/runtime dependent
                errors.append(f"Discord: {exc}")

        if self.telegram_bot_token and self.telegram_chat_id:
            try:
                send_telegram(self.telegram_bot_token, self.telegram_chat_id, message)
                sent = True
            except Exception as exc:  # pragma: no cover - network/runtime dependent
                errors.append(f"Telegram: {exc}")

        if not sent and errors:
            raise RuntimeError("; ".join(errors))


@dataclass
class TargetState:
    failures: int = 0
    is_down: bool = False
    last_alert_at: float = 0.0
    last_latency_ms: float | None = None


def should_alert(last_alert_at: float, cooldown_seconds: int) -> bool:
    return (time.time() - last_alert_at) >= cooldown_seconds


def monitor_targets(
    targets: Iterable[str],
    interval_seconds: int,
    timeout_seconds: int,
    latency_threshold_ms: float,
    failure_threshold: int,
    cooldown_seconds: int,
    notifier: Notifier,
) -> None:
    states = {target: TargetState() for target in targets}

    print(f"[{utc_now()}] Monitoring {len(states)} target(s): {', '.join(states)}")

    while True:
        for target, state in states.items():
            success, measured_latency_ms, output = ping_once(target, timeout_seconds)
            parsed_latency_ms = extract_ping_latency(output)
            current_latency_ms = measured_latency_ms or parsed_latency_ms

            if success:
                state.failures = 0
                state.last_latency_ms = current_latency_ms

                if state.is_down:
                    state.is_down = False
                    message = build_message("RECOVERED", target, "host is responding again")
                    print(message)
                    if should_alert(state.last_alert_at, cooldown_seconds):
                        notifier.notify(message)
                        state.last_alert_at = time.time()
                    continue

                if current_latency_ms is not None and current_latency_ms >= latency_threshold_ms:
                    message = build_message(
                        "LATENCY ALERT",
                        target,
                        f"latency {current_latency_ms:.1f} ms is above threshold {latency_threshold_ms:.1f} ms",
                    )
                    print(message)
                    if should_alert(state.last_alert_at, cooldown_seconds):
                        notifier.notify(message)
                        state.last_alert_at = time.time()
                else:
                    print(
                        f"[{utc_now()}] OK - {target} ({current_latency_ms:.1f} ms)"
                        if current_latency_ms is not None
                        else f"[{utc_now()}] OK - {target}"
                    )
                continue

            state.failures += 1
            print(f"[{utc_now()}] FAIL - {target} (attempt {state.failures}/{failure_threshold})")

            if state.failures >= failure_threshold and not state.is_down:
                state.is_down = True
                message = build_message("DOWN", target, "host stopped responding")
                print(message)
                if should_alert(state.last_alert_at, cooldown_seconds):
                    notifier.notify(message)
                    state.last_alert_at = time.time()

        time.sleep(max(1, interval_seconds))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Monitor multiple targets and alert on outages or latency spikes.")
    parser.add_argument(
        "targets",
        nargs="*",
        help="Hosts or IPs to monitor. You can pass multiple values or comma-separated lists.",
    )
    parser.add_argument("--interval", type=int, default=5, help="Seconds between monitor rounds.")
    parser.add_argument("--timeout", type=int, default=2, help="Ping timeout in seconds.")
    parser.add_argument(
        "--latency-threshold",
        type=float,
        default=150.0,
        help="Latency in milliseconds that triggers an alert.",
    )
    parser.add_argument(
        "--failure-threshold",
        type=int,
        default=3,
        help="Consecutive ping failures before a target is marked down.",
    )
    parser.add_argument(
        "--cooldown",
        type=int,
        default=60,
        help="Minimum seconds between repeated alerts for the same target.",
    )
    parser.add_argument(
        "--discord-webhook-url",
        default=os.getenv("DISCORD_WEBHOOK_URL", ""),
        help="Discord webhook URL used for alerts.",
    )
    parser.add_argument(
        "--telegram-bot-token",
        default=os.getenv("TELEGRAM_BOT_TOKEN", os.getenv("BOT_TOKEN", "")),
        help="Telegram bot token used for alerts.",
    )
    parser.add_argument(
        "--telegram-chat-id",
        default=os.getenv("TELEGRAM_CHAT_ID", os.getenv("CHAT_ID", "")),
        help="Telegram chat id used for alerts.",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    targets = parse_targets(args.targets)

    if not targets:
        targets = ["8.8.8.8", "1.1.1.1"]

    notifier = Notifier(
        discord_webhook_url=args.discord_webhook_url or None,
        telegram_bot_token=args.telegram_bot_token or None,
        telegram_chat_id=args.telegram_chat_id or None,
    )

    if not notifier.discord_webhook_url and not (notifier.telegram_bot_token and notifier.telegram_chat_id):
        print("No webhook configured. Output will stay local unless you set Discord or Telegram environment variables.")

    try:
        monitor_targets(
            targets=targets,
            interval_seconds=args.interval,
            timeout_seconds=args.timeout,
            latency_threshold_ms=args.latency_threshold,
            failure_threshold=args.failure_threshold,
            cooldown_seconds=args.cooldown,
            notifier=notifier,
        )
    except KeyboardInterrupt:
        print("\nStopping monitor.")
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
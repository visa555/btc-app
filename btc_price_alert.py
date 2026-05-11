import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib import error as urlerror
from urllib import request as urlrequest

import websocket

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass

SCRIPT_DIR = Path(__file__).resolve().parent


def env_float(name: str, default: float | None = None) -> float | None:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def parse_line_targets(raw: str | None) -> list[str]:
    if raw is None:
        return []
    parts = re.split(r"[\s,;]+", raw.strip())
    return [part for part in parts if part]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Realtime BTC price alert from Binance (BTCUSDT)."
    )
    parser.add_argument(
        "--upper",
        type=float,
        default=env_float("UPPER_PRICE"),
        help="Trigger alert when price is >= this value.",
    )
    parser.add_argument(
        "--lower",
        type=float,
        default=env_float("LOWER_PRICE"),
        help="Trigger alert when price is <= this value.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Exit after the first alert is triggered.",
    )
    parser.add_argument(
        "--cooldown",
        type=int,
        default=env_int("COOLDOWN_SECONDS", 30),
        help="Seconds to wait before repeating the same alert (default: 30).",
    )
    parser.add_argument(
        "--line-channel-token",
        type=str,
        default=os.getenv("LINE_CHANNEL_ACCESS_TOKEN"),
        help=(
            "LINE Messaging API channel access token. "
            "You can also set LINE_CHANNEL_ACCESS_TOKEN."
        ),
    )
    parser.add_argument(
        "--line-user-id",
        type=str,
        default=os.getenv("LINE_USER_ID"),
        help=(
            "LINE userId/groupId/roomId for Messaging API push. "
            "Multiple targets are supported with comma-separated values "
            "(or set LINE_USER_ID)."
        ),
    )
    parser.add_argument(
        "--line-enabled",
        action="store_true",
        default=env_bool("LINE_ENABLED", False),
        help="Enable LINE messaging alerts (default: off, or set LINE_ENABLED=1).",
    )
    parser.add_argument(
        "--no-sound",
        action="store_true",
        help="Disable local sound alert.",
    )
    parser.add_argument(
        "--sound-file",
        type=str,
        default=os.getenv("ALERT_SOUND_FILE"),
        help="Optional sound file path (.wav/.mp3).",
    )
    return parser.parse_args()


class AlertState:
    def __init__(self, upper: float | None, lower: float | None, cooldown: int, once: bool):
        self.upper = upper
        self.lower = lower
        self.cooldown = cooldown
        self.once = once
        self.last_upper_alert = 0.0
        self.last_lower_alert = 0.0

    def should_alert_upper(self, price: float) -> bool:
        if self.upper is None:
            return False
        if price < self.upper:
            return False
        now = time.time()
        if now - self.last_upper_alert < self.cooldown:
            return False
        self.last_upper_alert = now
        return True

    def should_alert_lower(self, price: float) -> bool:
        if self.lower is None:
            return False
        if price > self.lower:
            return False
        now = time.time()
        if now - self.last_lower_alert < self.cooldown:
            return False
        self.last_lower_alert = now
        return True


def play_alert_sound(sound_file: str | None = None) -> None:
    normalized: str | None = None

    if sound_file and sound_file.strip():
        raw = sound_file.strip()
        raw_path = Path(raw)
        candidates = [raw_path]
        if not raw_path.is_absolute():
            candidates.append(Path.cwd() / raw_path)
            candidates.append(SCRIPT_DIR / raw_path)

        for candidate in candidates:
            if candidate.is_file():
                normalized = str(candidate)
                break

    try:
        import winsound
    except Exception:
        winsound = None

    if normalized:
        ext = Path(normalized).suffix.lower()

        if ext == ".wav" and winsound is not None:
            try:
                winsound.PlaySound(normalized, winsound.SND_FILENAME | winsound.SND_ASYNC)
                return
            except Exception:
                pass

        try:
            import pygame

            if not pygame.mixer.get_init():
                pygame.mixer.init()
            pygame.mixer.music.load(normalized)
            pygame.mixer.music.play()
            return
        except Exception:
            pass

    if winsound is not None:
        try:
            winsound.Beep(1200, 500)
            winsound.Beep(800, 500)
            return
        except Exception:
            pass

    # Fallback for non-Windows terminals.
    print("\a", end="", flush=True)


def beep() -> None:
    play_alert_sound()


def send_line_messaging_push(
    channel_access_token: str,
    to: str,
    message: str,
    timeout: int = 10,
) -> tuple[bool, str]:
    endpoint = "https://api.line.me/v2/bot/message/push"
    payload = {
        "to": to,
        "messages": [
            {
                "type": "text",
                "text": message,
            }
        ],
    }
    data = json.dumps(payload).encode("utf-8")
    req = urlrequest.Request(endpoint, data=data, method="POST")
    req.add_header("Authorization", f"Bearer {channel_access_token}")
    req.add_header("Content-Type", "application/json")

    try:
        with urlrequest.urlopen(req, timeout=timeout) as response:
            status_code = getattr(response, "status", 200)
            if 200 <= status_code < 300:
                return True, "LINE messaging push sent"
            return False, f"LINE messaging failed with status {status_code}"
    except urlerror.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="ignore")
        except Exception:
            body = ""
        suffix = f" body={body}" if body else ""
        return False, f"LINE messaging HTTP error: {exc.code}{suffix}"
    except urlerror.URLError as exc:
        return False, f"LINE messaging URL error: {exc.reason}"
    except Exception as exc:
        return False, f"LINE messaging error: {exc}"


def format_now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def main() -> None:
    args = parse_args()

    if args.upper is None and args.lower is None:
        print("Error: please provide at least one threshold (--upper and/or --lower).")
        sys.exit(1)

    state = AlertState(args.upper, args.lower, args.cooldown, args.once)
    ws_url = "wss://stream.binance.com:9443/ws/btcusdt@trade"
    stop_after_alert = False
    sound_enabled = not args.no_sound
    line_targets = parse_line_targets(args.line_user_id)
    line_enabled = bool(args.line_enabled and args.line_channel_token and line_targets)

    if args.line_enabled and not line_enabled:
        print(
            "Warning: LINE is enabled but configuration is incomplete "
            "(missing token or target IDs). LINE messaging will stay off."
        )

    print("Binance BTCUSDT realtime alert is running...")
    print(f"Upper threshold: {state.upper}")
    print(f"Lower threshold: {state.lower}")
    print(f"Cooldown: {state.cooldown}s")
    print(f"Sound: {'on' if sound_enabled else 'off'}")
    if line_enabled:
        print(f"LINE messaging: on ({len(line_targets)} target(s))")
    else:
        print("LINE messaging: off")
    print("Press Ctrl+C to stop.\n")

    def on_message(ws: websocket.WebSocketApp, message: str) -> None:
        del ws
        nonlocal stop_after_alert
        try:
            payload = json.loads(message)
            price = float(payload["p"])
        except (KeyError, ValueError, json.JSONDecodeError):
            return

        print(f"[{format_now()}] BTCUSDT: {price:,.2f}", end="\r", flush=True)

        triggered = False

        if state.should_alert_upper(price):
            alert_text = (
                f"[{format_now()}] ALERT: BTCUSDT reached above target (>= {state.upper:,.2f}). "
                f"Current: {price:,.2f}"
            )
            print(f"\n{alert_text}")
            if sound_enabled:
                play_alert_sound(args.sound_file)
            if line_enabled:
                failed_targets: list[str] = []
                for target in line_targets:
                    ok, info = send_line_messaging_push(
                        args.line_channel_token,
                        target,
                        alert_text,
                    )
                    if not ok:
                        failed_targets.append(f"{target}: {info}")
                for fail in failed_targets:
                    print(f"[{format_now()}] LINE send failed: {fail}")
            triggered = True

        if state.should_alert_lower(price):
            alert_text = (
                f"[{format_now()}] ALERT: BTCUSDT dropped below target (<= {state.lower:,.2f}). "
                f"Current: {price:,.2f}"
            )
            print(f"\n{alert_text}")
            if sound_enabled:
                play_alert_sound(args.sound_file)
            if line_enabled:
                failed_targets: list[str] = []
                for target in line_targets:
                    ok, info = send_line_messaging_push(
                        args.line_channel_token,
                        target,
                        alert_text,
                    )
                    if not ok:
                        failed_targets.append(f"{target}: {info}")
                for fail in failed_targets:
                    print(f"[{format_now()}] LINE send failed: {fail}")
            triggered = True

        if triggered and state.once and not stop_after_alert:
            stop_after_alert = True
            print("Exit because --once is enabled.")
            ws_app.close()

    def on_error(ws: websocket.WebSocketApp, error: object) -> None:
        del ws
        print(f"\nSocket error: {error}")

    def on_close(
        ws: websocket.WebSocketApp, close_status_code: int | None, close_msg: str | None
    ) -> None:
        del ws
        print(f"\nSocket closed: code={close_status_code}, message={close_msg}")

    ws_app = websocket.WebSocketApp(
        ws_url,
        on_message=on_message,
        on_error=on_error,
        on_close=on_close,
    )

    try:
        ws_app.run_forever(ping_interval=20, ping_timeout=10)
    except KeyboardInterrupt:
        print("\nStopped by user.")


if __name__ == "__main__":
    main()

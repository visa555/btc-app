import queue
import threading
import tkinter as tk
from tkinter import messagebox
import os
import json
import datetime

import websocket

from btc_price_alert import (
    AlertState,
    format_now,
    parse_line_targets,
    play_alert_sound,
    send_line_messaging_push,
)
from trend_analysis import (
    TrendResult,
    SupportResistance,
    DivergenceResult,
    TREND_COLORS,
    analyze_trend_4h,
    trend_summary,
)

def _ms_until_next_hour() -> int:
    now = datetime.datetime.now()
    next_hour = (now + datetime.timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    return max(int((next_hour - now).total_seconds() * 1000), 1000)


class PriceMonitor:
    def __init__(self, event_queue: queue.Queue):
        self.event_queue = event_queue
        self.stop_event = threading.Event()
        self.thread = None
        self.ws_app = None
        self.state = None
        self.line_channel_token = ""
        self.line_targets: list[str] = []
        self.line_notifications_enabled = False
        self.sound_enabled = True
        self.sound_file = None

    def start(
        self,
        upper: float | None,
        lower: float | None,
        cooldown: int,
        once: bool,
        line_enabled: bool,
        line_channel_token: str,
        line_targets: list[str],
        sound_enabled: bool,
        sound_file: str | None,
    ) -> None:
        if self.thread and self.thread.is_alive():
            return

        self.stop_event.clear()
        self.state = AlertState(upper, lower, cooldown, once)
        self.line_channel_token = line_channel_token.strip()
        self.line_targets = [target.strip() for target in line_targets if target.strip()]
        self.line_notifications_enabled = bool(
            line_enabled and self.line_channel_token and self.line_targets
        )
        self.sound_enabled = sound_enabled
        self.sound_file = sound_file
        self.thread = threading.Thread(target=self._run_socket, daemon=True)
        self.thread.start()

    def disable_line_notifications(self) -> bool:
        was_enabled = self._line_enabled()
        self.line_notifications_enabled = False
        return was_enabled

    def enable_line_notifications(self) -> tuple[bool, str]:
        if not self.line_channel_token:
            return False, "Missing LINE Channel Token."
        if not self.line_targets:
            return False, "Missing LINE target IDs."
        self.line_notifications_enabled = True
        return True, "LINE notifications enabled."

    def stop(self) -> None:
        self.stop_event.set()
        if self.ws_app is not None:
            self.ws_app.close()

    def _run_socket(self) -> None:
        ws_url = "wss://stream.binance.com:9443/ws/btcusdt@trade"

        def on_message(ws: websocket.WebSocketApp, message: str) -> None:
            del ws
            if self.stop_event.is_set() or self.state is None:
                return

            try:
                payload = json.loads(message)
                price = float(payload["p"])
            except Exception:
                return

            self.event_queue.put(("price", price))
            triggered = False

            if self.state.should_alert_upper(price):
                text = (
                    f"[{format_now()}] ALERT: BTCUSDT reached above target "
                    f"(>= {self.state.upper:,.2f}). Current: {price:,.2f}"
                )
                self.event_queue.put(("alert", text))
                if self.sound_enabled:
                    play_alert_sound(self.sound_file)
                if self._line_enabled():
                    for target in self.line_targets:
                        ok, info = send_line_messaging_push(
                            self.line_channel_token,
                            target,
                            text,
                        )
                        if not ok:
                            self.event_queue.put(("error", f"LINE send failed ({target}): {info}"))
                triggered = True

            if self.state.should_alert_lower(price):
                text = (
                    f"[{format_now()}] ALERT: BTCUSDT dropped below target "
                    f"(<= {self.state.lower:,.2f}). Current: {price:,.2f}"
                )
                self.event_queue.put(("alert", text))
                if self.sound_enabled:
                    play_alert_sound(self.sound_file)
                if self._line_enabled():
                    for target in self.line_targets:
                        ok, info = send_line_messaging_push(
                            self.line_channel_token,
                            target,
                            text,
                        )
                        if not ok:
                            self.event_queue.put(("error", f"LINE send failed ({target}): {info}"))
                triggered = True

            if triggered and self.state.once:
                self.event_queue.put(("status", "Stopped after first alert (--once)."))
                self.stop_event.set()
                self.ws_app.close()

        def on_error(ws: websocket.WebSocketApp, error: object) -> None:
            del ws
            self.event_queue.put(("error", f"Socket error: {error}"))

        def on_close(
            ws: websocket.WebSocketApp, close_status_code: int | None, close_msg: str | None
        ) -> None:
            del ws
            self.event_queue.put(
                (
                    "status",
                    f"Socket closed: code={close_status_code}, message={close_msg}",
                )
            )

        self.ws_app = websocket.WebSocketApp(
            ws_url,
            on_message=on_message,
            on_error=on_error,
            on_close=on_close,
        )

        self.event_queue.put(("status", "Connecting to Binance WebSocket..."))
        self.ws_app.run_forever(ping_interval=20, ping_timeout=10)

    def _line_enabled(self) -> bool:
        return bool(
            self.line_notifications_enabled and self.line_channel_token and self.line_targets
        )

    def is_line_enabled(self) -> bool:
        return self._line_enabled()


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("BTC Price Alert UI (Binance)")
        self.root.geometry("700x500")

        self.event_queue = queue.Queue()
        self.monitor = PriceMonitor(self.event_queue)

        self.upper_var = tk.StringVar()
        self.lower_var = tk.StringVar()
        self.cooldown_var = tk.StringVar(value="30")
        self.once_var = tk.BooleanVar(value=False)
        self.sound_var = tk.BooleanVar(value=True)
        self.line_channel_token_var = tk.StringVar()
        self.line_user_id_var = tk.StringVar()
        self.sound_file_var = tk.StringVar()
        self.line_toggle_text = tk.StringVar(value="Toggle LINE")

        self.price_var = tk.StringVar(value="-")
        self.status_var = tk.StringVar(value="Idle")

        self.trend_var = tk.StringVar(value="-")
        self.rsi_var = tk.StringVar(value="-")
        self.macd_var = tk.StringVar(value="-")
        self.hist_var = tk.StringVar(value="-")
        self.trend_updated_var = tk.StringVar(value="ยังไม่ได้โหลด")
        self.sr_s1_var = tk.StringVar(value="-")
        self.sr_s2_var = tk.StringVar(value="-")
        self.sr_r1_var = tk.StringVar(value="-")
        self.sr_r2_var = tk.StringVar(value="-")
        self.sr_pivot_var = tk.StringVar(value="-")
        self._trend_label_widget: tk.Label | None = None
        self._sr_frame: tk.Frame | None = None
        self._div_bull_label: tk.Label | None = None
        self._div_bear_label: tk.Label | None = None
        self._last_div_bullish = False
        self._last_div_bearish = False
        self._last_div_hidden_bullish = False
        self._last_div_hidden_bearish = False
        self._trend_refresh_job: str | None = None

        self._sr_initial_set = False
        self.sr_alert_var = tk.BooleanVar(value=False)
        self._sr_alert_s1: float | None = None  # adjusted S1 level
        self._sr_alert_r1: float | None = None  # adjusted R1 level
        self._sr_alert_s1_fired = False
        self._sr_alert_r1_fired = False

        self._build_ui()
        self._load_defaults_from_env()
        self.root.after(200, self._process_events)
        self.root.after(500, self._fetch_trend_async)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _load_defaults_from_env(self) -> None:
        self.upper_var.set(os.getenv("UPPER_PRICE", ""))
        self.lower_var.set(os.getenv("LOWER_PRICE", ""))
        self.cooldown_var.set(os.getenv("COOLDOWN_SECONDS", "30"))
        self.sound_file_var.set(os.getenv("ALERT_SOUND_FILE", ""))
        self.line_channel_token_var.set(os.getenv("LINE_CHANNEL_ACCESS_TOKEN", ""))
        self.line_user_id_var.set(os.getenv("LINE_USER_ID", ""))

    def _build_ui(self) -> None:
        self.root.geometry("760x680")
        form = tk.Frame(self.root)
        form.pack(fill="x", padx=14, pady=10)

        tk.Label(form, text="Upper (>=)").grid(row=0, column=0, sticky="w")
        tk.Entry(form, textvariable=self.upper_var, width=14).grid(row=0, column=1, padx=6, pady=4)

        tk.Label(form, text="Lower (<=)").grid(row=0, column=2, sticky="w")
        tk.Entry(form, textvariable=self.lower_var, width=14).grid(row=0, column=3, padx=6, pady=4)

        tk.Label(form, text="Cooldown (s)").grid(row=1, column=0, sticky="w")
        tk.Entry(form, textvariable=self.cooldown_var, width=14).grid(row=1, column=1, padx=6, pady=4)

        tk.Checkbutton(form, text="Once", variable=self.once_var).grid(
            row=1, column=2, columnspan=2, sticky="w"
        )

        tk.Checkbutton(form, text="Sound", variable=self.sound_var).grid(
            row=2, column=0, sticky="w"
        )

        tk.Label(form, text="Sound file (.wav)").grid(row=2, column=2, sticky="w")
        tk.Entry(form, textvariable=self.sound_file_var, width=14).grid(
            row=2, column=3, padx=6, pady=4
        )

        tk.Label(form, text="LINE Channel Token").grid(row=3, column=0, sticky="w")
        tk.Entry(form, textvariable=self.line_channel_token_var, width=44, show="*").grid(
            row=3, column=1, columnspan=3, padx=6, pady=4, sticky="we"
        )

        tk.Label(form, text="User IDs / Group IDs").grid(row=4, column=0, sticky="w")
        tk.Entry(form, textvariable=self.line_user_id_var, width=44).grid(
            row=4, column=1, columnspan=3, padx=6, pady=4, sticky="we"
        )

        action = tk.Frame(self.root)
        action.pack(fill="x", padx=14, pady=6)

        tk.Button(action, text="Start", width=12, command=self._start).pack(side="left", padx=4)
        tk.Button(action, text="Stop", width=12, command=self._stop).pack(side="left", padx=4)
        tk.Button(action, textvariable=self.line_toggle_text, width=12, command=self._toggle_line).pack(
            side="left", padx=4
        )

        info = tk.Frame(self.root)
        info.pack(fill="x", padx=14, pady=6)

        tk.Label(info, text="Current BTCUSDT:", font=("Segoe UI", 11, "bold")).pack(side="left")
        tk.Label(info, textvariable=self.price_var, font=("Consolas", 14, "bold")).pack(side="left", padx=8)

        tk.Label(self.root, textvariable=self.status_var, anchor="w", fg="gray25").pack(
            fill="x", padx=14, pady=2
        )

        self._build_trend_panel()

        tk.Label(self.root, text="Event Log").pack(anchor="w", padx=14)

        self.log = tk.Text(self.root, height=10, wrap="word")
        self.log.pack(fill="both", expand=True, padx=14, pady=8)
        self.log.configure(state="disabled")

    def _build_trend_panel(self) -> None:
        frame = tk.LabelFrame(self.root, text="วิเคราะห์แนวโน้ม TF 4H (RSI / MACD)", padx=10, pady=6)
        frame.pack(fill="x", padx=14, pady=(4, 2))

        row0 = tk.Frame(frame)
        row0.pack(fill="x")

        tk.Label(row0, text="แนวโน้ม:", font=("Segoe UI", 10, "bold")).pack(side="left")
        self._trend_label_widget = tk.Label(
            row0,
            textvariable=self.trend_var,
            font=("Segoe UI", 13, "bold"),
            fg="#888888",
            width=8,
        )
        self._trend_label_widget.pack(side="left", padx=(6, 20))

        tk.Label(row0, text="RSI(14):").pack(side="left")
        tk.Label(row0, textvariable=self.rsi_var, font=("Consolas", 11), width=7).pack(side="left", padx=(4, 20))

        tk.Label(row0, text="MACD:").pack(side="left")
        tk.Label(row0, textvariable=self.macd_var, font=("Consolas", 10), width=8).pack(side="left", padx=4)

        tk.Label(row0, text="Signal:").pack(side="left")
        tk.Label(row0, textvariable=self.hist_var, font=("Consolas", 10), width=8).pack(side="left", padx=4)

        # SR row — always visible
        self._sr_frame = tk.Frame(frame, pady=2)

        self._sr_support_label = tk.Label(self._sr_frame, text="แนวรับ:", fg="#1a6bbf", font=("Segoe UI", 9, "bold"))
        self._sr_support_label.pack(side="left")
        tk.Label(self._sr_frame, text="S1", fg="#1a6bbf").pack(side="left", padx=(4, 0))
        tk.Label(self._sr_frame, text="1H", fg="#5599cc", font=("Segoe UI", 7)).pack(side="left", padx=(1, 0))
        self._sr_s1_val = tk.Label(self._sr_frame, textvariable=self.sr_s1_var, fg="#1a6bbf", font=("Consolas", 10, "bold"))
        self._sr_s1_val.pack(side="left", padx=(2, 8))
        tk.Label(self._sr_frame, text="S2", fg="#1a6bbf").pack(side="left")
        tk.Label(self._sr_frame, text="4H", fg="#5599cc", font=("Segoe UI", 7)).pack(side="left", padx=(1, 0))
        self._sr_s2_val = tk.Label(self._sr_frame, textvariable=self.sr_s2_var, fg="#1a6bbf", font=("Consolas", 10, "bold"))
        self._sr_s2_val.pack(side="left", padx=(2, 18))

        tk.Label(self._sr_frame, text="Pivot", fg="#666666").pack(side="left")
        tk.Label(self._sr_frame, textvariable=self.sr_pivot_var, fg="#666666", font=("Consolas", 10)).pack(side="left", padx=(2, 18))

        self._sr_resist_label = tk.Label(self._sr_frame, text="แนวต้าน:", fg="#bb2222", font=("Segoe UI", 9, "bold"))
        self._sr_resist_label.pack(side="left")
        tk.Label(self._sr_frame, text="R1", fg="#bb2222").pack(side="left", padx=(4, 0))
        tk.Label(self._sr_frame, text="1H", fg="#cc7777", font=("Segoe UI", 7)).pack(side="left", padx=(1, 0))
        self._sr_r1_val = tk.Label(self._sr_frame, textvariable=self.sr_r1_var, fg="#bb2222", font=("Consolas", 10, "bold"))
        self._sr_r1_val.pack(side="left", padx=(2, 8))
        tk.Label(self._sr_frame, text="R2", fg="#bb2222").pack(side="left")
        tk.Label(self._sr_frame, text="4H", fg="#cc7777", font=("Segoe UI", 7)).pack(side="left", padx=(1, 0))
        self._sr_r2_val = tk.Label(self._sr_frame, textvariable=self.sr_r2_var, fg="#bb2222", font=("Consolas", 10, "bold"))
        self._sr_r2_val.pack(side="left", padx=(2, 0))

        # Divergence row — always visible
        div_frame = tk.Frame(frame)
        div_frame.pack(fill="x", pady=(4, 0))

        tk.Label(div_frame, text="Divergence:", font=("Segoe UI", 9, "bold"), fg="#555555").pack(side="left")
        self._div_bull_label = tk.Label(
            div_frame, text="", font=("Segoe UI", 9, "bold"), fg="#00aa44", anchor="w"
        )
        self._div_bull_label.pack(side="left", padx=(6, 0))
        self._div_bear_label = tk.Label(
            div_frame, text="", font=("Segoe UI", 9, "bold"), fg="#cc2222", anchor="w"
        )
        self._div_bear_label.pack(side="left", padx=(6, 0))
        self._div_hidden_bull_label = tk.Label(
            div_frame, text="", font=("Segoe UI", 9, "bold"), fg="#007733", anchor="w"
        )
        self._div_hidden_bull_label.pack(side="left", padx=(6, 0))
        self._div_hidden_bear_label = tk.Label(
            div_frame, text="", font=("Segoe UI", 9, "bold"), fg="#993300", anchor="w"
        )
        self._div_hidden_bear_label.pack(side="left", padx=(6, 0))
        self._div_none_label = tk.Label(
            div_frame, text="ไม่พบ", font=("Segoe UI", 9), fg="#aaaaaa"
        )
        self._div_none_label.pack(side="left", padx=(6, 0))

        self._sr_bottom_frame = tk.Frame(frame)
        self._sr_bottom_frame.pack(fill="x", pady=(4, 0))

        tk.Label(self._sr_bottom_frame, text="อัปเดต:", fg="gray40").pack(side="left")
        tk.Label(self._sr_bottom_frame, textvariable=self.trend_updated_var, fg="gray40", font=("Consolas", 9)).pack(
            side="left", padx=(4, 16)
        )
        tk.Button(self._sr_bottom_frame, text="Refresh", width=9, command=self._fetch_trend_async).pack(side="left")
        tk.Checkbutton(
            self._sr_bottom_frame,
            text="แจ้งเตือนเมื่อถึง S1/R1",
            variable=self.sr_alert_var,
            fg="#333333",
        ).pack(side="left", padx=(12, 0))

    def _fetch_trend_async(self) -> None:
        if self._trend_refresh_job is not None:
            self.root.after_cancel(self._trend_refresh_job)
            self._trend_refresh_job = None

        self.trend_var.set("กำลังโหลด...")
        if self._trend_label_widget:
            self._trend_label_widget.configure(fg="#888888")

        def _worker() -> None:
            try:
                result = analyze_trend_4h()
                self.event_queue.put(("trend", result))
            except Exception as exc:
                self.event_queue.put(("trend_error", str(exc)))

        threading.Thread(target=_worker, daemon=True).start()
        self._trend_refresh_job = self.root.after(_ms_until_next_hour(), self._fetch_trend_async)

    def _apply_trend_result(self, result: TrendResult) -> None:
        color = TREND_COLORS.get(result.trend, "#888888")
        self.trend_var.set(result.trend)
        if self._trend_label_widget:
            self._trend_label_widget.configure(fg=color)

        self.rsi_var.set(f"{result.rsi:.1f}")

        hist_sign = "+" if result.histogram >= 0 else ""
        self.macd_var.set(f"{result.macd_line:.2f}")
        self.hist_var.set(f"{hist_sign}{result.histogram:.2f}")
        self.trend_updated_var.set(format_now())

        if result.sr and self._sr_frame:
            sr = result.sr
            s1_adj = sr.s1 - 200
            r1_adj = sr.r1 + 300
            self.sr_s1_var.set(f"{s1_adj:,.0f}")
            self.sr_s2_var.set(f"{sr.s2:,.0f}")
            self.sr_r1_var.set(f"{r1_adj:,.0f}")
            self.sr_r2_var.set(f"{sr.r2:,.0f}")
            self._sr_alert_s1 = s1_adj
            self._sr_alert_r1 = r1_adj
            self._sr_alert_s1_fired = False
            self._sr_alert_r1_fired = False
            self.sr_pivot_var.set(f"{sr.pivot:,.0f}")
            if not self._sr_initial_set:
                self.lower_var.set(f"{s1_adj:.0f}")
                self.upper_var.set(f"{r1_adj:.0f}")
                self._sr_initial_set = True
            self._sr_frame.pack(fill="x", before=self._sr_bottom_frame)
            self._highlight_sr_for_trend(result.trend)

        self._update_divergence_display(result.divergence)
        self._append_log(f"[{format_now()}] Trend 4H: {trend_summary(result)}")

    def _highlight_sr_for_trend(self, trend: str) -> None:
        # Uptrend: emphasise support (key level to watch for pullback)
        # Downtrend: emphasise resistance (key level to watch for bounce)
        # Sideways: equal weight — default colours
        if trend == "ขาขึ้น":
            support_fg, resist_fg = "#1a6bbf", "#cc8888"
            s_val_fg, r_val_fg = "#1a6bbf", "#cc8888"
        elif trend == "ขาลง":
            support_fg, resist_fg = "#88aadd", "#bb2222"
            s_val_fg, r_val_fg = "#88aadd", "#bb2222"
        else:
            support_fg, resist_fg = "#1a6bbf", "#bb2222"
            s_val_fg, r_val_fg = "#1a6bbf", "#bb2222"

        if hasattr(self, "_sr_support_label"):
            self._sr_support_label.configure(fg=support_fg)
            self._sr_s1_val.configure(fg=s_val_fg)
            self._sr_s2_val.configure(fg=s_val_fg)
            self._sr_resist_label.configure(fg=resist_fg)
            self._sr_r1_val.configure(fg=r_val_fg)
            self._sr_r2_val.configure(fg=r_val_fg)

    def _update_divergence_display(self, div: DivergenceResult) -> None:
        any_div = div.bullish or div.bearish or div.hidden_bullish or div.hidden_bearish

        if self._div_bull_label:
            self._div_bull_label.configure(
                text=f"Regular Bullish ({div.bull_detail})" if div.bullish else ""
            )
        if self._div_bear_label:
            self._div_bear_label.configure(
                text=f"Regular Bearish ({div.bear_detail})" if div.bearish else ""
            )
        if hasattr(self, "_div_hidden_bull_label"):
            self._div_hidden_bull_label.configure(
                text=f"Hidden Bullish ({div.hidden_bull_detail})" if div.hidden_bullish else ""
            )
        if hasattr(self, "_div_hidden_bear_label"):
            self._div_hidden_bear_label.configure(
                text=f"Hidden Bearish ({div.hidden_bear_detail})" if div.hidden_bearish else ""
            )
        if hasattr(self, "_div_none_label"):
            self._div_none_label.configure(text="" if any_div else "ไม่พบ")

        # Alert only when divergence state changes from False → True
        new_bull = div.bullish and not self._last_div_bullish
        new_bear = div.bearish and not self._last_div_bearish
        new_hidden_bull = div.hidden_bullish and not self._last_div_hidden_bullish
        new_hidden_bear = div.hidden_bearish and not self._last_div_hidden_bearish

        if new_bull:
            msg = f"[{format_now()}] ⚑ Regular Bullish Divergence 4H: {div.bull_detail}"
            self._append_log(msg)
            self._fire_divergence_alert(msg)

        if new_bear:
            msg = f"[{format_now()}] ⚑ Regular Bearish Divergence 4H: {div.bear_detail}"
            self._append_log(msg)
            self._fire_divergence_alert(msg)

        if new_hidden_bull:
            msg = f"[{format_now()}] ⚑ Hidden Bullish Divergence 4H: {div.hidden_bull_detail}"
            self._append_log(msg)
            self._fire_divergence_alert(msg)

        if new_hidden_bear:
            msg = f"[{format_now()}] ⚑ Hidden Bearish Divergence 4H: {div.hidden_bear_detail}"
            self._append_log(msg)
            self._fire_divergence_alert(msg)

        self._last_div_bullish = div.bullish
        self._last_div_bearish = div.bearish
        self._last_div_hidden_bullish = div.hidden_bullish
        self._last_div_hidden_bearish = div.hidden_bearish

    def _fire_divergence_alert(self, message: str) -> None:
        sound_file = self.sound_file_var.get().strip() or None
        if self.sound_var.get():
            play_alert_sound(sound_file)
        if self.monitor.is_line_enabled():
            for target in self.monitor.line_targets:
                ok, info = send_line_messaging_push(
                    self.monitor.line_channel_token, target, message
                )
                if not ok:
                    self._append_log(f"[{format_now()}] LINE divergence alert failed ({target}): {info}")

    def _append_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _parse_float_or_none(self, raw: str) -> float | None:
        value = raw.strip()
        if not value:
            return None
        return float(value)

    def _start(self) -> None:
        try:
            upper = self._parse_float_or_none(self.upper_var.get())
            lower = self._parse_float_or_none(self.lower_var.get())
            cooldown = int(self.cooldown_var.get().strip())
        except ValueError:
            messagebox.showerror("Invalid input", "Please enter valid numbers.")
            return

        if upper is None and lower is None:
            messagebox.showerror("Missing threshold", "Please set Upper and/or Lower threshold.")
            return

        if cooldown < 0:
            messagebox.showerror("Invalid cooldown", "Cooldown must be 0 or greater.")
            return

        sound_file = self.sound_file_var.get().strip() or None
        line_channel_token = self.line_channel_token_var.get().strip()
        line_targets = parse_line_targets(self.line_user_id_var.get())
        line_enabled = False

        # LINE starts disabled by default in UI and can be enabled via the toggle button.

        self.monitor.start(
            upper,
            lower,
            cooldown,
            self.once_var.get(),
            line_enabled,
            line_channel_token,
            line_targets,
            self.sound_var.get(),
            sound_file,
        )
        self._refresh_line_toggle_text()
        self.status_var.set("Running")
        self._append_log(
            f"[{format_now()}] Started monitor: upper={upper}, lower={lower}, "
            f"cooldown={cooldown}, once={self.once_var.get()}, sound={self.sound_var.get()}, "
            f"line_messaging=off, line_targets={len(line_targets)}"
        )

    def _stop(self) -> None:
        self.monitor.stop()
        self._refresh_line_toggle_text()
        self.status_var.set("Stopped")
        self._append_log(f"[{format_now()}] Stopped by user.")

    def _refresh_line_toggle_text(self) -> None:
        if self.monitor.is_line_enabled():
            self.line_toggle_text.set("Disable LINE")
        else:
            self.line_toggle_text.set("Enable LINE")

    def _toggle_line(self) -> None:
        if not (self.monitor.thread and self.monitor.thread.is_alive()):
            self.status_var.set("LINE not running")
            self._append_log(f"[{format_now()}] Start monitor before toggling LINE notifications.")
            return

        if self.monitor.is_line_enabled():
            self.monitor.disable_line_notifications()
            self._refresh_line_toggle_text()
            self.status_var.set("LINE disabled")
            self._append_log(f"[{format_now()}] LINE notifications disabled by user.")
            return

        self.monitor.line_channel_token = self.line_channel_token_var.get().strip()
        self.monitor.line_targets = parse_line_targets(self.line_user_id_var.get())

        ok, info = self.monitor.enable_line_notifications()
        if ok:
            self._refresh_line_toggle_text()
            self.status_var.set("LINE enabled")
            self._append_log(f"[{format_now()}] {info}")
        else:
            self._refresh_line_toggle_text()
            self.status_var.set("LINE config missing")
            self._append_log(f"[{format_now()}] Cannot enable LINE: {info}")

    def _process_events(self) -> None:
        while True:
            try:
                event, payload = self.event_queue.get_nowait()
            except queue.Empty:
                break

            if event == "price":
                self.price_var.set(f"{payload:,.2f}")
                self._check_sr_alert(payload)
            elif event == "alert":
                self.status_var.set("ALERT")
                self._append_log(payload)
            elif event == "error":
                self.status_var.set("Error")
                self._append_log(f"[{format_now()}] {payload}")
            elif event == "status":
                self.status_var.set(str(payload))
                self._append_log(f"[{format_now()}] {payload}")
            elif event == "trend":
                self._apply_trend_result(payload)
            elif event == "trend_error":
                self.trend_var.set("Error")
                self.trend_updated_var.set(format_now())
                self._append_log(f"[{format_now()}] Trend fetch error: {payload}")

        self.root.after(200, self._process_events)

    def _check_sr_alert(self, price: float) -> None:
        if not self.sr_alert_var.get():
            return

        s1 = self._sr_alert_s1
        r1 = self._sr_alert_r1
        tolerance = 50  # trigger within ±50 of the level

        if s1 is not None and not self._sr_alert_s1_fired and abs(price - s1) <= tolerance:
            self._sr_alert_s1_fired = True
            msg = f"[{format_now()}] ALERT S1: ราคาถึงแนวรับแรก {s1:,.0f}  (ราคาปัจจุบัน {price:,.2f})"
            self._append_log(msg)
            self.status_var.set("ALERT S1")
            sound_file = self.sound_file_var.get().strip() or None
            if self.sound_var.get():
                play_alert_sound(sound_file)
            if self.monitor.is_line_enabled():
                for target in self.monitor.line_targets:
                    ok, info = send_line_messaging_push(self.monitor.line_channel_token, target, msg)
                    if not ok:
                        self._append_log(f"[{format_now()}] LINE S1 alert failed ({target}): {info}")

        if r1 is not None and not self._sr_alert_r1_fired and abs(price - r1) <= tolerance:
            self._sr_alert_r1_fired = True
            msg = f"[{format_now()}] ALERT R1: ราคาถึงแนวต้านแรก {r1:,.0f}  (ราคาปัจจุบัน {price:,.2f})"
            self._append_log(msg)
            self.status_var.set("ALERT R1")
            sound_file = self.sound_file_var.get().strip() or None
            if self.sound_var.get():
                play_alert_sound(sound_file)
            if self.monitor.is_line_enabled():
                for target in self.monitor.line_targets:
                    ok, info = send_line_messaging_push(self.monitor.line_channel_token, target, msg)
                    if not ok:
                        self._append_log(f"[{format_now()}] LINE R1 alert failed ({target}): {info}")

    def _on_close(self) -> None:
        if self._trend_refresh_job is not None:
            self.root.after_cancel(self._trend_refresh_job)
        self.monitor.stop()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()

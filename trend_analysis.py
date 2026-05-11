import json
import math
from dataclasses import dataclass, field
from typing import Literal
from urllib import error as urlerror
from urllib import request as urlrequest

TrendLabel = Literal["ขาขึ้น", "ขาลง", "พักตัว"]

TREND_COLORS: dict[str, str] = {
    "ขาขึ้น": "#00aa44",
    "ขาลง": "#cc2222",
    "พักตัว": "#888888",
}


@dataclass
class DivergenceResult:
    bullish: bool = False
    bearish: bool = False
    bull_detail: str = ""
    bear_detail: str = ""
    hidden_bullish: bool = False
    hidden_bearish: bool = False
    hidden_bull_detail: str = ""
    hidden_bear_detail: str = ""


@dataclass
class SupportResistance:
    pivot: float
    r1: float
    r2: float
    s1: float
    s2: float


@dataclass
class TrendResult:
    trend: TrendLabel
    rsi: float
    macd_line: float
    signal_line: float
    histogram: float
    sr: "SupportResistance | None" = None
    divergence: DivergenceResult = field(default_factory=DivergenceResult)


def _fetch_klines(symbol: str, interval: str, limit: int) -> list[list]:
    url = (
        f"https://api.binance.com/api/v3/klines"
        f"?symbol={symbol}&interval={interval}&limit={limit}"
    )
    req = urlrequest.Request(url)
    req.add_header("User-Agent", "btc-alert/1.0")
    with urlrequest.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode())


def fetch_4h_klines(symbol: str = "BTCUSDT", limit: int = 120) -> list[list]:
    return _fetch_klines(symbol, "4h", limit)


def fetch_1h_klines(symbol: str = "BTCUSDT", limit: int = 50) -> list[list]:
    return _fetch_klines(symbol, "1h", limit)


def _ema(values: list[float], period: int) -> list[float]:
    k = 2.0 / (period + 1)
    result = [values[0]]
    for v in values[1:]:
        result.append(v * k + result[-1] * (1 - k))
    return result


def calculate_rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) < period + 1:
        raise ValueError(f"Need at least {period + 1} data points for RSI-{period}")

    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def calculate_macd(
    closes: list[float],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> tuple[float, float, float]:
    if len(closes) < slow + signal:
        raise ValueError(f"Need at least {slow + signal} data points for MACD")

    ema_fast = _ema(closes, fast)
    ema_slow = _ema(closes, slow)
    macd_series = [f - s for f, s in zip(ema_fast, ema_slow)]
    signal_series = _ema(macd_series, signal)

    macd_val = round(macd_series[-1], 2)
    signal_val = round(signal_series[-1], 2)
    histogram = round(macd_val - signal_val, 2)
    return macd_val, signal_val, histogram


def calculate_rsi_series(closes: list[float], period: int = 14) -> list[float]:
    n = len(closes)
    if n < period + 1:
        return [math.nan] * n

    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, n):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))

    def _rsi_val(ag: float, al: float) -> float:
        return 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)

    result: list[float] = [math.nan] * period
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    result.append(_rsi_val(avg_gain, avg_loss))

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        result.append(_rsi_val(avg_gain, avg_loss))

    return result  # length == n


def _swing_lows(values: list[float], window: int = 3) -> list[int]:
    result: list[int] = []
    for i in range(window, len(values) - window):
        if (all(values[i] < values[i - j] for j in range(1, window + 1))
                and all(values[i] < values[i + j] for j in range(1, window + 1))):
            # Deduplicate: skip if too close to the previous swing
            if not result or i - result[-1] > window:
                result.append(i)
    return result


def _swing_highs(values: list[float], window: int = 3) -> list[int]:
    result: list[int] = []
    for i in range(window, len(values) - window):
        if (all(values[i] > values[i - j] for j in range(1, window + 1))
                and all(values[i] > values[i + j] for j in range(1, window + 1))):
            if not result or i - result[-1] > window:
                result.append(i)
    return result


def detect_divergence(
    lows: list[float],
    highs: list[float],
    rsi_series: list[float],
    swing_window: int = 3,
    lookback: int = 50,
    recent_within: int = 15,
) -> DivergenceResult:
    # Exclude the current forming candle (last index) from swing detection
    n = min(lookback, len(lows) - 1)
    lows_w = lows[-n - 1:-1]
    highs_w = highs[-n - 1:-1]
    rsi_w = rsi_series[-n - 1:-1]

    result = DivergenceResult()

    sl = _swing_lows(lows_w, swing_window)
    if len(sl) >= 2:
        i1, i2 = sl[-2], sl[-1]
        if n - i2 <= recent_within:
            r1, r2 = rsi_w[i1], rsi_w[i2]
            if not (math.isnan(r1) or math.isnan(r2)):
                if lows_w[i2] < lows_w[i1] and r2 > r1:
                    result.bullish = True
                    result.bull_detail = (
                        f"Low {lows_w[i1]:,.0f}→{lows_w[i2]:,.0f}  "
                        f"RSI {r1:.1f}→{r2:.1f}"
                    )
                elif lows_w[i2] > lows_w[i1] and r2 < r1:
                    result.hidden_bullish = True
                    result.hidden_bull_detail = (
                        f"Low {lows_w[i1]:,.0f}→{lows_w[i2]:,.0f}  "
                        f"RSI {r1:.1f}→{r2:.1f}"
                    )

    sh = _swing_highs(highs_w, swing_window)
    if len(sh) >= 2:
        i1, i2 = sh[-2], sh[-1]
        if n - i2 <= recent_within:
            r1, r2 = rsi_w[i1], rsi_w[i2]
            if not (math.isnan(r1) or math.isnan(r2)):
                if highs_w[i2] > highs_w[i1] and r2 < r1:
                    result.bearish = True
                    result.bear_detail = (
                        f"High {highs_w[i1]:,.0f}→{highs_w[i2]:,.0f}  "
                        f"RSI {r1:.1f}→{r2:.1f}"
                    )
                elif highs_w[i2] < highs_w[i1] and r2 > r1:
                    result.hidden_bearish = True
                    result.hidden_bear_detail = (
                        f"High {highs_w[i1]:,.0f}→{highs_w[i2]:,.0f}  "
                        f"RSI {r1:.1f}→{r2:.1f}"
                    )

    return result


def calculate_pivot_points(high: float, low: float, close: float) -> SupportResistance:
    pivot = (high + low + close) / 3.0
    r1 = 2.0 * pivot - low
    r2 = pivot + (high - low)
    s1 = 2.0 * pivot - high
    s2 = pivot - (high - low)
    return SupportResistance(
        pivot=round(pivot, 2),
        r1=round(r1, 2),
        r2=round(r2, 2),
        s1=round(s1, 2),
        s2=round(s2, 2),
    )


def _determine_trend(rsi: float, macd_line: float, signal_line: float, histogram: float) -> TrendLabel:
    bullish = rsi > 55 and histogram > 0 and macd_line > signal_line
    bearish = rsi < 45 and histogram < 0 and macd_line < signal_line
    if bullish:
        return "ขาขึ้น"
    if bearish:
        return "ขาลง"
    return "พักตัว"


def analyze_trend_4h(symbol: str = "BTCUSDT") -> TrendResult:
    klines = fetch_4h_klines(symbol)
    closes = [float(k[4]) for k in klines]
    lows = [float(k[3]) for k in klines]
    highs = [float(k[2]) for k in klines]

    rsi_series = calculate_rsi_series(closes)
    rsi = calculate_rsi(closes)
    macd_line, signal_line, histogram = calculate_macd(closes)
    trend = _determine_trend(rsi, macd_line, signal_line, histogram)

    # S1/R1 from 1H pivot, S2/R2 from 4H pivot (last completed candle each)
    klines_1h = fetch_1h_klines(symbol)
    ref_1h = klines_1h[-2]
    sr_1h = calculate_pivot_points(
        high=float(ref_1h[2]),
        low=float(ref_1h[3]),
        close=float(ref_1h[4]),
    )
    ref_4h = klines[-2]
    sr_4h = calculate_pivot_points(
        high=float(ref_4h[2]),
        low=float(ref_4h[3]),
        close=float(ref_4h[4]),
    )
    sr = SupportResistance(
        pivot=sr_4h.pivot,
        s1=sr_1h.s1,
        r1=sr_1h.r1,
        s2=sr_4h.s2,
        r2=sr_4h.r2,
    )

    divergence = detect_divergence(lows, highs, rsi_series)

    return TrendResult(
        trend=trend,
        rsi=rsi,
        macd_line=macd_line,
        signal_line=signal_line,
        histogram=histogram,
        sr=sr,
        divergence=divergence,
    )


def trend_summary(result: TrendResult) -> str:
    sign = "+" if result.histogram >= 0 else ""
    base = (
        f"แนวโน้ม: {result.trend} | "
        f"RSI: {result.rsi:.1f} | "
        f"MACD: {result.macd_line:.2f}  Signal: {result.signal_line:.2f}  "
        f"Hist: {sign}{result.histogram:.2f}"
    )
    if result.sr:
        sr = result.sr
        base += (
            f" | แนวรับ S1={sr.s1:,.2f} S2={sr.s2:,.2f}"
            f"  แนวต้าน R1={sr.r1:,.2f} R2={sr.r2:,.2f}"
            f"  Pivot={sr.pivot:,.2f}"
        )
    div = result.divergence
    if div.bullish:
        base += f" | [Regular Bullish Div] {div.bull_detail}"
    if div.bearish:
        base += f" | [Regular Bearish Div] {div.bear_detail}"
    if div.hidden_bullish:
        base += f" | [Hidden Bullish Div] {div.hidden_bull_detail}"
    if div.hidden_bearish:
        base += f" | [Hidden Bearish Div] {div.hidden_bear_detail}"
    return base

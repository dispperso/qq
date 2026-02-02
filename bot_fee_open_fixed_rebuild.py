#!/usr/bin/env python3
""" MEXC spot bot - bounce/rejection variant. Looks for exhaustion into support/resistance, anticipates mean-reversion waves, keeps trend awareness lightweight, and keeps the heartbeat dashboards + animations intact.

Run:
  python E22_bounce.py                # paper
  python E22_bounce.py --live         # live (needs MEXC_API_KEY / MEXC_SECRET_KEY)
  python E22_bounce.py --palette pastel  # color preset (neon | neon_alt | pastel | mono | classic_terminal | pastel_punch | mono_high_contrast | earth_tones | oceanic)
"""

# ------------------------------------------------------------------------------
# Imports
# ------------------------------------------------------------------------------
import os, sys, time, csv, pickle, signal, argparse, math
from datetime import datetime, timezone, timedelta
from pathlib import Path
from collections import defaultdict, deque

import numpy as np
import pandas as pd
import ccxt
import requests

try:
    from bots.ultimate import phoenix_bot as phoenix
    HAVE_PHOENIX = True
except Exception:
    phoenix = None
    HAVE_PHOENIX = False

# Rich (terminal UI)
from rich.console import Console
from rich.table import Table
from rich.text import Text
from rich.theme import Theme
from rich.panel import Panel
from rich.align import Align
from rich import box
from rich.live import Live

# TA libs
from ta.volatility import AverageTrueRange, BollingerBands
from ta.trend import EMAIndicator, MACD, ADXIndicator
from ta.momentum import RSIIndicator

# ccxt errors
from ccxt.base.errors import AuthenticationError
from ccxt.base.errors import RequestTimeout, DDoSProtection, RateLimitExceeded, ExchangeNotAvailable, NetworkError

# ------------------------------------------------------------------------------
# CLI args (parse first so we can build color theme from preset)
# ------------------------------------------------------------------------------
parser = argparse.ArgumentParser()
parser.add_argument('--live', action='store_true', help='execute real market orders')
parser.add_argument(
    "--palette",
    default=os.getenv("BOT_PALETTE", "classic_terminal"),
    choices=[
        "neon", "neon_alt", "pastel", "mono",
        # include all defined presets to avoid argparse errors with defaults/env:
        "pastel_punch", "mono_high_contrast", "earth_tones", "oceanic", "classic_terminal"
    ],
    help="color preset for text and box borders"
)
parser.add_argument('--phoenix', action='store_true', help='use Phoenix multi-timeframe signals instead of legacy bounce logic')
parser.add_argument('--phoenix-config', default=None, help='Phoenix JSON/YAML config override')
parser.add_argument('--phoenix-cache', default='cache/phoenix_live', help='cache dir for Phoenix candle pulls')
parser.add_argument('--phoenix-lookback', type=int, default=240, help='bars per timeframe fetched for Phoenix signals')
args = parser.parse_args()

# ------------------------------------------------------------------------------
# Color Presets (text styles + panel/border colors)
# ------------------------------------------------------------------------------
PRESETS = {
    "neon": {
        "theme": {
            "good":"bold bright_green","bad":"bold bright_red","warn":"bold yellow",
            "info":"bold cyan","note":"bold magenta","muted":"grey70","title":"bold white",
            "hl":"bold white on dark_cyan","hl2":"bold black on bright_white"
        },
        "box": {
            "snapshot":"bright_yellow","cooldowns":"bright_magenta","trend":"bright_cyan",
            "indicators":"bright_white","proximity":"bright_green","sr":"yellow","equity":"bright_blue",
            "heartbeat":"bright_magenta","longs":"bright_green","shorts":"bright_red",
            "pricewarn":"yellow","error":"red"
        }
    },
    "pastel": {
        "theme": {
            "good":"bold #4ade80","bad":"bold #fb7185","warn":"bold #facc15",
            "info":"bold #60a5fa","note":"bold #a78bfa","muted":"#94a3b8","title":"bold #e5e7eb",
            "hl":"bold #93c5fd","hl2":"bold #fef9c3"
        },
        "box": {
            "snapshot":"#f59e0b","cooldowns":"#a78bfa","trend":"#38bdf8","indicators":"#e5e7eb",
            "proximity":"#34d399","sr":"#facc15","equity":"#60a5fa","heartbeat":"#f472b6",
            "longs":"#22c55e","shorts":"#ef4444","pricewarn":"#fbbf24","error":"#ef4444"
        }
    },
    "mono": {
        "theme": {
            "good":"bold white","bad":"bold white","warn":"bold white","info":"bold white","note":"bold white",
            "muted":"grey62","title":"bold white","hl":"bold black on white","hl2":"bold black on white"
        },
        "box": {
            "snapshot":"white","cooldowns":"white","trend":"white","indicators":"white","proximity":"white",
            "sr":"white","equity":"white","heartbeat":"white","longs":"white","shorts":"white",
            "pricewarn":"white","error":"white"
        }
    },
    # second neon preset renamed to neon_alt (dedup)
    "neon_alt": {
        "theme": {"good":"bold bright_green","bad":"bold bright_red","warn":"bold yellow",
              "info":"bold cyan","note":"bold magenta","muted":"grey70","title":"bold white",
              "hl":"bold bright_white underline","hl2":"bold bright_white italic"},
        "box": {"snapshot":"bright_yellow","cooldowns":"bright_magenta","trend":"bright_cyan",
            "indicators":"bright_white","proximity":"bright_green","sr":"yellow","equity":"bright_blue",
            "heartbeat":"bright_magenta","longs":"bright_green","shorts":"bright_red",
            "pricewarn":"yellow","error":"red"
        }
    },
    "pastel_punch": {
        "theme": {"good":"bold green","bad":"bold red","warn":"bold yellow",
              "info":"bold bright_cyan","note":"bold bright_magenta","muted":"grey58","title":"bold white",
              "hl":"bold white italic","hl2":"bold white"},
        "box": {"snapshot":"yellow","cooldowns":"bright_magenta","trend":"bright_cyan",
            "indicators":"white","proximity":"bright_green","sr":"yellow","equity":"bright_blue",
            "heartbeat":"bright_magenta","longs":"bright_green","shorts":"red",
            "pricewarn":"yellow","error":"red"
        }
    },
    "mono_high_contrast": {
        "theme": {"good":"bold white","bad":"bold white","warn":"bold white",
              "info":"bold white","note":"bold white italic","muted":"grey50","title":"bold white underline",
              "hl":"bold white","hl2":"bold white dim"},
        "box": {"snapshot":"white","cooldowns":"white","trend":"white",
            "indicators":"white","proximity":"white","sr":"white","equity":"white",
            "heartbeat":"white","longs":"white","shorts":"white",
            "pricewarn":"white","error":"white"
        },
    },
    "earth_tones": {
        "theme": {"good":"bold green","bad":"bold red","warn":"bold yellow",
              "info":"bold white","note":"bold white","muted":"grey46","title":"bold white",
              "hl":"bold white underline","hl2":"bold white italic"},
        "box": {"snapshot":"yellow","cooldowns":"white","trend":"white",
            "indicators":"white","proximity":"green","sr":"yellow","equity":"blue",
            "heartbeat":"white","longs":"green","shorts":"red",
            "pricewarn":"yellow","error":"red"}
        },
     "oceanic": {
        "theme": {"good":"bold bright_green","bad":"blue","warn":"bold cyan",
              "info":"bold bright_blue","note":"bold cyan","muted":"grey60","title":"bold white",
              "hl":"bold white underline","hl2":"bold white"},
        "box": {"snapshot":"bright_blue","cooldowns":"cyan","trend":"bright_cyan",
            "indicators":"white","proximity":"bright_green","sr":"blue","equity":"bright_blue",
            "heartbeat":"cyan","longs":"bright_green","shorts":"blue",
            "pricewarn":"bright_cyan","error":"blue"}
        },
     "classic_terminal": {
        "theme": {"good":"bold green","bad":"bold red","warn":"bold yellow",
              "info":"bold cyan","note":"bold magenta","muted":"grey62","title":"bold white",
              "hl":"bold white underline","hl2":"bold white"},
        "box": {"snapshot":"yellow","cooldowns":"magenta","trend":"cyan",
            "indicators":"white","proximity":"green","sr":"yellow","equity":"blue",
            "heartbeat":"magenta","longs":"green","shorts":"red",
            "pricewarn":"yellow","error":"red"
        }
      }
}

# Apply palette
_pal = PRESETS.get(args.palette, PRESETS["pastel"])

# Rich console with theme
theme = Theme(_pal["theme"])
console = Console(theme=theme)

# Panel/border color map
BOX = dict(_pal["box"])

console.print(f"[info]ℹ️ ARGS[/info]: live={args.live}  palette=[hl]{args.palette}[/hl]")

# ------------------------------------------------------------------------------
# Animations (settings)
# ------------------------------------------------------------------------------
ANIM_ENABLED = True
ANIM_MS      = 6500     # total duration in ms
ANIM_FPS     = 28       # frames per second
ANIM_WIDTH   = 36       # pulse bar width

# ------------------------------------------------------------------------------
# Telegram
# ------------------------------------------------------------------------------
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID        = os.getenv("TELEGRAM_CHAT_ID")
def telegram_enabled(): return bool(TELEGRAM_TOKEN and CHAT_ID)

# ------------------------------------------------------------------------------
# Strategy / runtime config
# ------------------------------------------------------------------------------
# Symbols
SYMBOLS      = ['DOGE/USDT', 'SOL/USDT' , "LINK/USDT"]   # symbol1, symbol2 (used for alloc % reporting)
ENTRY_TF     = '5m'
POLL_S       = 30
NEAR_POLL_S  = 5
NEAR_PCT     = 0.0015

RISK_PER_TRADE = 0.008
ATR_PERIOD     = 14
SL_ATR_MULT    = 3.20
TP_ATR_MULT    = 4.80

# Partial take-profit tuning
PARTIAL_EXIT_ENABLED   = True
PARTIAL_EXIT_SIZE      = 0.60   # portion of position trimmed
PARTIAL_EXIT_RATIO     = 0.45   # % of distance from entry->TP to trigger partial
PARTIAL_EXIT_LOCK_SL   = True   # push SL to (at least) entry once partial hits

# Side-aware risk tuning (reduces long exposure in aggressive downtrends)
RISK_LONG_SCALE_COUNTER = 0.60
RISK_LONG_SCALE_ALIGN   = 1.05

# -- Trailing Stop (core) ------------------------------------------------------
TRAILING_ENABLED        = True       # master toggle
TRAIL_MODE              = 'percent'      # 'atr' | 'percent' (typo fixed)
TRAIL_ATR_MULT          = 2.2       # distance = ATR * multiplier
TRAIL_PCT               = 0.01      # 0.5% if TRAIL_MODE='percent'
TRAIL_BE_ENABLE         = True       # move SL to (near) breakeven after some profit
TRAIL_BE_ATR_MULT       = 1.35       # when unrealized = 0.5 * ATR
TRAIL_BE_OFFSET_ATR     = 0.12       # place SL at entry +/- (0.12 * ATR) for a cushion
TRAIL_ATR_MULT_TIGHT     = 1.45
TRAIL_ATR_MULT_PARTIAL   = 1.05
TRAIL_ATR_MULT_MIN       = 0.85
TRAIL_TIGHTEN_TRIGGER_ATR = 1.60

# NEW: make trailing update independent of exits
CALL_TICK_TRAILING      = True       # call update_trailing() each loop per symbol
# If you want the old R-based trailing inside exits, flip this to True (default False to avoid double-trailing)
TRAIL_R_IN_EXIT_ENABLED = False

# Bounce-Reversal (SELL?BUY on oversold uptick)
BOUNCE_ENABLE           = True
BOUNCE_RSI_TH           = 32.0
BOUNCE_MIN_RSI_DELTA    = 0.2
BOUNCE_CONFIRM_MIN      = 2
BOUNCE_SL_ATR_MULT      = 3.00
BOUNCE_TP_ATR_MULT      = 4.00
BOUNCE_MIN_ADX          = 10
BOUNCE_SKIP_TREND_GATE  = False

REJECTION_SL_ATR_MULT   = 1.55
REJECTION_TP_ATR_MULT   = 2.20
BOUNCE_TRIGGER_SCORE    = 1.20
BOUNCE_SCORE_RANGE      = 4.0
BOUNCE_BB_LONG_THRESHOLD   = 0.32
BOUNCE_BB_SHORT_THRESHOLD  = 0.68
BOUNCE_RSI_LONG_MAX     = 38.0
BOUNCE_RSI_SHORT_MIN    = 62.0
BOUNCE_RSI_SLOPE_MIN    = 0.40
BOUNCE_EMA_BIAS_SCALE   = 0.50
BOUNCE_MOMENTUM_SCALE   = 0.40
BOUNCE_SR_MAX_ATR       = 0.85
REJECTION_SR_MAX_ATR    = 0.85
BOUNCE_TREND_VETO       = 0.85
REJECTION_TREND_VETO    = 0.85
MAX_OPEN    = 3
PER_SYMBOL  = 1
PAUSE_MINS  = 10
FEE_RATE    = 0.0005

BUY_FUNDS_BUFFER  = 0.90  # buy with <= 90% of free USDT (we also cap to 1/3 of that below)
SELL_FUNDS_BUFFER = 0.90  # sell <= 90% of free asset (we also cap to 1/3 of that below)

# Bounce counter-trend guard (data-driven from recent trade log review)
BOUNCE_COUNTERTREND_GUARD = True
BOUNCE_CT_PREMIUM_TM      = 0.55   # soften sizing when |trend_metric| beyond this
BOUNCE_CT_VETO_TM         = 0.85   # outright veto if |trend_metric| beyond this and confluence weak
BOUNCE_CT_MIN_INTENSITY   = 0.55   # require bounce score >= ~5.5/10 when acting vs trend
BOUNCE_CT_MAX_SR_ATR      = 0.90   # need SR within this ATR distance to justify fade
BOUNCE_CT_RISK_SCALE      = 0.75   # reduce risk on counter-trend bounces that pass checks


# Performance guard tuning (keeps bleeding symbols/days throttled)
PERF_WINDOW_TRADES      = 120
PERF_SYMBOL_SOFT        = 18.0
PERF_SYMBOL_HARD        = 35.0
PERF_SYMBOL_BONUS       = 12.0
PERF_MIN_RISK_SCALE     = 0.40
PERF_MAX_RISK_SCALE     = 1.35
DAILY_LOSS_LIMIT        = 30.0
DAILY_HALT_MINUTES      = 45
DAILY_HALT_RESET_HOURS  = 6
# Portfolio display targets
TARGET_ALLOC = {'USDT': 0.50, 'ASSET1': 0.25, 'ASSET2': 0.25}

# Rebalancer
REBALANCE_ENABLED         = True
REBALANCE_DEVIATION       = 0.05
REBALANCE_MIN_ORDER_USD   = 5.00
REBALANCE_USE_BUFFERS     = True
REBALANCE_ONLY_WHEN_FLAT  = True

# Trend / RSI thresholds
TREND_TF = '30m'
TREND_UPDATES_PER_BAR = 2

RSI_LONG_EXIT_LEVEL  = 33
RSI_SHORT_EXIT_LEVEL = 65
RSI_OB = 72
RSI_OS = 28

# --- Symmetry experiment flags (toggle without refactor) ---
SYM_THRESHOLDS = True   # if True: mirror BUY thresholds from SELL to balance triggers
SIZE_PARITY_PAPER = True  # if True: make BUY sizing in paper mode match SELL (target_size cap)
# 1-10 base thresholds
BUY_TH_BASE  = 7.8
SELL_TH_BASE = 2.5
BUY_TH_CT    = 9.2
SELL_TH_CT   = 1.3
# (optional) symmetry experiment: mirror BUY thresholds around mid=5 on 0–10 scale
if SYM_THRESHOLDS:
    try:
        BUY_TH_BASE = max(0.0, min(10.0, 10.0 - SELL_TH_BASE))
        BUY_TH_CT   = max(0.0, min(10.0, 10.0 - SELL_TH_CT))
    except NameError:
        pass  # keep existing if constants not in scope

TM_VETO_STRONG = 0.70
TM_PREMIUM_LO  = 0.40

# Scoring / proximity tuning
TH_MULTIPLIER = 1.0
TH_WINDOW     = 500
MIN_SIGMA_FALLBACK = 1e-6
EMA_CROSS_PROX_TH  = 0.2   # % gap for "100%" EMAx proximity
SCORE_TANH_SCALE   = 0.65  # softens saturation when |total| is large
SCORE_MIN          = 0.5
SCORE_MAX          = 9.5

# CSV / state
SIGNAL_FILE       = "la5.csv"
SIGNAL_FILE_PLUS  = "las5.csv"
TRADES_FILE       = "last5.csv"   # trades ledger (canonical on boot)
SESSION_FILE      = "l5.pkl"

INITIAL_EQUITY = 2000
BOOTSTRAP_BARS = max(TH_WINDOW + 50, 600)

RECONCILE_EVERY_N_LOOPS = 20

# Network resiliency
MEXC_ALT_HOST = os.getenv("MEXC_ALT_HOST", "www.mexc.com")
_mexc_host_swapped = False
_last_price, _last_price_ts = {}, {}
STALE_PRICE_TTL = 120
USE_STALE_PRICE_FOR_DISPLAY = True

# Toggles
ENABLE_BUY  = True
ENABLE_SELL = True

# Structure params
SFP_LOOKBACK_BARS   = 80
SFP_WICK_ATR_MULT   = 0.6
SFP_BLOCK_BARS      = 5

# Wider S/R "no-trade" cushion
SR_NO_TRADE_ATR     = 0.40

DONCHIAN_N          = 20
DONCHIAN_K_ATR      = 0.30
RETEST_TOL_ATR      = 0.10
RETEST_EXPIRE_BARS  = 5

ADX_TREND_MIN       = 20
BB_WIDTH_EXPAND_MIN = 0.0

# Dynamic RSI reversal
DYN_RSI_ENABLED     = True
RSI_OB_BASE         = 70.0
RSI_OS_BASE         = 30.0
RSI_OB_RANGE        = 60.0
RSI_OS_RANGE        = 40.0
RSI_OB_STRONG_MAX   = 85.0
RSI_OS_STRONG_MIN   = 15.0
RSI_EMA_PERIOD      = 5
RSI_REV_NEAR_SR_ATR = 0.60
RSI_REV_TM_VETO     = 0.70

# RSI directional cooldown
RSI_COOLDOWN_MODE = 'time'        # 'off' | 'time' | 'directional'
RSI_COOLDOWN_MINS_BUY  = 15
RSI_COOLDOWN_MINS_SELL = 15
RSI_COOLDOWN_RELEASE_NEUTRAL = True
BOUNCE_BYPASS_COOLDOWN = False

# Post-impulse cool-off
IMP_LOOKBACK_BARS = 12
IMP_RANGE_ATR     = 3.0
IMP_VOL_Z         = 2.5

# RSI state gate window
RSI_CROSS_BARS    = 8

# 🛡️ Opposite-side hedging guard (new)
NO_HEDGE = True

# NEW: Sanity cap per-trade notional (item 5)
MAX_NOTIONAL_PER_TRADE = 0.10  # max fraction of equity per trade (notional)

# Globals / counters
first_run = True
counts    = {'BUY':0, 'SELL':0, 'NEUTRAL':0}
total_pnl = 0.0
total_fees = 0.0
long_wins = long_losses = 0
short_wins = short_losses = 0
loop_count = 0

# Per-symbol structure state
sfp_block      = {}   # sym -> {'side':..., 'bars_left':int, 'level':float}
pending_retest = {}   # sym -> {'dir':..., 'level':float, 'bars_left':int}

# Live snapshot (set during reconciliation)
live_snapshot = {
    'equity': None,
    'usdt': {'free': None, 'total': None, 'value': None, 'pct': None},
    'assets': {},   # {'DOGE': {...}, ...}
    'target': {}    # {'USDT_value':..., 'DOGE_qty':..., 'SOL_qty':...}
}

# Ensure CSV headers exist for file
for file, header in [
    (SIGNAL_FILE,      ['timestamp','symbol','signal','score_norm','score_sum','price']),
    (SIGNAL_FILE_PLUS, ['timestamp','symbol','signal','acted','score_norm','score_sum','price','trend_mode','trend_metric','phase','cooldown','bounce_intensity','block_reason','counter_trend']),
    (TRADES_FILE,      ['timestamp','symbol','action','entry','exit','sl','tp','amount','pnl_usd','pnl_pct','fee_usd'])
]:
    try:
        with open(file, 'x', newline='') as f:
            csv.writer(f).writerow(header)
    except FileExistsError:
        pass

# ------------------------------------------------------------------------------
# LIVE / API init (resilient)
# ------------------------------------------------------------------------------
api_key = os.getenv("MEXC_API_KEY")
secret  = os.getenv("MEXC_SECRET_KEY")

public_exchange = ccxt.mexc({'enableRateLimit': True})
public_exchange.load_markets()

def _clone_public_markets_to(target, source):
    target.markets = source.markets
    target.markets_by_id = source.markets_by_id
    target.currencies = source.currencies

def mk_live_exchange():
    ex = ccxt.mexc({
        'apiKey': api_key,
        'secret': secret,
        'enableRateLimit': True,
        'options': {
            'defaultType': 'spot',
            'adjustForTimeDifference': True,
            'recvWindow': 20000,
        },
    })
    try:
        ex.has['fetchCurrencies'] = False
    except Exception:
        pass
    try:
        ex.load_time_difference()
    except Exception:
        pass
    try:
        ex.load_markets(reload=True)
        console.print("[good]MEXC live client ready.[/good]")
        return ex
    except AuthenticationError as e:
        console.print(f"[bad]MEXC authentication failed: {e}[/bad]")
        console.print(
            "[warn]Continuing in PAPER while you fix keys.\n"
            "Checklist:\n"
            " * Regenerate key/secret (no spaces/newlines).\n"
            " * Enable Spot READ + TRADE; check IP whitelist.\n"
            " * Sync Windows clock.\n"
            " * Keys must match api.mexc.com region.\n[/warn]"
        )
        return None
    except Exception as e:
        console.print(f"[warn]Live markets load failed ({e}). Using PUBLIC markets inside live client.[/warn]")
        try:
            _clone_public_markets_to(ex, public_exchange)
            console.print("[good]MEXC live client (public-only) ready.[/good]")
            return ex
        except Exception as ee:
            console.print(f"[bad]Live fallback failed: {ee}[/bad]")
            return None

live_exchange = None
if args.live:
    if not api_key or not secret:
        console.print("[bad]LIVE requested but MEXC_API_KEY / MEXC_SECRET_KEY are missing.[/bad]")
        console.print("[warn]Continuing in PAPER mode.[/warn]")
        args.live = False
    else:
        live_exchange = mk_live_exchange()
        if live_exchange is None:
            args.live = False  # fall back to paper if live init failed

# ------------------------------------------------------------------------------
# Resilient networking helpers (DNS swap, retries)
# ------------------------------------------------------------------------------
def _maybe_swap_mexc_host_on_dns(e) -> bool:
    """If api.mexc.com DNS fails, swap to MEXC_ALT_HOST once."""
    global _mexc_host_swapped
    msg = str(e).lower()
    if _mexc_host_swapped:
        return False
    if "getaddrinfo failed" in msg or "name resolution" in msg or "failed to resolve" in msg:
        try:
            public_exchange.hostname = MEXC_ALT_HOST
            if live_exchange:
                live_exchange.hostname = MEXC_ALT_HOST
            _mexc_host_swapped = True
            console.print(f"[warn]DNS issue on api.mexc.com ? swapped to {MEXC_ALT_HOST}[/warn]")
            return True
        except Exception as ee:
            console.print(f"[bad]Hostname swap failed: {ee}[/bad]")
    return False

def safe_fetch_ohlcv(sym, timeframe='15m', limit=100, retries=4, backoff=1.0):
    for i in range(1, retries + 1):
        try:
            return public_exchange.fetch_ohlcv(sym, timeframe=timeframe, limit=limit)
        except (RequestTimeout, DDoSProtection, RateLimitExceeded, ExchangeNotAvailable, NetworkError) as e:
            if _maybe_swap_mexc_host_on_dns(e):
                 continue
            if i < retries:
                time.sleep(backoff); backoff *= 2; continue
            raise
        except Exception as e:
            if i < retries:
                time.sleep(backoff); backoff *= 2; continue
            raise

def safe_fetch_price(sym, retries=4, backoff=0.5):
    for i in range(1, retries + 1):
        try:
            t = public_exchange.fetch_ticker(sym)
            px = t.get('last') or t.get('close') or t.get('bid') or t.get('ask')
            if px:
                pxf = float(px)
                _last_price[sym] = pxf
                _last_price_ts[sym] = time.time()
                return pxf
        except (RequestTimeout, DDoSProtection, RateLimitExceeded, ExchangeNotAvailable, NetworkError) as e:
            if _maybe_swap_mexc_host_on_dns(e):
                 continue
            if i < retries:
                time.sleep(backoff); backoff *= 2; continue
            console.print(f"[warn]Price fetch failed for {sym}: {e}[/warn]"); break
        except Exception as e:
            if i < retries:
                time.sleep(backoff); backoff *= 2; continue
            console.print(f"[warn]Price fetch failed for {sym}: {e}[/warn]"); break
    return None

def safe_fetch_prices(symbols):
    try:
        ds = public_exchange.fetch_tickers(symbols)
        out = {}
        for s in symbols:
            t = ds.get(s, {})
            px = t.get('last') or t.get('close') or t.get('bid') or t.get('ask')
            if px is not None:
                pxf = float(px)
                out[s] = pxf
                _last_price[s] = pxf
                _last_price_ts[s] = time.time()
        if len(out) == len(symbols):
             return out
    except Exception as e:
        _maybe_swap_mexc_host_on_dns(e)
    # fallback per-symbol
    out = {}
    for s in symbols:
        try:
            out[s] = safe_fetch_price(s)
        except Exception as e:
            console.print(f"[warn]Per-symbol price failed for {s}: {e}[/warn]")
            out[s] = None
    return out

def fetch_ohlcv(sym, timeframe='15m', limit=100):
    bars = public_exchange.fetch_ohlcv(sym, timeframe=timeframe, limit=limit)
    df = pd.DataFrame(bars, columns=['timestamp','open','high','low','close','volume'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    return df

# ------------------------------------------------------------------------------
# Trade management (caps & cooldowns), execution (paper/live)
# ------------------------------------------------------------------------------
class SignalManager:
    def __init__(self, max_open, per_symbol, pause_mins):
        self.max_open = max_open; self.per_symbol = per_symbol
        self.open_trades = {}; self.last_open_at = {}; self.last_close_at = {}
        self.pause_delta = timedelta(minutes=pause_mins)
        self.total_opened = 0

    def can_open(self, sym):
        total = sum(self.open_trades.values())
        count = self.open_trades.get(sym, 0)
        now   = datetime.now(timezone.utc)
        lo = self.last_open_at.get(sym); lc = self.last_close_at.get(sym)
        if total >= self.max_open or count >= self.per_symbol: return False
        if lo and now - lo < self.pause_delta: return False
        if lc and now - lc < self.pause_delta: return False
        return True

    def cannot_open_reason(self, sym):
        total = sum(self.open_trades.values())
        count = self.open_trades.get(sym, 0)
        now   = datetime.now(timezone.utc)
        lo = self.last_open_at.get(sym); lc = self.last_close_at.get(sym)
        if total >= self.max_open: return "max-open cap"
        if count >= self.per_symbol: return "per-symbol cap"
        if lo and now - lo < self.pause_delta: return "post-open pause"
        if lc and now - lc < self.pause_delta: return "post-close pause"
        return None

    def record_open(self, sym):
        self.open_trades[sym] = self.open_trades.get(sym, 0) + 1
        self.last_open_at[sym] = datetime.now(timezone.utc)
        self.total_opened += 1

    def record_close(self, sym):
        if self.open_trades.get(sym, 0) > 0: self.open_trades[sym] -= 1
        self.last_close_at[sym] = datetime.now(timezone.utc)

manager = SignalManager(MAX_OPEN, PER_SYMBOL, PAUSE_MINS)


class PerformanceRegulator:
    def __init__(self, window=PERF_WINDOW_TRADES):
        self.window = window
        self.symbol_perf = defaultdict(lambda: deque(maxlen=self.window))
        self.daily_pnl = defaultdict(float)
        self.daily_halt_until = None
        self.daily_reason = None

    def _key(self, symbol: str, side: str) -> tuple[str, str]:
        return (symbol, (side or 'BUY').upper())

    def record(self, symbol: str, side: str, action: str, pnl: float, ts: datetime):
        if not action or 'PARTIAL' in action:
            return
        if action.startswith('EXIT'):
            dq = self.symbol_perf[self._key(symbol, side)]
            dq.append(float(pnl))
        day = ts.date()
        self.daily_pnl[day] += float(pnl)
        self._update_daily_state(ts)

    def _update_daily_state(self, ts: datetime):
        if self.daily_pnl[ts.date()] <= -DAILY_LOSS_LIMIT:
            halt_until = ts + timedelta(minutes=DAILY_HALT_MINUTES)
            self.daily_halt_until = halt_until
            loss = self.daily_pnl[ts.date()]
            self.daily_reason = (
                f"daily loss guard active ({loss:.2f} USD, pause until {halt_until.isoformat()})"
            )
        cutoff = ts - timedelta(hours=DAILY_HALT_RESET_HOURS)
        stale = [day for day in self.daily_pnl if datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc) < cutoff]
        for day in stale:
            self.daily_pnl.pop(day, None)
        if self.daily_halt_until and ts >= self.daily_halt_until:
            self.daily_halt_until = None
            self.daily_reason = None

    def daily_block_reason(self) -> str | None:
        if self.daily_halt_until and self.daily_reason:
            if datetime.now(timezone.utc) < self.daily_halt_until:
                return self.daily_reason
            self.daily_halt_until = None
            self.daily_reason = None
        return None

    def block_reason(self, symbol: str, side: str) -> str | None:
        daily = self.daily_block_reason()
        if daily:
            return daily
        dq = self.symbol_perf.get(self._key(symbol, side))
        if not dq:
            return None
        net = sum(dq)
        if net <= -PERF_SYMBOL_HARD:
            return f"{symbol} {side} halted: -${net:.2f} last {len(dq)} exits"
        return None

    def risk_multiplier(self, symbol: str, side: str) -> float:
        dq = self.symbol_perf.get(self._key(symbol, side))
        if not dq:
            return 1.0
        net = sum(dq)
        scale = 1.0
        if net <= -PERF_SYMBOL_SOFT:
            depth = min(PERF_SYMBOL_HARD, abs(net))
            span = max(1e-6, (PERF_SYMBOL_HARD - PERF_SYMBOL_SOFT))
            scale -= (depth - PERF_SYMBOL_SOFT) / span
            scale = max(PERF_MIN_RISK_SCALE, scale)
        elif net >= PERF_SYMBOL_BONUS:
            boost = min((net / PERF_SYMBOL_BONUS) * 0.15, PERF_MAX_RISK_SCALE - 1.0)
            scale = min(PERF_MAX_RISK_SCALE, 1.0 + boost)
        return float(scale)

    def bootstrap_from_trades(self, trades_path: str, limit: int = 500):
        path = Path(trades_path)
        if not path.exists():
            return
        try:
            with path.open('r', newline='') as f:
                rows = list(csv.DictReader(f))
        except Exception:
            return
        for row in rows[-limit:]:
            action = (row.get('action') or '')
            if not action.startswith('EXIT') or 'PARTIAL' in action:
                continue
            symbol = row.get('symbol', '')
            pnl = float(row.get('pnl_usd') or 0.0)
            try:
                ts = datetime.fromisoformat(row.get('timestamp'))
            except Exception:
                ts = datetime.now(timezone.utc)
            side = 'SELL' if ('SHORT' in action or 'SELL' in action) else 'BUY'
            self.record(symbol, side, action, pnl, ts)

perf_guard = PerformanceRegulator()


def market_info(sym):
    m = public_exchange.market(sym)
    precision = m.get('precision', {}) or {}
    limits    = m.get('limits', {}) or {}
    min_amt   = (limits.get('amount', {}) or {}).get('min', 0) or 0
    min_cost  = (limits.get('cost', {})  or {}).get('min', 0) or 0
    return precision, min_amt, min_cost

def round_amount(sym, amt):
    try: return float(public_exchange.amount_to_precision(sym, amt))
    except Exception: return float(f"{amt:.8f}")

def round_price(sym, px):
    try: return float(public_exchange.price_to_precision(sym, px))
    except Exception: return float(f"{px:.8f}")

def size_ok(amt, price, min_amt, min_cost):
    if min_amt and amt < min_amt: return False
    if min_cost and (amt * price) < min_cost: return False
    return True

def compute_partial_tp(sym: str, entry: float, tp: float | None) -> float | None:
    if (not PARTIAL_EXIT_ENABLED) or PARTIAL_EXIT_RATIO <= 0 or tp is None:
        return None
    target = entry + (tp - entry) * PARTIAL_EXIT_RATIO
    return round_price(sym, target)

# -- preflight validation (item 4)
def preflight_validate_symbols(symbols: list[str]) -> None:
    ok = True
    try:
        public_exchange.load_markets()
    except Exception as e:
        console.print(f"[bad]Failed to load markets: {e}[/bad]")
        return
    for sym in symbols:
        try:
            m = public_exchange.market(sym)
        except Exception:
            console.print(f"[bad]Unknown symbol on exchange: {sym}[/bad]")
            ok = False
            continue
        precision = m.get('precision', {}) or {}
        limits    = m.get('limits', {}) or {}
        min_amt   = (limits.get('amount', {}) or {}).get('min', 0) or 0
        min_cost  = (limits.get('cost',  {}) or {}).get('min', 0) or 0
        # probe a tiny order against size_ok
        px = safe_fetch_price(sym) or (m.get('info', {}) or {}).get('last', 0) or 0
        amt_probe = 1.0 if min_amt == 0 else min_amt
        if px and not size_ok(amt_probe, px, min_amt, min_cost):
            console.print(f"[warn]{sym} fails min filters at current price (min_amt={min_amt}, min_cost={min_cost})[/warn]")
        console.print(f"[info]{sym} ? market loaded | min_amt={min_amt}, min_cost={min_cost}, precision={precision}[/info]")
    if not ok:
        console.print("[bad]Preflight found missing symbols. Fix SYMBOLS before running live.[/bad]")

class PaperWallet:
    def __init__(self, starting_usdt: float):
        self.usdt = float(starting_usdt)
        self.asset = defaultdict(float)

class OrderExecutor:
    def __init__(self, api, live, equity):
        self.api = api
        self.live = live
        self.equity = equity
        self.positions = {}  # longs per symbol
        self.sells = {}      # shorts per symbol
        self.paper = PaperWallet(starting_usdt=equity) if not live else None

    # --- helpers (new) ---
    def has_open_side(self, sym: str, side: str) -> bool:
        if side == 'BUY':
            return bool(self.positions.get(sym))
        else:
            return bool(self.sells.get(sym))

    def has_any(self, sym: str) -> bool:
        return bool(self.positions.get(sym)) or bool(self.sells.get(sym))
    # ----------------------
    def _funds_for_buy(self):
        if self.live:
            try:
                bal = self.api.fetch_balance()
                return float(((bal.get('USDT') or {}).get('free') or 0.0))
            except Exception:
                return 0.0
        else:
            return self.paper.usdt

    # PATCH: Enforce NO_HEDGE; Spot short guard; notional sanity cap; fee logging
    def buy(self, sym, atr, price, sl_mult=SL_ATR_MULT, tp_mult=TP_ATR_MULT, note=None, risk_mult: float = 1.0):
        # --- hedge guard: don't open long if short side is open
        if NO_HEDGE and self.has_open_side(sym, 'SELL'):
            console.print(f"[warn]BUY blocked: NO_HEDGE active and a SHORT is open on {sym}[/warn]")
            return

        precision, min_amt, min_cost = market_info(sym)
        per_trade_risk = RISK_PER_TRADE * max(0.25, min(1.75, risk_mult))
        target_size = (self.equity * per_trade_risk) / max(sl_mult * atr, 1e-12)

        # --- SIZING (parity with SELL in paper mode when flag is on) ---
        usdt_bal = self._funds_for_buy()
        if SIZE_PARITY_PAPER and not self.live:
            max_size_by_funds = target_size  # parity with SELL paper path
        else:
            max_size_by_funds = (usdt_bal * BUY_FUNDS_BUFFER) / max(price, 1e-12) / 3
        size = round_amount(sym, max(0.0, min(target_size, max_size_by_funds)))

        # notional sanity cap
        max_by_notional = (self.equity * MAX_NOTIONAL_PER_TRADE) / max(price, 1e-12)
        size = round_amount(sym, min(size, max_by_notional))

        if size * price < 1.0:
            console.print(f"[warn]BUY skipped {sym}: under $1 after caps[/warn]"); return

        sl = round_price(sym, price - sl_mult * atr)
        tp = round_price(sym, price + tp_mult * atr)
        volume = size * price
        if volume < 1.0 or not size_ok(size, price, min_amt, min_cost):
            console.print(f"[warn]BUY skipped {sym}: size/volume below min[/warn]"); return

        if self.live:
            try:
                self.api.create_market_buy_order(sym, size)
            except Exception as e:
                console.print(f"[bad]BUY {sym} failed: {e}[/bad]"); return
        else:
            # paper: debit USDT, credit asset
            cost = size * price
            if cost > self.paper.usdt:
                size = round_amount(sym, max(0.0, self.paper.usdt / max(price, 1e-12)))
                cost = size * price
            self.paper.usdt -= cost
            base = sym.split('/')[0]
            self.paper.asset[base] += size


        # position state (keep original structure for compatibility)
        partial_tp = compute_partial_tp(sym, price, tp)
        pos = {
            'entry': float(price), 'amount': float(size),
            'sl': float(sl), 'tp': float(tp),
            'sl_pct': (sl - price) / price * 100.0,
            'tp_pct': (tp - price) / price * 100.0,
            'atr': float(atr),
            'trail_best': float(price),
            'partial_tp': partial_tp,
            'partial_taken': False,
        }
        self.positions.setdefault(sym, []).append(pos)
        manager.record_open(sym)
        console.print(
            f"[good]BUY {sym} @ {price:.6f} SL={sl:.6f} TP={tp:.6f} Amt={size:.6f}[/good]"
            + (f" [note]{note}[/note]" if note else "")
        )

        # Log + animation (with fee override available)
        try:
            fee_usd = estimate_taker_fee_usd(sym, size, price)
        except NameError:
            fee_usd = None
        log_trade(sym, 'OPEN', price, None, sl, tp, size, 0.0, side='BUY', fee_override=fee_usd)
        try:
            anim_trade_open(sym, "BUY", price, size)
        except Exception:
            pass  # animation is best-effort

    def sell(self, sym, atr, price, sl_mult=SL_ATR_MULT, tp_mult=TP_ATR_MULT, note=None, risk_mult: float = 1.0):
        # --- hedge guard: don't open short if long side is open
        if NO_HEDGE and self.has_open_side(sym, 'BUY'):
            console.print(f"[warn]SELL blocked: NO_HEDGE active and a LONG is open on {sym}[/warn]")
            return

        precision, min_amt, min_cost = market_info(sym)
        per_trade_risk = RISK_PER_TRADE * max(0.25, min(1.75, risk_mult))
        target_size = (self.equity * per_trade_risk) / max(sl_mult * atr, 1e-12)

        # --- spot constraint: cannot open a real short on live spot without inventory
        if self.live:
            try:
                bal = self.api.fetch_balance()
                base = sym.split('/')[0]
                base_free = float(((bal.get(base) or {}).get('free') or 0.0))
            except Exception:
                base_free = 0.0
            if base_free <= 0:
                console.print(f"[warn]SELL skipped {sym}: live spot has no {base} inventory (no margin short supported)[/warn]")
                return
            max_size_by_funds = base_free * SELL_FUNDS_BUFFER / 3
        else:
            max_size_by_funds = target_size

        size = round_amount(sym, max(0.0, min(target_size, max_size_by_funds)))

        # notional sanity cap
        max_by_notional = (self.equity * MAX_NOTIONAL_PER_TRADE) / max(price, 1e-12)
        size = round_amount(sym, min(size, max_by_notional))
        if size * price < 1.0:
            console.print(f"[warn]SELL skipped {sym}: under $1 after caps[/warn]"); return

        sl = round_price(sym, price + sl_mult * atr)
        tp = round_price(sym, price - tp_mult * atr)
        volume = size * price
        if volume < 1.0 or not size_ok(size, price, min_amt, min_cost):
            console.print(f"[warn]SELL skipped {sym}: size/volume below min[/warn]"); return

        if self.live:
            try:
                self.api.create_market_sell_order(sym, size)
            except Exception as e:
                console.print(f"[bad]SELL {sym} failed: {e}[/bad]"); return
        else:
            # paper: credit USDT and track borrowed inventory (allow negative balances)
            proceeds = size * price
            base = sym.split('/')[0]
            self.paper.usdt += proceeds
            self.paper.asset[base] -= size

        partial_tp = compute_partial_tp(sym, price, tp)
        pos = {
            'entry': float(price), 'amount': float(size),
            'sl': float(sl), 'tp': float(tp),
            'sl_pct': (sl - price) / price * 100.0,
            'tp_pct': (tp - price) / price * 100.0,
            'atr': float(atr),
            'trail_best': float(price),
            'partial_tp': partial_tp,
            'partial_taken': False,
        }
        self.sells.setdefault(sym, []).append(pos)
        manager.record_open(sym)
        console.print(
            f"[info]SELL {sym} @ {price:.6f} SL={sl:.6f} TP={tp:.6f} Amt={size:.6f}[/info]"
            + (f" [note]{note}[/note]" if note else "")
        )

        try:
            fee_usd = estimate_taker_fee_usd(sym, size, price)
        except NameError:
            fee_usd = None
        log_trade(sym, 'OPEN', price, None, sl, tp, size, 0.0, side='SELL', fee_override=fee_usd)
        try:
            anim_trade_open(sym, "SELL", price, size)
        except Exception:
            pass

    # -- Trailing stop updater (percent/ATR backend) ---------------------------
    def _trail_distance(self, pos, price):
        if TRAIL_MODE == 'percent':
            return float(price) * float(TRAIL_PCT)
        atr = pos.get('atr')
        if atr is None or atr <= 0:
            return None
        entry = pos.get('entry', price)
        best = pos.get('trail_best', entry)
        progress = abs(best - entry)
        mult = float(TRAIL_ATR_MULT)
        if pos.get('partial_taken') and TRAIL_ATR_MULT_PARTIAL:
            mult = min(mult, float(TRAIL_ATR_MULT_PARTIAL))
        if progress >= float(TRAIL_TIGHTEN_TRIGGER_ATR) * float(atr):
            mult = min(mult, float(TRAIL_ATR_MULT_TIGHT))
        mult = max(float(TRAIL_ATR_MULT_MIN), mult)
        return float(atr) * mult

    def _maybe_breakeven_long(self, sym, pos, current):
        if not TRAIL_BE_ENABLE:
            return
        atr = pos.get('atr')
        if atr is None or atr <= 0:
            return
        if (current - pos['entry']) >= (TRAIL_BE_ATR_MULT * atr):
            be_sl = max(pos['sl'], pos['entry'] + TRAIL_BE_OFFSET_ATR * atr)
            be_sl = round_price(sym, be_sl)
            if be_sl > pos['sl']:
                pos['sl'] = be_sl
                pos['sl_pct'] = (pos['sl'] - pos['entry']) / pos['entry'] * 100.0
                console.print(f"[note]? Trailing BE {sym} LONG: SL?{pos['sl']:.6f}[/note]")

    def _maybe_breakeven_short(self, sym, pos, current):
        if not TRAIL_BE_ENABLE:
            return
        atr = pos.get('atr')
        if atr is None or atr <= 0:
            return
        if (pos['entry'] - current) >= (TRAIL_BE_ATR_MULT * atr):
            be_sl = min(pos['sl'], pos['entry'] - TRAIL_BE_OFFSET_ATR * atr)
            be_sl = round_price(sym, be_sl)
            if be_sl < pos['sl']:
                pos['sl'] = be_sl
                pos['sl_pct'] = (pos['sl'] - pos['entry']) / pos['entry'] * 100.0
                console.print(f"[note]? Trailing BE {sym} SHORT: SL?{pos['sl']:.6f}[/note]")

    def _try_partial_exit(self, sym, pos, current, side: str) -> bool:
        if not PARTIAL_EXIT_ENABLED or pos.get('partial_taken'):
            return False
        target = pos.get('partial_tp')
        if target is None:
            return False
        hit = current >= target if side == 'BUY' else current <= target
        if not hit:
            return False

        qty = round_amount(sym, max(0.0, pos['amount'] * PARTIAL_EXIT_SIZE))
        qty = min(qty, pos['amount'])
        if qty <= 0:
            pos['partial_taken'] = True
            return False

        try:
            if self.live:
                if side == 'BUY':
                    self.api.create_market_sell_order(sym, qty)
                else:
                    self.api.create_market_buy_order(sym, qty)
            else:
                base = sym.split('/')[0]
                if side == 'BUY':
                    self.paper.asset[base] -= qty
                    self.paper.usdt += current * qty
                else:
                    self.paper.asset[base] += qty
                    self.paper.usdt -= current * qty
        except Exception as e:
            console.print(f"[warn]Partial exit skipped on {sym}: {e}[/warn]")
            return False

        pnl = (current - pos['entry']) * qty if side == 'BUY' else (pos['entry'] - current) * qty
        action = 'EXIT-LONG-PARTIAL' if side == 'BUY' else 'EXIT-SHORT-PARTIAL'
        log_trade(sym, action, pos['entry'], current, pos['sl'], pos['tp'], qty, pnl, side=side)
        self.equity += pnl
        pos['amount'] -= qty
        pos['partial_taken'] = True

        if PARTIAL_EXIT_LOCK_SL:
            if side == 'BUY':
                lock = round_price(sym, max(pos['sl'], pos['entry']))
                if lock > pos['sl']:
                    pos['sl'] = lock
                    pos['sl_pct'] = (pos['sl'] - pos['entry']) / pos['entry'] * 100.0
            else:
                lock = round_price(sym, min(pos['sl'], pos['entry']))
                if lock < pos['sl']:
                    pos['sl'] = lock
                    pos['sl_pct'] = (pos['sl'] - pos['entry']) / pos['entry'] * 100.0

        pct = ((current - pos['entry']) / pos['entry'] * 100.0) if side == 'BUY' else ((pos['entry'] - current) / pos['entry'] * 100.0)
        console.print(f"[info]{action} {sym} @ {current:.6f} Qty={qty:.6f} PnL:{pnl:.4f} ({pct:+.2f}%)[/info]")
        try:
            anim_trade_exit(sym, 'LONG' if side == 'BUY' else 'SHORT', 'PARTIAL', current, pnl, pct)
        except Exception:
            pass

        container = self.positions if side == 'BUY' else self.sells
        if pos['amount'] <= 1e-10:
            if pos in container.get(sym, []):
                container[sym].remove(pos)
                manager.record_close(sym)
        return True

    def update_trailing(self, sym, current):
        """Adjust SL for open positions in the profit direction (LONG/SHORT).
        This is now called each loop (see main()) so trailing stays "in action" even when exits are skipped."""
        if not TRAILING_ENABLED:
            return

        # LONGS
        for pos in self.positions.get(sym, []):
            dist = self._trail_distance(pos, current)
            if dist is None:
                continue  # no ATR stored yet; skip trailing for legacy positions
            # update best favorable price
            if current > pos.get('trail_best', pos['entry']):
                pos['trail_best'] = float(current)
            desired_sl = pos['trail_best'] - dist
            desired_sl = round_price(sym, desired_sl)
            if desired_sl > pos['sl']:  # only ratchet up
                old = pos['sl']
                pos['sl'] = desired_sl
                pos['sl_pct'] = (pos['sl'] - pos['entry']) / pos['entry'] * 100.0
                console.print(f"[note]🔧 Trail {sym} LONG: SL {old:.6f} ? {pos['sl']:.6f} (best={pos['trail_best']:.6f})[/note]")
            # optional breakeven bump
            self._maybe_breakeven_long(sym, pos, current)

        # SHORTS
        for pos in self.sells.get(sym, []):
            dist = self._trail_distance(pos, current)
            if dist is None:
                continue
            if current < pos.get('trail_best', pos['entry']):
                pos['trail_best'] = float(current)
            desired_sl = pos['trail_best'] + dist
            desired_sl = round_price(sym, desired_sl)
            if desired_sl < pos['sl']:  # only ratchet down
                old = pos['sl']
                pos['sl'] = desired_sl
                pos['sl_pct'] = (pos['sl'] - pos['entry']) / pos['entry'] * 100.0
                console.print(f"[note]🔧 Trail {sym} SHORT: SL {old:.6f} ? {pos['sl']:.6f} (best={pos['trail_best']:.6f})[/note]")
            self._maybe_breakeven_short(sym, pos, current)

    def exit_positions(self, sym, prev_rsi, curr_rsi):
        """
        Exit logic with safe price handling.
        - Uses cached price if live fetch fails (so trailing can still advance).
        - Trailing update happens here only if CALL_TICK_TRAILING == False
          (otherwise trailing is driven once per loop from main()).
        """
        current = safe_fetch_price(sym)
        if current is None:
            # try cached price; still proceed for trailing/exit if we have something
            current = _last_price.get(sym)

        if current is not None:
            if not CALL_TICK_TRAILING:
                # keep SLs ratcheting even when exits are gated elsewhere
                self.update_trailing(sym, current)
        else:
            # no usable price at all
            if USE_STALE_PRICE_FOR_DISPLAY and (sym in _last_price) and (time.time() - _last_price_ts.get(sym, 0) <= STALE_PRICE_TTL):
                console.print(f"[warn]Using cached price to display {sym}; skipping exits due to network[/warn]")
            else:
                console.print(f"[warn]Price unavailable for exits on {sym}[/warn]")
            return

        # LONG exits (SL/TP only)
        for pos in list(self.positions.get(sym, [])):
            if self._try_partial_exit(sym, pos, current, 'BUY'):
                continue
            hit_sl = current <= pos['sl']
            hit_tp = current >= pos['tp']

            if not (hit_sl or hit_tp):
                continue

            action = 'EXIT-LONG-SL' if hit_sl else 'EXIT-LONG-TP'
            pnl = (current - pos['entry']) * pos['amount']

            if self.live:
                try:
                    self.api.create_market_sell_order(sym, pos['amount'])
                except Exception as e:
                    console.print(f"[warn]Skipping long exit order on {sym}: {e}[/warn]")
                    continue  # do not alter state if order failed
            else:
                # paper: debit asset, credit USDT
                base = sym.split('/')[0]
                self.paper.asset[base] -= pos['amount']
                self.paper.usdt += current * pos['amount']

            log_trade(sym, action, pos['entry'], current, pos['sl'], pos['tp'], pos['amount'], pnl, side='BUY')

            self.equity += pnl
            self.positions[sym].remove(pos)
            manager.record_close(sym)

            pct = (current - pos['entry']) / pos['entry'] * 100.0
            console.print(f"[bad]{action} {sym} @ {current:.6f} PnL:{pnl:.4f} ({pct:+.2f}%)[/bad]")

            try:
                anim_trade_exit(sym, "LONG", ("SL" if hit_sl else "TP"), current, pnl, pct)
            except Exception:
                pass

        # SHORT exits (SL/TP only)
        for pos in list(self.sells.get(sym, [])):
            if self._try_partial_exit(sym, pos, current, 'SELL'):
                continue
            hit_sl = current >= pos['sl']
            hit_tp = current <= pos['tp']

            if not (hit_sl or hit_tp):
                continue

            action = 'EXIT-SHORT-SL' if hit_sl else 'EXIT-SHORT-TP'
            pnl = (pos['entry'] - current) * pos['amount']

            if self.live:
                try:
                    self.api.create_market_buy_order(sym, pos['amount'])
                except Exception as e:
                    console.print(f"[warn]Skipping short exit order on {sym}: {e}[/warn]")
                    continue
            else:
                # paper: credit asset back (cover), debit USDT (buy back)
                base = sym.split('/')[0]
                self.paper.asset[base] += pos['amount']
                self.paper.usdt -= current * pos['amount']

            log_trade(sym, action, pos['entry'], current, pos['sl'], pos['tp'], pos['amount'], pnl, side='SELL')

            self.equity += pnl
            self.sells[sym].remove(pos)
            manager.record_close(sym)

            pct = (pos['entry'] - current) / pos['entry'] * 100.0
            console.print(f"[bad]{action} {sym} @ {current:.6f} PnL:{pnl:.4f} ({pct:+.2f}%)[/bad]")

            try:
                anim_trade_exit(sym, "SHORT", ("SL" if hit_sl else "TP"), current, pnl, pct)
            except Exception:
                pass

    def rebalance_market(self, sym, side, qty, px_hint=None):
        if REBALANCE_ONLY_WHEN_FLAT and self.has_any(sym):
            console.print(f"[warn]Rebalance skipped for {sym}: active position detected[/warn]")
            return False

        if qty <= 0:
            return False

        price = px_hint or safe_fetch_price(sym)
        if price is None:
            console.print(f"[warn]Rebalance skipped {sym}: price unavailable[/warn]")
            return False

        qty = round_amount(sym, qty)
        _precision, min_amt, min_cost = market_info(sym)
        if not size_ok(qty, price, min_amt, min_cost) or (qty * price) < REBALANCE_MIN_ORDER_USD:
            console.print(f"[warn]Rebalance {side} {sym} too small: qty={qty:.8f}, not passing exchange mins[/warn]")
            return False

        try:
            if self.live:
                if side == 'BUY':
                    self.api.create_market_buy_order(sym, qty)
                else:
                    self.api.create_market_sell_order(sym, qty)
            else:
                base = sym.split('/')[0]
                if side == 'BUY':
                    cost = qty * price
                    if cost > self.paper.usdt:
                        qty = round_amount(sym, max(0.0, self.paper.usdt / price))
                        cost = qty * price
                    if qty <= 0:
                        return False
                    self.paper.usdt -= cost
                    self.paper.asset[base] += qty
                else:
                    base_qty = self.paper.asset[base]
                    if qty > base_qty:
                        qty = base_qty
                    if qty <= 0:
                        return False
                    self.paper.usdt += qty * price
                    self.paper.asset[base] -= qty
        except Exception as e:
            console.print(f"[bad]Rebalance {side} failed on {sym}: {e}[/bad]")
            return False

        action = 'REBAL-BUY' if side == 'BUY' else 'REBAL-SELL'
        log_trade(sym, action, price, None, price, price, qty, 0.0, side=('BUY' if side == 'BUY' else 'SELL'))
        console.print(f"[note]{action} {sym}: qty={qty:.6f} @ {price:.6f} (~${qty*price:.2f})[/note]")
        return True


# ------------------------------------------------------------------------------
# Indicators, scoring, proximity meters
# ------------------------------------------------------------------------------
WEIGHTS = {
    'ema_cross': 2.0,
    'slope':     1.5,
    'adx':       1.0,
    'vol':       1.0,
    'macd':      1.0,
    'rsi':       2.0,
    'ao':        1.5,
}
TREND_WEIGHT = 2.5  # proximity only

def compute_indicators(df: pd.DataFrame) -> dict:
    ema8  = EMAIndicator(df['close'], window=8).ema_indicator()
    ema21 = EMAIndicator(df['close'], window=21).ema_indicator()
    ema_cross = (ema8.iloc[-1] - ema21.iloc[-1]) / (ema21.iloc[-1] + 1e-12) * 100

    macd_obj  = MACD(df['close'], window_slow=26, window_fast=12, window_sign=9)
    macd_hist = float(macd_obj.macd_diff().iloc[-1])

    rsi_series = RSIIndicator(df['close'], window=14).rsi()
    rsi       = float(rsi_series.iloc[-1])
    rsi_prev  = float(rsi_series.iloc[-2]) if len(rsi_series) >= 2 else rsi
    rsi_slope = rsi - rsi_prev
    rsi_ema   = float(rsi_series.ewm(span=RSI_EMA_PERIOD, adjust=False).mean().iloc[-1])

    atr       = float(AverageTrueRange(df['high'], df['low'], df['close'], window=ATR_PERIOD).average_true_range().iloc[-1])
    midpoint  = (df['high'] + df['low']) / 2
    ao        = float((midpoint.rolling(5).mean() - midpoint.rolling(34).mean()).iloc[-1])  # Awesome Oscillator

    adx       = float(ADXIndicator(df['high'], df['low'], df['close'], window=14).adx().iloc[-1])
    prev_vol  = float(df['volume'].iloc[-2]) if not pd.isna(df['volume'].iloc[-2]) else 0.0
    vol       = ((float(df['volume'].iloc[-1]) - prev_vol) / prev_vol * 100) if prev_vol > 0 else 0.0

    slope     = float(np.polyfit(np.arange(10), df['close'].tail(10).values, 1)[0])

    return {
        'ema_cross': float(ema_cross),
        'macd': macd_hist,
        'slope': slope,
        'adx': adx,
        'vol': float(vol),
        'rsi': rsi,
        'rsi_slope': rsi_slope,
        'rsi_ema': rsi_ema,
        'ao': ao,
        'atr': atr,
    }

def dynamic_thresholds(history: dict) -> dict:
    have = {k: len(history[k]) for k in ('macd','slope','ao')}
    if all(have[k] >= TH_WINDOW for k in have):
        macd_std  = max(np.std(history['macd'][-TH_WINDOW:]),  MIN_SIGMA_FALLBACK)
        slope_std = max(np.std(history['slope'][-TH_WINDOW:]), MIN_SIGMA_FALLBACK)
        ao_std    = max(np.std(history['ao'][-TH_WINDOW:]),    MIN_SIGMA_FALLBACK)
    else:
        macd_std  = max(np.std(history['macd'][-min(200, have['macd']) or 0:])  if have['macd']  else 0.0, MIN_SIGMA_FALLBACK)
        slope_std = max(np.std(history['slope'][-min(200, have['slope']) or 0:]) if have['slope'] else 0.0, MIN_SIGMA_FALLBACK)
        ao_std    = max(np.std(history['ao'][-min(200, have['ao']) or 0:])       if have['ao']    else 0.0, MIN_SIGMA_FALLBACK)
    return {'macd': TH_MULTIPLIER*macd_std, 'slope': TH_MULTIPLIER*slope_std, 'ao': TH_MULTIPLIER*ao_std}

def bounded(x):      return max(0.0, min(1.0, x))

def aggregate_proximity(vals: dict, ths: dict, trend_metric=None):
    buy = sell = 0.0
    near = {}

    for k in ('macd','slope','ao'):
        v = vals.get(k, 0.0); th = abs(ths.get(k, 1e-9))
        buy_k  = bounded(v/th)   if v > 0 else 0.0
        sell_k = bounded(-v/th)  if v < 0 else 0.0
        buy += WEIGHTS[k]*buy_k; sell += WEIGHTS[k]*sell_k
        near[k] = (min(100.0, abs(v)/th*100.0), '?' if v>0 else '?' if v<0 else '*')

    ec = vals.get('ema_cross', 0.0)
    ec_buy  = bounded(ec/EMA_CROSS_PROX_TH) if ec>0 else 0.0
    ec_sell = bounded(-ec/EMA_CROSS_PROX_TH) if ec<0 else 0.0
    buy += WEIGHTS['ema_cross']*ec_buy; sell += WEIGHTS['ema_cross']*ec_sell
    near['ema_cross'] = (min(100.0, abs(ec)/EMA_CROSS_PROX_TH*100.0), '?' if ec>0 else '?' if ec<0 else '*')

    r = vals.get('rsi', 50.0)
    if r < 50:
        r_buy = bounded((50.0 - r) / max(1e-9, (50.0 - RSI_OS)))
        buy += WEIGHTS['rsi']*r_buy
        near['rsi'] = (r_buy*100.0, '?')
    elif r > 50:
        r_sell = bounded((r - 50.0) / max(1e-9, (RSI_OB - 50.0)))
        sell += WEIGHTS['rsi']*r_sell
        near['rsi'] = (r_sell*100.0, '?')
    else:
        near['rsi'] = (0.0, '*')

    adx = vals.get('adx', 0.0)
    if adx >= 15:
        if ec >= 0:
            buy += WEIGHTS['adx']*bounded((adx-15)/15)
            near['adx'] = (min(100.0, (adx/15)*100.0), '?')
        else:
            sell += WEIGHTS['adx']*bounded((adx-15)/15)
            near['adx'] = (min(100.0, (adx/15)*100.0), '?')
    else:
        near['adx'] = (min(100.0, (adx/15)*100.0), '*')

    vol = vals.get('vol', 0.0)
    if ec >= 0:
        buy += WEIGHTS['vol']*bounded(abs(vol)/1.0)
    else:
        sell += WEIGHTS['vol']*bounded(abs(vol)/1.0)
    near['vol'] = (min(100.0, abs(vol)*100.0), '?' if vol>=0 else '?')

    if trend_metric is not None:
        tmag = bounded(abs(trend_metric))
        if trend_metric > 0: buy += TREND_WEIGHT * tmag
        elif trend_metric < 0: sell += TREND_WEIGHT * tmag
        near['trend'] = (tmag*100.0, '?' if trend_metric>0 else '?' if trend_metric<0 else '*')

    W = sum(WEIGHTS.values()) + TREND_WEIGHT
    buy_strength  = bounded(buy / W)
    sell_strength = bounded(sell / W)
    return buy_strength, sell_strength, near

def score_indicators_for_final(vals: dict, history: dict):
    ths = dynamic_thresholds(history)
    total = 0.0; Wsum = sum(WEIGHTS.values())
    for k, w in WEIGHTS.items():
        v = vals.get(k, 0.0)
        sig = 0.0
        if k in ('macd','slope','ao'):
            th = ths[k]
            if v >  th: sig =  w
            elif v < -th: sig = -w
        elif k == 'adx' and v > 15:
            sig = w * (1 if vals.get('ema_cross',0.0) > 0 else -1)
        elif k == 'vol' and abs(v) > 1:
            sig = w * (1 if vals.get('ema_cross',0.0) > 0 else -1)
        elif k == 'rsi':
            if vals['rsi'] < RSI_OS: sig = w
            elif vals['rsi'] > RSI_OB: sig = -w
        elif k == 'ema_cross' and v != 0:
            sig = (v/abs(v)) * w
        total += sig
    # Recalibrated normalization: use tanh to keep scores in-band without hard clipping at 0/10
    if Wsum <= 0:
        norm = 5.0
    else:
        scale = SCORE_TANH_SCALE if SCORE_TANH_SCALE > 0 else 1.0
        norm = 5.0 + 5.0 * math.tanh(total / (Wsum * scale))
    norm = max(SCORE_MIN, min(SCORE_MAX, norm))
    return norm, total, ths

# ------------------------------------------------------------------------------
# Animations (OPEN / TP / SL / RSI) - transient pulse panels
# ------------------------------------------------------------------------------
def _anim_progress_panel(title: str, subtitle: str, border: str, fill_style: str, icon: str):
    """Transient progress pulse. Uses Live to update in-place and then clears."""
    if not ANIM_ENABLED:
        return
    frames = max(6, int(ANIM_MS / (1000 / ANIM_FPS)))
    dt = 1.0 / ANIM_FPS

    # Avoid spamming prints; update the same Live panel each frame.
    with Live(refresh_per_second=ANIM_FPS, transient=True, console=console) as live:
        for i in range(frames):
            pct = (i + 1) / frames
            filled = int(ANIM_WIDTH * pct)
            bar = f"[{fill_style}]" + ("-" * filled) + (" " * (ANIM_WIDTH - filled)) + f"[/{fill_style}]"
            body = Align.left(
                Text.from_markup(
                    f"{icon} [title]{title}[/]\n"
                    f"[muted]{subtitle}[/]\n{bar}  [hl2]{int(pct*100)}%[/]"
                )
            )
            panel = Panel(body, border_style=border, box=box.HEAVY, title="? Event", expand=True)
            live.update(panel)
            time.sleep(dt)

def anim_trade_open(sym: str, side: str, price: float, amt: float):
    if side == "BUY":
        _anim_progress_panel(
            title=f"OPEN LONG {sym}",
            subtitle=f"@ {price:.6f}  amt={amt:.6f}",
            border=BOX.get("longs","bright_green"),
            fill_style="good",
            icon="🚀",
        )
        console.bell()
    else:
        _anim_progress_panel(
            title=f"OPEN SHORT {sym}",
            subtitle=f"@ {price:.6f}  amt={amt:.6f}",
            border=BOX.get("shorts","bright_red"),
            fill_style="bad",
            icon="📉",
        )
        console.bell()

def anim_trade_exit(sym: str, side: str, reason: str, exit_px: float, pnl_usd: float, pnl_pct: float):
    # reason: "TP" | "SL" | "RSI"
    if reason == "TP":
        border, fill, icon = BOX.get("longs","bright_green"), "good", "🎯"
        title = f"TAKE PROFIT {sym}"
    elif reason == "SL":
        border, fill, icon = BOX.get("shorts","bright_red"), "bad", "🛑"
        title = f"STOP LOSS {sym}"
    else:
        border, fill, icon = BOX.get("pricewarn","yellow"), "warn", "?"
        title = f"RSI EXIT {sym}"

    sub = f"{side} @ {exit_px:.6f}   PnL ${pnl_usd:+.2f}  ({pnl_pct:+.2f}%)"
    _anim_progress_panel(title=title, subtitle=sub, border=border, fill_style=fill, icon=icon)

# ------------------------------------------------------------------------------
# RSI cooldowns & flat-state helpers
# ------------------------------------------------------------------------------
rsi_cooldown = {}  # sym -> {'BUY': datetime|None, 'SELL': datetime|None}

def _cd_record(sym, side):
    now = datetime.now(timezone.utc)
    mins = RSI_COOLDOWN_MINS_BUY if side == 'BUY' else RSI_COOLDOWN_MINS_SELL
    d = rsi_cooldown.get(sym, {'BUY': None, 'SELL': None})
    d[side] = now + timedelta(minutes=mins)
    rsi_cooldown[sym] = d

def _cd_allows(sym, side, curr_rsi):
    if RSI_COOLDOWN_MODE == 'off':
        return True
    d = rsi_cooldown.get(sym)
    if not d or not d.get(side):
        return True
    now = datetime.now(timezone.utc)
    if now >= d[side]:
        return True
    if RSI_COOLDOWN_RELEASE_NEUTRAL and 45.0 <= curr_rsi <= 55.0:
        return True
    return False

def _cd_remaining(sym, side):
    d = rsi_cooldown.get(sym, {})
    until = d.get(side)
    if not until:
        return "00:00:00"
    rem = until - datetime.now(timezone.utc)
    return str(rem).split('.')[0] if rem > timedelta(0) else "00:00:00"

def strategy_is_flat() -> bool:
    if sum(manager.open_trades.values()) > 0:
        return False
    if any(len(v) for v in executor.positions.values()):
        return False
    if any(len(v) for v in executor.sells.values()):
        return False
    return True

# ------------------------------------------------------------------------------
# Structure detection (fractals / SFP / ChoCH / Donchian) & regime
# ------------------------------------------------------------------------------
def find_fractals(df, left=2, right=2):
    H = df['high'].values; L = df['low'].values
    swing_highs = np.zeros(len(df), dtype=bool)
    swing_lows  = np.zeros(len(df), dtype=bool)
    for i in range(left, len(df)-right):
        if H[i] == max(H[i-left:i+right+1]): swing_highs[i] = True
        if L[i] == min(L[i-left:i+right+1]): swing_lows[i]  = True
    return swing_highs, swing_lows

def last_swings(df, n_back=80, left=2, right=2):
    sh, sl = find_fractals(df.tail(n_back+left+right), left, right)
    dff = df.tail(n_back+left+right).copy()
    dff['swing_high'] = sh; dff['swing_low'] = sl
    hi = dff[dff['swing_high']]
    lo = dff[dff['swing_low' ]]
    last_high = float(hi['high'].iloc[-1]) if len(hi) else float(df['high'].iloc[-1])
    last_low  = float(lo['low' ].iloc[-1]) if len(lo) else float(df['low' ].iloc[-1])
    return last_high, last_low

def detect_sfp(df, lookback=SFP_LOOKBACK_BARS, atr=None, wick_mult=SFP_WICK_ATR_MULT):
    if len(df) < lookback + 5: return None, None
    last_high, last_low = last_swings(df, n_back=lookback)
    row = df.iloc[-1]
    lower_wick = (row['open'] if row['open']<row['close'] else row['close']) - row['low']
    upper_wick = row['high'] - (row['open'] if row['open']>row['close'] else row['close'])
    thr = (atr if atr is not None else (df['high']-df['low']).rolling(14).mean().iloc[-1]) * wick_mult
    if row['low'] < last_low and row['close'] > last_low and lower_wick >= thr:
        return 'bullish', last_low
    if row['high'] > last_high and row['close'] < last_high and upper_wick >= thr:
        return 'bearish', last_high
    return None, None

def choch_signal(df, lookback=120):
    sh, sl = find_fractals(df.tail(lookback))
    d = df.tail(lookback).copy()
    d['swing_high'] = sh; d['swing_low'] = sl
    last_high = d[d['swing_high']]['high'].iloc[-1] if d['swing_high'].any() else None
    last_low  = d[d['swing_low' ]]['low' ].iloc[-1] if d['swing_low' ].any() else None
    if last_high is None or last_low is None: return 'neutral'
    c = d['close'].iloc[-1]
    if c > last_high: return 'bull_break'
    if c < last_low:  return 'bear_break'
    return 'neutral'

def donchian_breakout(df, n=DONCHIAN_N, atr=None, k=DONCHIAN_K_ATR):
    hi = df['high'].rolling(n).max()
    lo = df['low'].rolling(n).min()
    c  = df['close']
    if len(df) < n+3: return 'none', None, False
    atrs = (df['high']-df['low']).rolling(14).mean() if atr is None else pd.Series([atr]*len(df), index=df.index)

    up1  = c.iloc[-2] > (hi.iloc[-3] + k*atrs.iloc[-2])
    up2  = c.iloc[-1] > (hi.iloc[-2] + k*atrs.iloc[-1])
    dn1  = c.iloc[-2] < (lo.iloc[-3] - k*atrs.iloc[-2])
    dn2  = c.iloc[-1] < (lo.iloc[-2] - k*atrs.iloc[-1])

    if up2:
        return 'up', float(hi.iloc[-2]), bool(up1 and up2)
    if dn2:
        return 'down', float(lo.iloc[-2]), bool(dn1 and dn2)
    return 'none', None, False

def volume_zscore(df, n=50):
    v = df['volume']; return (v - v.rolling(n).mean()) / (v.rolling(n).std() + 1e-9)

def breakout_strength(df, atr_mult=1.2, vol_z=1.5):
    rng = (df['high'] - df['low']).iloc[-1]
    atr = (df['high'] - df['low']).rolling(14).mean().iloc[-1]
    vz  = float(volume_zscore(df).iloc[-1])
    strong = (rng >= atr_mult*atr) and (vz >= vol_z)
    return bool(strong), float(atr), float(vz)

def distance_to_sr(df, lookback=SFP_LOOKBACK_BARS, atr=None):
    last_high, last_low = last_swings(df, lookback)
    c = df['close'].iloc[-1]
    atr = atr or (df['high']-df['low']).rolling(14).mean().iloc[-1]
    dR = abs(c - last_high)/atr
    dS = abs(c - last_low )/atr
    return last_high, last_low, float(dR), float(dS)

def classify_regime(df, adx):
    bb = BollingerBands(close=df['close'], window=20, window_dev=2)
    width = (bb.bollinger_hband() - bb.bollinger_lband()) / (bb.bollinger_mavg() + 1e-9)
    if len(width.dropna()) < 10: return 'range'
    w_delta = float(width.diff().iloc[-1])
    if adx >= ADX_TREND_MIN and w_delta >= BB_WIDTH_EXPAND_MIN:
        return 'trend'
    return 'range'

# ------------------------------------------------------------------------------
# Dynamic RSI reversals + gates
# ------------------------------------------------------------------------------
def dynamic_rsi_thresholds(adx: float, TM: float) -> tuple[float, float]:
    if not DYN_RSI_ENABLED:
        return RSI_OB_BASE, RSI_OS_BASE
    absTM = abs(TM)
    if adx < 20 and absTM < 0.30:
        return RSI_OB_RANGE, RSI_OS_RANGE
    strength = max(0.0, min(1.0, 0.6 * max(0.0, (adx - 20.0) / 20.0) + 0.4 * absTM))
    ob = RSI_OB_BASE + (RSI_OB_STRONG_MAX - RSI_OB_BASE) * strength
    os = RSI_OS_BASE - (RSI_OS_BASE - RSI_OS_STRONG_MIN) * strength
    return ob, os

def rsi_reversal_permit(side: str, rsi: float, rsi_ema: float, rsi_slope: float,
                        ob: float, os: float, TM: float, dR: float, dS: float) -> bool:
    if abs(TM) >= RSI_REV_TM_VETO:
        return False
    if side == 'SELL':
        if rsi < ob:  return False
        momentum_turned = (rsi < rsi_ema) or (rsi_slope < 0)
        near_res = dR <= RSI_REV_NEAR_SR_ATR
        weak_trend = abs(TM) < 0.40
        return momentum_turned and (near_res or weak_trend)
    else:
        if rsi > os:  return False
        momentum_turned = (rsi > rsi_ema) or (rsi_slope > 0)
        near_sup = dS <= RSI_REV_NEAR_SR_ATR
        weak_trend = abs(TM) < 0.40
        return momentum_turned and (near_sup or weak_trend)

def post_impulse_block(df, side, lookback=IMP_LOOKBACK_BARS, atr_mult=IMP_RANGE_ATR, vol_z=IMP_VOL_Z):
    if len(df) < lookback + 5: return False
    rng = df['high'] - df['low']
    atr = (df['high'] - df['low']).rolling(14).mean()
    vz  = volume_zscore(df)
    window = df.tail(lookback)
    idx = None
    for i in window.index:
        if rng.loc[i] >= atr_mult * (atr.loc[i] if not pd.isna(atr.loc[i]) else 0) and float(vz.loc[i]) >= vol_z:
            idx = i
    if idx is None: return False
    row = df.loc[idx]
    direction = 'up' if row['close'] > row['open'] else 'down'
    mid = 0.5 * (row['high'] + row['low'])
    current = float(df['close'].iloc[-1])
    if side == 'SELL' and direction == 'up' and current > mid:
        return True
    if side == 'BUY'  and direction == 'down' and current < mid:
        return True
    return False

def rsi_recent_cross_block(df, side, TM, br_dir, br_strong, bars=RSI_CROSS_BARS):
    rsi_series = RSIIndicator(df['close'], window=14).rsi()
    if len(rsi_series.dropna()) < bars + 2:
        return False
    r = rsi_series.tail(bars + 2).reset_index(drop=True)
    crossed_up_60 = any((r[i-1] <= 60) and (r[i] > 60) for i in range(1, len(r)))
    crossed_dn_40 = any((r[i-1] >= 40) and (r[i] < 40) for i in range(1, len(r)))
    r_last = float(r.iloc[-1])
    if side == 'SELL':
        if crossed_up_60 and r_last > 55:
            if not (TM <= -0.25 and br_strong and br_dir == 'down'):
                return True
    else:
        if crossed_dn_40 and r_last < 45:
            if not (TM >= 0.25 and br_strong and br_dir == 'up'):
                return True
    return False

def compute_risk_mult(direction: str, TM: float, regime: str, vals: dict,
                      br_dir: str, dR: float, dS: float) -> float:
    align = 0
    if direction == 'BUY' and TM > 0: align = 1
    elif direction == 'SELL' and TM < 0: align = 1
    elif TM != 0: align = -1

    c_adx = 1 if vals.get('adx', 0.0) >= 20 else 0
    c_sr  = 1 if min(dR, dS) >= SR_NO_TRADE_ATR else 0
    c_brk = 1 if ((direction == 'BUY' and br_dir == 'up') or (direction == 'SELL' and br_dir == 'down')) else 0
    c_reg = 1 if ((regime == 'trend' and align == 1) or (regime == 'range' and abs(TM) < 0.3)) else 0
    C = (c_adx + c_sr + c_brk + c_reg) / 4.0

    absTM = abs(TM)
    if align == 1:
        mult = (1.0 + 0.5*absTM) * (0.8 + 0.2*C)
    elif align == -1:
        mult = (1.0 - 0.6*absTM) * (0.8 + 0.2*C)
    else:
        mult = 1.0 * (0.8 + 0.2*C)
    return max(0.25, min(1.75, mult))

def bounce_allowed(TM: float, regime: str, dR: float, dS: float) -> bool:
    if abs(TM) >= 0.5:
        return False
    if regime == 'range': return True
    return dS <= 0.60

# ------------------------------------------------------------------------------
# Section UI helpers (boxed, colorful) + symbol card
# ------------------------------------------------------------------------------
def _section_panel(title_text, inner_renderable, border_style="cyan", box_style=box.DOUBLE_EDGE):
    return Panel(
        inner_renderable,
        title=title_text,
        title_align="left",
        border_style=border_style,
        box=box_style,
        expand=True
    )

def sparkline(prices, width=24):
    if len(prices) < 2: return "-" * width
    segment = prices[-width:]
    bars = '▁▂▃▄▅▆▇█'
    mn, mx = min(segment), max(segment)
    span = mx - mn or 1
    chars = [bars[int((p - mn) / span * (len(bars) - 1))] for p in segment]
    color = "good" if segment[-1] > segment[0] else "bad" if segment[-1] < segment[0] else "warn"
    return f"[{color}]{''.join(chars)}[/{color}]"

def pct_text(p, up_arrow):
    if p >= 67: col = "good"
    elif p >= 33: col = "warn"
    else: col = "bad"
    arrow = "?" if up_arrow > 0 else "?" if up_arrow < 0 else "*"
    return f"[{col}]{int(round(p))}%{arrow}[/{col}]"

def _bar(pct: float, width: int = 28, color: str = "muted") -> str:
    pct = max(0, min(100, int(round(pct))))
    fill = int(width * pct / 100)
    return f"[{color}]" + ("-" * fill + " " * (width - fill)) + f"[/{color}] {pct:>3d}%"

def _mini_stat(name, val, style="muted"):
    return f"[{style}]{name}[/]: {val}"

def _fmt_trend_mode(m):
    return "[good]BUY[/]" if m=="buy" else "[bad]SELL[/]" if m=="sell" else "[warn]NEUTRAL[/]"

def _boxed_indicators(vals, near, trend_metric, rsi_ob=None, rsi_os=None):
    t = Table(box=box.HEAVY, show_header=True, header_style="hl2", pad_edge=False, expand=True)
    t.add_column("? Ind", no_wrap=True, style="title")
    t.add_column("Val", justify="right", no_wrap=True)
    t.add_column("Scr", justify="right", no_wrap=True)

    def row(k, v):
        pct, arr = near.get(k, (0.0, '*'))
        sgn = 1 if arr=='?' else -1 if arr=='?' else 0
        t.add_row(f"[hl]{k}[/hl]", f"{v:.4f}", pct_text(min(100, max(0, pct)), sgn))

    row('ema_cross', vals['ema_cross'])
    row('macd',      vals['macd'])
    row('slope',     vals['slope'])
    row('adx',       vals['adx'])
    row('vol',       vals['vol'])

    r_pct, r_arr = near.get('rsi', (0.0, '*'))
    r_sgn = 1 if r_arr=='?' else -1 if r_arr=='?' else 0
    r_val = f"{vals['rsi']:.2f}"
    if rsi_ob is not None and rsi_os is not None:
        r_val += f"  ([good]OB~{int(round(rsi_ob))}[/]/[bad]OS~{int(round(rsi_os))}[/])"
    t.add_row("[hl]rsi[/hl]", r_val, pct_text(min(100, max(0, r_pct)), r_sgn))

    t_pct, t_arr = near.get('trend', (abs(trend_metric)*100.0, '*' if trend_metric==0 else '?' if trend_metric>0 else '?'))
    t_col = "good" if trend_metric>0 else "bad" if trend_metric<0 else "warn"
    t.add_row("[hl]trend[/hl]", f"{trend_metric:.2f}", f"[{t_col}]{int(round(t_pct))}%{t_arr}[/{t_col}]")
    return t

def print_symbol_card(sym, price, diff, vals, near, base_signal, norm10, total_raw,
                      trend_mode, bull_now, bear_now, thr, ema_slope, trend_metric,
                      history, phase, prox_buy, prox_neu, prox_sell,
                      sr_info=None, rsi_ob=None, rsi_os=None):
    # Header panel (bold & bright)
    header_line = (
        f"[hl]{sym}[/hl]  @ [title]{price:.6f}[/title]  "
        f"({('[good]' if diff>0 else '[bad]' if diff<0 else '[warn]')}{diff:+.2f}%[/])   "
        f"[hl2]Base[/hl2]=[title]{base_signal}[/title]   "
        f"[hl2]Score[/hl2]=[title]{norm10:.2f}[/title]   "
        f"[hl2]Sum[/hl2]=[title]{total_raw:+.2f}[/title]   "
        f"[hl2]Trend[/hl2]={_fmt_trend_mode(trend_mode)}   "
        f"[hl2]TM[/hl2]=[title]{trend_metric:+.2f}[/title]"
    )
    header_panel = _section_panel("🪟 Snapshot", Align.left(Text.from_markup(header_line)), BOX.get("snapshot","bright_yellow"), box.DOUBLE_EDGE)

    # Cooldowns / trade ban panel
    buy_cd  = _cd_remaining(sym, 'BUY')
    sell_cd = _cd_remaining(sym, 'SELL')
    lo = manager.last_open_at.get(sym); lc = manager.last_close_at.get(sym)
    now = datetime.now(timezone.utc)
    last_evt = lo if lo and (not lc or lo > lc) else lc
    if last_evt:
        rem_ban = manager.pause_delta - (now - last_evt)
        rem_ban_str = str(rem_ban).split('.')[0] if rem_ban > timedelta(0) else "00:00:00"
    else:
        rem_ban_str = "00:00:00"
    cd_line = Text.from_markup(
        f"[info]?  RSI[/]  [good]BUY[/] {buy_cd}  |  [bad]SELL[/] {sell_cd}   *   "
        f"[note]Trade ban[/]: {rem_ban_str}"
    )
    cooldown_panel = _section_panel("⏱ Cooldowns", Align.left(cd_line), BOX.get("cooldowns","bright_magenta"), box.HEAVY)

    # Trend mini panel
    trend_lines = [
        f"{_mini_stat('[hl]mode[/hl]', _fmt_trend_mode(trend_mode), 'title')}",
        f"{_mini_stat('[hl]bull[/hl]', f'{bull_now:.6f}')}",
        f"{_mini_stat('[hl]bear[/hl]', f'{bear_now:.6f}')}",
        f"{_mini_stat('[hl]thr[/hl]',  f'{thr:.6f}')}",
        f"{_mini_stat('[hl]ema_slope[/hl]', f'{ema_slope:.6f}')}",
    ]
    trend_panel = _section_panel("📊 Trend", Align.left(Text.from_markup("\n".join(trend_lines))), BOX.get("trend","bright_cyan"), box.HEAVY)

    # Indicators panel
    indicators_panel = _section_panel("📟 Indicators", _boxed_indicators(vals, near, trend_metric, rsi_ob, rsi_os), BOX.get("indicators","bright_white"), box.HEAVY)

    # Strength panel
    strength = "\n".join([
        "[title]💪 Strength[/title]",
        f"[good]BUY [/good]  {_bar(prox_buy,  width=30, color='good')}",
        f"[warn]NEU [/warn]  {_bar(prox_neu,  width=30, color='warn')}",
        f"[bad]SELL[/bad]  {_bar(prox_sell, width=30, color='bad')}",
    ])
    strength_panel = _section_panel("📏 Proximity", Align.left(Text.from_markup(strength)), BOX.get("proximity","bright_green"), box.HEAVY)

    # SR + Phase + Sparkline panel
    sr_phase_lines = []
    if sr_info:
        H,L,dR,dS = sr_info
        sr_phase_lines.append(f"[hl2]S/R[/hl2]  H=[title]{H:.6f}[/] ({dR:.2f}A)  |  L=[title]{L:.6f}[/] ({dS:.2f}A)")
    if phase:
        sr_phase_lines.append(f"[hl2]Phase[/hl2]: [title]{phase['phase']}[/]   bars:{phase['bars_into']}   med:{phase['median_len']}   (TF {TREND_TF})")
    sr_phase_lines.append(f"[hl2]Price[/hl2]: {sparkline(history)}")
    sr_panel = _section_panel("📐 S/R & Tape", Align.left(Text.from_markup("\n".join(sr_phase_lines))), BOX.get("sr","yellow"), box.HEAVY)

    # Arrange in a full-width grid (no wasted space)
    grid = Table.grid(expand=True, padding=(0,1))
    grid.add_column(ratio=25)
    grid.add_column(ratio=35)
    grid.add_column(ratio=25)
    grid.add_column(ratio=15)
    grid.add_row(trend_panel, indicators_panel, strength_panel, sr_panel)

    # Print the whole symbol card: header + cooldowns + grid
    console.print(header_panel)
    console.print(cooldown_panel)
    console.print(grid)

# ------------------------------------------------------------------------------
# Indicator warm-up for dynamic thresholds
# ------------------------------------------------------------------------------
indicator_history = { s: {'macd': [], 'slope': [], 'ao': []} for s in SYMBOLS }
last_bar_time = { s: None for s in SYMBOLS }

def bootstrap_indicator_history():
    console.print(_section_panel("? Warm-up", Text.from_markup("[info]Bootstrapping indicator warm-up from closed 15m bars...[/info]"),
                                 BOX.get("indicators","bright_white"), box.DOUBLE_EDGE))
    for sym in SYMBOLS:
        try:
            df = fetch_ohlcv(sym, timeframe=ENTRY_TF, limit=BOOTSTRAP_BARS + 50)
            if len(df) == 0:
                console.print(_section_panel(sym, Text.from_markup(f"[warn]No history fetched[/warn]"), BOX.get("pricewarn","yellow"), box.HEAVY))
                continue
            now_naive = pd.Timestamp.utcnow().tz_localize(None)
            tf_sec = public_exchange.parse_timeframe(ENTRY_TF)
            if (now_naive - df['timestamp'].iloc[-1]).total_seconds() < tf_sec:
                df = df.iloc[:-1]
            macd_obj = MACD(df['close'], window_slow=26, window_fast=12, window_sign=9)
            macd_hist = macd_obj.macd_diff()
            slope_series = pd.Series(index=df.index, dtype=float)
            for i in range(len(df)):
                if i >= 9:
                    slope_series.iloc[i] = np.polyfit(np.arange(10), df['close'].iloc[i-9:i+1].values, 1)[0]
            midpoint  = (df['high'] + df['low']) / 2
            ao_full   = midpoint.rolling(5).mean() - midpoint.rolling(34).mean()
            indicator_history[sym]['macd']  = macd_hist.dropna().tail(BOOTSTRAP_BARS).tolist()
            indicator_history[sym]['slope'] = slope_series.dropna().tail(BOOTSTRAP_BARS).tolist()
            indicator_history[sym]['ao']    = ao_full.dropna().tail(BOOTSTRAP_BARS).tolist()
            last_bar_time[sym] = df['timestamp'].iloc[-1]
            console.print(_section_panel(
                f"{sym} warm-up",
                Text.from_markup(
                    f"[good]macd[/]={len(indicator_history[sym]['macd'])}  "
                    f"[good]slope[/]={len(indicator_history[sym]['slope'])}  "
                    f"[good]ao[/]={len(indicator_history[sym]['ao'])}"
                ),
                BOX.get("trend","bright_cyan"),
                box.HEAVY
            ))
        except Exception as e:
            console.print(_section_panel(f"{sym} warm-up", Text.from_markup(f"[bad]Bootstrap failed: {e}[/bad]"),
                                         BOX.get("error","red"), box.HEAVY))

# ------------------------------------------------------------------------------
# Bounce-Reversal detection (SELL?BUY on oversold uptick)
# ------------------------------------------------------------------------------
def _prev_indicators(df):
    if len(df) < 3:
        return None
    dprev = df.iloc[:-1].copy()
    return compute_indicators(dprev)


def detect_bounce_reversal(df, prev_rsi, curr_rsi, vals) -> tuple[bool, str]:
    if not BOUNCE_ENABLE: return (False, "")
    if curr_rsi > BOUNCE_RSI_TH: return (False, "")
    if (curr_rsi - prev_rsi) < BOUNCE_MIN_RSI_DELTA: return (False, "")
    bull_candle = bool(df['close'].iloc[-1] > df['open'].iloc[-1])
    prev = _prev_indicators(df)
    macd_up = ao_up = False
    if prev:
        macd_up = vals['macd'] > prev['macd']
        ao_up   = vals['ao']   > prev['ao']
    confirms = sum([bull_candle, macd_up, ao_up])
    if confirms >= BOUNCE_CONFIRM_MIN and vals['adx'] >= BOUNCE_MIN_ADX:
        reasons = []
        if bull_candle: reasons.append("bull-candle")
        if macd_up:     reasons.append("MACD?")
        if ao_up:       reasons.append("AO?")
        return (True, ", ".join(reasons))
    return (False, "")


def bounce_rejection_signal(df: pd.DataFrame, vals: dict, history: dict, sr_high: float, sr_low: float, dR: float, dS: float, trend_metric: float):
    if len(df) < 30:
        return 'NEUTRAL', 0.0, None, {}

    bb = BollingerBands(close=df['close'], window=20, window_dev=2)
    bb_high = float(bb.bollinger_hband().iloc[-1])
    bb_low = float(bb.bollinger_lband().iloc[-1])
    width = max(bb_high - bb_low, 1e-12)
    price = float(df['close'].iloc[-1])
    bb_pct = max(0.0, min(1.0, (price - bb_low) / width))

    rsi = float(vals.get('rsi', 50.0))
    rsi_slope = float(vals.get('rsi_slope', 0.0))
    ema_cross = float(vals.get('ema_cross', 0.0))
    macd_now = float(vals.get('macd', 0.0))
    ao_now = float(vals.get('ao', 0.0))

    macd_hist = history.get('macd', []) if isinstance(history, dict) else []
    ao_hist = history.get('ao', []) if isinstance(history, dict) else []
    prev_macd = float(macd_hist[-1]) if macd_hist else macd_now
    prev_ao = float(ao_hist[-1]) if ao_hist else ao_now

    long_components = {}
    short_components = {}

    long_components['bb'] = max(0.0, (BOUNCE_BB_LONG_THRESHOLD - bb_pct) / max(BOUNCE_BB_LONG_THRESHOLD, 1e-6)) if bb_pct <= BOUNCE_BB_LONG_THRESHOLD else 0.0
    short_components['bb'] = max(0.0, (bb_pct - BOUNCE_BB_SHORT_THRESHOLD) / max(1.0 - BOUNCE_BB_SHORT_THRESHOLD, 1e-6)) if bb_pct >= BOUNCE_BB_SHORT_THRESHOLD else 0.0

    long_components['rsi'] = max(0.0, (BOUNCE_RSI_LONG_MAX - rsi) / max(BOUNCE_RSI_LONG_MAX - 15.0, 1e-6)) if rsi <= BOUNCE_RSI_LONG_MAX else 0.0
    short_components['rsi'] = max(0.0, (rsi - BOUNCE_RSI_SHORT_MIN) / max(85.0 - BOUNCE_RSI_SHORT_MIN, 1e-6)) if rsi >= BOUNCE_RSI_SHORT_MIN else 0.0

    long_components['rsi_slope'] = max(0.0, rsi_slope / max(BOUNCE_RSI_SLOPE_MIN, 1e-6)) if rsi_slope > 0 else 0.0
    short_components['rsi_slope'] = max(0.0, (-rsi_slope) / max(BOUNCE_RSI_SLOPE_MIN, 1e-6)) if rsi_slope < 0 else 0.0

    long_components['ema_bias'] = max(0.0, (-ema_cross) / max(BOUNCE_EMA_BIAS_SCALE, 1e-6)) if ema_cross < 0 else 0.0
    short_components['ema_bias'] = max(0.0, (ema_cross) / max(BOUNCE_EMA_BIAS_SCALE, 1e-6)) if ema_cross > 0 else 0.0

    macd_delta = macd_now - prev_macd
    ao_delta = ao_now - prev_ao
    if macd_delta > 0 or ao_delta > 0:
        long_components['momentum'] = min(1.0, ((max(0.0, macd_delta) / max(BOUNCE_MOMENTUM_SCALE, 1e-6)) + (max(0.0, ao_delta) / max(BOUNCE_MOMENTUM_SCALE, 1e-6))) / 2.0)
    else:
        long_components['momentum'] = 0.0
    if macd_delta < 0 or ao_delta < 0:
        short_components['momentum'] = min(1.0, ((max(0.0, -macd_delta) / max(BOUNCE_MOMENTUM_SCALE, 1e-6)) + (max(0.0, -ao_delta) / max(BOUNCE_MOMENTUM_SCALE, 1e-6))) / 2.0)
    else:
        short_components['momentum'] = 0.0

    if dS is not None:
        dS_val = float(dS)
        long_components['sr'] = max(0.0, (BOUNCE_SR_MAX_ATR - dS_val) / max(BOUNCE_SR_MAX_ATR, 1e-6)) if dS_val <= BOUNCE_SR_MAX_ATR else 0.0
    else:
        long_components['sr'] = 0.0
    if dR is not None:
        dR_val = float(dR)
        short_components['sr'] = max(0.0, (REJECTION_SR_MAX_ATR - dR_val) / max(REJECTION_SR_MAX_ATR, 1e-6)) if dR_val <= REJECTION_SR_MAX_ATR else 0.0
    else:
        short_components['sr'] = 0.0

    weights = {
        'bb': 2.0,
        'rsi': 2.0,
        'rsi_slope': 1.2,
        'ema_bias': 1.0,
        'momentum': 1.3,
        'sr': 1.5,
    }

    long_score = sum(weights[k] * long_components.get(k, 0.0) for k in weights)
    short_score = sum(weights[k] * short_components.get(k, 0.0) for k in weights)
    diff = long_score - short_score

    direction = 'NEUTRAL'
    note = None
    if diff >= BOUNCE_TRIGGER_SCORE:
        direction = 'BUY'
        note = ', '.join(k for k, v in long_components.items() if v >= 0.55) or 'bounce stack'
    elif diff <= -BOUNCE_TRIGGER_SCORE:
        direction = 'SELL'
        note = ', '.join(k for k, v in short_components.items() if v >= 0.55) or 'rejection stack'

    detail = {
        'weights': weights,
        'long_components': long_components,
        'short_components': short_components,
        'long_score': long_score,
        'short_score': short_score,
        'bb_pct': bb_pct,
        'trend_metric': trend_metric,
    }
    return direction, diff, note, detail

# ------------------------------------------------------------------------------
# Session save/load & CSV logging
# ------------------------------------------------------------------------------
def send_telegram_heartbeat():
    if not telegram_enabled(): return
    total_long  = long_wins + long_losses
    long_wr     = (long_wins / total_long * 100) if total_long else 0.0
    total_sell  = short_wins + short_losses
    sell_wr     = (short_wins / total_sell * 100) if total_sell else 0.0
    overall_pct = (total_pnl / INITIAL_EQUITY) * 100
    opens = []
    for sym, poses in executor.positions.items():
        for i, p in enumerate(poses, 1):
            opens.append(f"{sym}#L{i}: entry={p['entry']:.6f} SL={p['sl']:.6f} TP={p['tp']:.6f}")
    for sym, poses in executor.sells.items():
        for i, p in enumerate(poses, 1):
            opens.append(f"{sym}#S{i}: entry={p['entry']:.6f} SL={p['sl']:.6f} TP={p['tp']:.6f}")
    opens_str = ", ".join(opens) if opens else "none"

    live_line = ""
    if live_snapshot['equity'] is not None:
        usdt_free = live_snapshot['usdt']['free']
        parts = [f"USDT~{usdt_free:.2f}"]
        for s in SYMBOLS:
            asset = s.split('/')[0]
            a = live_snapshot['assets'].get(asset)
            if a:
                parts.append(f"{asset}~{a['free']:.6f}")
        allocs = []
        if live_snapshot['usdt']['pct'] is not None:
            allocs.append(f"USDT {live_snapshot['usdt']['pct']:.1f}%")
        for s in SYMBOLS:
            asset = s.split('/')[0]
            a = live_snapshot['assets'].get(asset)
            if a and a['pct'] is not None:
                allocs.append(f"{asset} {a['pct']:.1f}%")
        live_line = f" | LIVE {' '.join(parts)} | Alloc: {', '.join(allocs)}"

    text = (
        f"❤️ Heartbeat\n"
        f"BUY={counts['BUY']} SELL={counts['SELL']} NEU={counts['NEUTRAL']}\n"
        f"Opens: {opens_str}\n"
        f"MaxOpened={manager.total_opened}\n"
        f"PnL=${total_pnl:.2f} ({overall_pct:+.2f}%)  Fees=${total_fees:.2f}\n"
        f"LongWR={long_wr:.1f}%  SellWR={sell_wr:.1f}%{live_line}"
    )
    try:
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                      json={"chat_id": CHAT_ID, "text": text}, timeout=10)
    except Exception as e:
        console.print(_section_panel("Telegram", Text.from_markup(f"[bad]{e}[/bad]"),
                                     BOX.get("error","red"), box.HEAVY))

def save_session():
    state = {
        'manager_open': manager.open_trades,
        'manager_last_open': manager.last_open_at,
        'manager_last_close': manager.last_close_at,
        'manager_total_opened': manager.total_opened,
        'executor_positions': executor.positions,
        'executor_sells': executor.sells,
        'total_pnl': total_pnl,
        'total_fees': total_fees,
        'long_wins': long_wins,
        'long_losses': long_losses,
        'short_wins': short_wins,
        'short_losses': short_losses,
        'sfp_block': sfp_block,
        'pending_retest': pending_retest,
        'paper_usdt': executor.paper.usdt if executor.paper else None,
        'paper_assets': dict(executor.paper.asset) if executor.paper else None,
        'rsi_cooldown': rsi_cooldown,
    }
    with open(SESSION_FILE, 'wb') as f:
        pickle.dump(state, f)

        # ------------------------------------------------------------------------------
# PATCH: add candle-based trailing method and bind it to OrderExecutor
# Place this block AFTER the OrderExecutor class and BEFORE main()
# ------------------------------------------------------------------------------

def _update_trailing_from_candle(self, sym: str, bar_high: float, bar_low: float):
    """
    Ratchet trailing/BE using the last CLOSED 1m candle extremes.
    LONGS  -> use bar_high as favorable price
    SHORTS -> use bar_low  as favorable price
    """
    if not TRAILING_ENABLED:
        return

    # LONGS - ratchet with candle HIGH
    for pos in self.positions.get(sym, []):
        dist = self._trail_distance(pos, bar_high)
        if dist is None:
            continue
        # Breakeven bump uses favorable price too
        try:
            self._maybe_breakeven_long(sym, pos, bar_high)
        except Exception:
            pass
        # Update best favorable price and desired SL
        if bar_high > pos.get('trail_best', pos['entry']):
            pos['trail_best'] = float(bar_high)
        desired_sl = round_price(sym, pos['trail_best'] - dist)
        if desired_sl > pos['sl']:  # ratchet up only
            old = pos['sl']
            pos['sl'] = desired_sl
            pos['sl_pct'] = (pos['sl'] - pos['entry']) / pos['entry'] * 100.0
            console.print(f"[note]🔧 Trail (1m) {sym} LONG: SL {old:.6f} ? {pos['sl']:.6f} (best={pos['trail_best']:.6f})[/note]")

    # SHORTS - ratchet with candle LOW
    for pos in self.sells.get(sym, []):
        dist = self._trail_distance(pos, bar_low)
        if dist is None:
            continue
        try:
            self._maybe_breakeven_short(sym, pos, bar_low)
        except Exception:
            pass
        if bar_low < pos.get('trail_best', pos['entry']):
            pos['trail_best'] = float(bar_low)
        desired_sl = round_price(sym, pos['trail_best'] + dist)
        if desired_sl < pos['sl']:  # ratchet down only
            old = pos['sl']
            pos['sl'] = desired_sl
            pos['sl_pct'] = (pos['sl'] - pos['entry']) / pos['entry'] * 100.0
            console.print(f"[note]🔧 Trail (1m) {sym} SHORT: SL {old:.6f} ? {pos['sl']:.6f} (best={pos['trail_best']:.6f})[/note]")

# Bind to the class so executor.update_trailing_from_candle(...) exists
OrderExecutor.update_trailing_from_candle = _update_trailing_from_candle


def _reconstruct_open_from_trades(trades_path: str):
    pos_longs = {}
    pos_sells = {}
    if not os.path.exists(trades_path):
        return pos_longs, pos_sells
    try:
        with open(trades_path, 'r', newline='') as f:
            reader = csv.DictReader(f)
            rows = list(reader)
    except Exception:
        return pos_longs, pos_sells
    openL, openS = {}, {}
    for r in rows:
        try:
            sym   = r.get('symbol', '')
            act   = r.get('action', '')
            entry = float(r['entry']) if r.get('entry') else None
            amt   = float(r['amount']) if r.get('amount') else 0.0
            sl    = float(r['sl']) if r.get('sl') else None
            tp    = float(r['tp']) if r.get('tp') else None
        except Exception:
            continue
        target = None
        if entry is not None and amt > 0:
            if act == 'OPEN-SELL':
                target = openS
            elif act == 'OPEN':
                is_probable_short = False
                if tp is not None and tp < entry:
                    is_probable_short = True
                if sl is not None and sl > entry:
                    is_probable_short = True
                target = openS if is_probable_short else openL
            elif act == 'OPEN-BUY':
                target = openL
        if target is not None:
            (target.setdefault(sym, [])).append({'entry': entry, 'amount': amt, 'sl': sl, 'tp': tp})
            continue
        elif act in ('EXIT', 'EXIT-RSI45', 'EXIT-LONG-SL', 'EXIT-LONG-TP'):
            q = openL.get(sym, [])
            if q: q.pop(0)
        elif act in ('EXIT-SELL', 'EXIT-RSI55', 'EXIT-SHORT-SL', 'EXIT-SHORT-TP'):
            q = openS.get(sym, [])
            if q: q.pop(0)
        elif act == 'EXIT-LONG-PARTIAL':
            q = openL.get(sym, [])
            if q:
                q[0]['amount'] = max(0.0, q[0]['amount'] - amt)
                if q[0]['amount'] <= 1e-10:
                    q.pop(0)
        elif act == 'EXIT-SHORT-PARTIAL':
            q = openS.get(sym, [])
            if q:
                q[0]['amount'] = max(0.0, q[0]['amount'] - amt)
                if q[0]['amount'] <= 1e-10:
                    q.pop(0)

    def _finish(qmap):
        out = {}
        for sym, lst in qmap.items():
            finished = []
            for p in lst:
                e, a = p['entry'], p['amount']
                sl = p['sl'] if p['sl'] is not None else e * 0.98
                tp = p['tp'] if p['tp'] is not None else e * 1.02
                finished.append({
                    'entry': e, 'amount': a, 'sl': sl, 'tp': tp,
                    'sl_pct': (sl - e) / e * 100.0,
                    'tp_pct': (tp - e) / e * 100.0,
                    'partial_tp': compute_partial_tp(sym, e, tp),
                    'partial_taken': False,
                })
            if finished:
                out[sym] = finished
        return out

    return _finish(openL), _finish(openS)

def load_session():
    global total_pnl, total_fees, long_wins, long_losses, short_wins, short_losses, sfp_block, pending_retest, rsi_cooldown
    if os.path.exists(SESSION_FILE):
        try:
            with open(SESSION_FILE, 'rb') as f:
                state = pickle.load(f)
            manager.open_trades   = state.get('manager_open', {})
            manager.last_open_at  = state.get('manager_last_open', {})
            manager.last_close_at = state.get('manager_last_close', {})
            manager.total_opened  = state.get('manager_total_opened', 0)
            total_pnl   = state.get('total_pnl', 0.0)
            total_fees  = state.get('total_fees', 0.0)
            long_wins   = state.get('long_wins', 0)
            long_losses = state.get('long_losses', 0)
            short_wins  = state.get('short_wins', 0)
            short_losses= state.get('short_losses', 0)
            sfp_block.update(state.get('sfp_block', {}))
            pending_retest.update(state.get('pending_retest', {}))
            rsi_cooldown = state.get('rsi_cooldown', {})
            console.print(_section_panel("Session", Text.from_markup("[good]Loaded previous session state[/good]"),
                                         BOX.get("trend","bright_cyan"), box.HEAVY))
        except Exception as e:
            console.print(_section_panel("Session", Text.from_markup(f"[bad]Failed to load: {e}[/bad]"),
                                         BOX.get("error","red"), box.HEAVY))

    rebuilt_pos, rebuilt_sell = _reconstruct_open_from_trades(TRADES_FILE)
    executor.positions = rebuilt_pos
    executor.sells     = rebuilt_sell

    manager.open_trades = {}
    for sym, lst in executor.positions.items():
        if lst: manager.open_trades[sym] = manager.open_trades.get(sym, 0) + len(lst)
    for sym, lst in executor.sells.items():
        if lst: manager.open_trades[sym] = manager.open_trades.get(sym, 0) + len(lst)

    for sym in list(manager.last_open_at.keys()):
        manager.last_open_at[sym] = datetime.now(timezone.utc) - manager.pause_delta
    for sym in list(manager.last_close_at.keys()):
        manager.last_close_at[sym] = datetime.now(timezone.utc) - manager.pause_delta

    save_session()

def log_signal(symbol, signal, score_norm, score_sum, price):
    ts = datetime.now(timezone.utc).isoformat()
    with open(SIGNAL_FILE, 'a', newline='') as f:
        csv.writer(f).writerow([ts, symbol, signal, f"{score_norm:.2f}", f"{score_sum:.2f}", f"{price:.8f}"])

def log_signal_plus(symbol, signal, acted, score_norm, score_sum, price,
                    trend_mode, trend_metric, phase, cooldown,
                    bounce_intensity=None, block_reason=None, counter_trend=False):
    ts = datetime.now(timezone.utc).isoformat()
    with open(SIGNAL_FILE_PLUS, 'a', newline='') as f:
        csv.writer(f).writerow([
            ts, symbol, signal, acted, f"{score_norm:.2f}", f"{score_sum:.2f}", f"{price:.8f}",
            trend_mode, f"{trend_metric:.4f}", (phase['phase'] if phase else 'unknown'),
            ('yes' if cooldown else 'no'),
            (f"{bounce_intensity:.4f}" if bounce_intensity is not None else ''),
            (block_reason or ''),
            ('yes' if counter_trend else 'no')
        ])

def init_phoenix_state():
    if not args.phoenix:
        return None
    if not HAVE_PHOENIX:
        console.print(_section_panel("Phoenix", Text.from_markup("[bad]Requested --phoenix but module not available[/bad]"),
                                      BOX.get("error","red"), box.DOUBLE_EDGE))
        sys.exit(1)
    cfg = phoenix.ConfigLoader.load(args.phoenix_config)
    cfg['symbols'] = SYMBOLS
    if not cfg.get('timeframes'):
        cfg['timeframes'] = ['3m', '15m', '1h']
    cfg['base_timeframe'] = cfg.get('base_timeframe') or cfg['timeframes'][0]
    cfg['exchange'] = public_exchange.id
    assembler = phoenix.MultiTimeframeAssembler(cfg, fetcher=None)
    strategy = phoenix.PhoenixStrategy(cfg['strategy'])
    lookback = max(120, args.phoenix_lookback)
    state = {
        'cfg': cfg,
        'assembler': assembler,
        'strategy': strategy,
        'timeframes': cfg['timeframes'],
        'base_tf': cfg['base_timeframe'],
        'lookback': lookback,
        'warned': {}
    }
    console.print(_section_panel(
        "Phoenix",
        Text.from_markup(f"[good]Using Phoenix multi-timeframe signals ({', '.join(cfg['timeframes'])})[/good]"),
        BOX.get("trend", "bright_cyan"), box.DOUBLE_EDGE
    ))
    return state

def compute_phoenix_signal(sym: str, state: dict):
    frames = {}
    assembler = state['assembler']
    base_tf = state['base_tf']
    limit = min(max(state['lookback'], 150), 720)
    for tf in state['timeframes']:
        try:
            bars = safe_fetch_ohlcv(sym, timeframe=tf, limit=limit)
        except Exception as exc:
            return None, f"{tf} fetch failed: {exc}"
        if not bars:
            return None, f"{tf} fetch returned no data"
        df = pd.DataFrame(bars, columns=['timestamp','open','high','low','close','volume'])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        df = df.set_index('timestamp')
        frames[tf] = assembler._annotate(df, tf)
    if base_tf not in frames:
        return None, f"missing base TF {base_tf}"
    base = frames[base_tf].copy()
    base.columns = [f"{col}_{base_tf}" if col not in ('close','open','high','low','volume') else col for col in base.columns]
    merged = base
    for tf, ft in frames.items():
        if tf == base_tf:
            continue
        merged = merged.join(ft.add_suffix(f"_{tf}"), how='left')
    merged = merged.ffill().dropna()
    if merged.empty:
        return None, "insufficient merged data"
    row = merged.iloc[-1]
    sig = state['strategy'].score_row(row, state['timeframes'])
    return sig, None

# NEW helper (item 6): consistent fee estimate for opens (taker fee default 0.10%)
def estimate_taker_fee_usd(sym: str, qty: float, price: float, taker: float | None = None) -> float:
    # Use the global FEE_RATE by default; allow optional override via 'taker'
    rate = (FEE_RATE if taker is None else float(taker))
    return float(qty) * float(price) * float(rate)
# patched to accept fee_override for OPEN logs
def log_trade(symbol, action, entry, exit_price, sl, tp, amount, pnl, side, fee_override=None):
    global total_pnl, total_fees, long_wins, long_losses, short_wins, short_losses
    pnl_usd = pnl
    action_to_log = action
    if action == 'OPEN' and side == 'SELL':
        action_to_log = 'OPEN-SELL'
    elif action == 'OPEN' and side == 'BUY':
        action_to_log = 'OPEN'
    else:
        action_to_log = action

    if exit_price is not None:
        if side == 'SELL':
            pnl_pct = (entry - exit_price) / entry * 100.0
        else:
            pnl_pct = (exit_price - entry) / entry * 100.0
    else:
        pnl_pct = 0.0
    fee_basis = exit_price if exit_price is not None else entry
    fee = fee_override if (fee_override is not None) else ((fee_basis * amount) * FEE_RATE)
    total_pnl += pnl_usd
    total_fees += fee

    is_partial_exit = 'PARTIAL' in action
    if action.startswith('EXIT') and not is_partial_exit:
        if side == 'BUY':
            if pnl_usd > 0: long_wins += 1
            elif pnl_usd < 0: long_losses += 1
        elif side == 'SELL':
            if pnl_usd > 0: short_wins += 1
            elif pnl_usd < 0: short_losses += 1

    ts_dt = datetime.now(timezone.utc)
    ts = ts_dt.isoformat()
    with open(TRADES_FILE, 'a', newline='') as f:
        writer = csv.writer(f)
        writer.writerow([
            ts, symbol, action_to_log,
            f"{entry:.8f}",
            f"{exit_price:.8f}" if exit_price is not None else '',
            f"{sl:.8f}", f"{tp:.8f}",
            f"{amount:.8f}",
            f"{pnl_usd:.8f}",
            f"{pnl_pct:.2f}",
            f"{fee:.8f}"
        ])
        f.flush(); os.fsync(f.fileno())
    perf_guard.record(symbol, side, action_to_log, pnl_usd, ts_dt)
    save_session()
# ------------------------------------------------------------------------------
# Equity reconcile & rebalance
# ------------------------------------------------------------------------------
def reconcile_equity(price_map=None):
    if not args.live:
        return
    try:
        bal = live_exchange.fetch_balance()
        usdt_total = float(((bal.get('USDT') or {}).get('total') or 0.0))
        usdt_free  = float(((bal.get('USDT') or {}).get('free')  or 0.0))
        price_map = price_map or safe_fetch_prices(SYMBOLS)
        assets_info = {}
        total_value = usdt_total
        for sym in SYMBOLS:
            asset = sym.split('/')[0]
            qty_total = float(((bal.get(asset) or {}).get('total') or 0.0))
            qty_free  = float(((bal.get(asset) or {}).get('free')  or 0.0))
            px  = price_map.get(sym) or safe_fetch_price(sym) or 0.0
            val = qty_total * float(px)
            total_value += val
            assets_info[asset] = {'total': qty_total, 'free': qty_free, 'price': float(px), 'value': val, 'pct': None}
        usdt_val = usdt_total
        live_snapshot['equity'] = max(total_value, 0.0)
        live_snapshot['usdt'] = {'total': usdt_total, 'free': usdt_free, 'value': usdt_val,
                                 'pct': (usdt_val / total_value * 100.0) if total_value > 0 else None}
        for asset, info in assets_info.items():
            info['pct'] = (info['value'] / total_value * 100.0) if total_value > 0 else None
        live_snapshot['assets'] = assets_info

        alloc_usdt = TARGET_ALLOC.get('USDT', 0.0)
        alloc_asset1 = TARGET_ALLOC.get('ASSET1', 0.0)
        alloc_asset2 = TARGET_ALLOC.get('ASSET2', 0.0)
        equity = live_snapshot['equity']
        tgt_usdt_v = equity * alloc_usdt
        asset1 = SYMBOLS[0].split('/')[0]
        asset2 = SYMBOLS[1].split('/')[0]
        px1 = assets_info.get(asset1, {}).get('price', 0.0) or 0.0
        px2 = assets_info.get(asset2, {}).get('price', 0.0) or 0.0
        tgt1_val = equity * alloc_asset1
        tgt2_val = equity * alloc_asset2
        tgt1_qty = (tgt1_val / px1) if px1 > 0 else 0.0
        tgt2_qty = (tgt2_val / px2) if px2 > 0 else 0.0
        live_snapshot['target'] = {
            'USDT_value': tgt_usdt_v,
            asset1 + '_qty': tgt1_qty,
            asset1 + '_value': tgt1_val,
            asset2 + '_qty': tgt2_qty,
            asset2 + '_value': tgt2_val,
        }
        executor.equity = equity
        parts = [f"[hl2]USDT free[/hl2]~[title]{usdt_free:.2f}[/] ([title]{live_snapshot['usdt']['pct']:.1f}%[/])"]
        for sym in SYMBOLS:
            a = sym.split('/')[0]; info = assets_info.get(a)
            if info:
                parts.append(f"{a}~{info['free']:.6f} (~${info['value']:.2f}, {info['pct']:.1f}%)")
        tgt_line = (
            f"🎯 Target USDT~${tgt_usdt_v:.2f} * "
            f"{asset1}~{tgt1_qty:.6f} (~${tgt1_val:.2f}) * "
            f"{asset2}~{tgt2_qty:.6f} (~${tgt2_val:.2f})"
        )
        console.print(_section_panel("💰 Equity",
                                     Align.left(Text.from_markup("  ".join(parts) + "  |  " + tgt_line)),
                                     BOX.get("equity","bright_blue"), box.DOUBLE_EDGE))
    except Exception as e:
        console.print(_section_panel("💰 Equity", Text.from_markup(f"[warn]Reconcile failed: {e}[/warn]"),
                                     BOX.get("pricewarn","yellow"), box.DOUBLE_EDGE))

def maybe_rebalance(price_map=None):
    if not REBALANCE_ENABLED:
        return
    if REBALANCE_ONLY_WHEN_FLAT and not strategy_is_flat():
        console.print(_section_panel("? Rebalance", Text.from_markup("[warn]Skipped: strategy has open trades[/warn]"),
                                     BOX.get("pricewarn","yellow"), box.HEAVY))
        return

    if live_snapshot['equity'] is None:
        return
    equity = float(live_snapshot['equity'])
    if equity <= 0:
        return

    assets = [s.split('/')[0] for s in SYMBOLS]
    if len(assets) < 2:
        return
    a1, a2 = assets[0], assets[1]
    targets_pct = {'USDT': TARGET_ALLOC.get('USDT', 0.0), a1: TARGET_ALLOC.get('ASSET1', 0.0), a2: TARGET_ALLOC.get('ASSET2', 0.0)}

    usdt_pct = (live_snapshot['usdt']['pct'] or 0.0) / 100.0
    cur_pct = {'USDT': usdt_pct}
    for a in (a1, a2):
        info = live_snapshot['assets'].get(a)
        cur_pct[a] = (info.get('pct', 0.0) or 0.0) / 100.0 if info else 0.0

    deviations = {k: cur_pct.get(k, 0.0) - targets_pct.get(k, 0.0) for k in targets_pct}
    if all(abs(d) < REBALANCE_DEVIATION for d in deviations.values()):
        return

    price_map = price_map or safe_fetch_prices(SYMBOLS)
    usdt_free = float(live_snapshot['usdt']['free'] or 0.0)
    usdt_buy_budget = usdt_free * (BUY_FUNDS_BUFFER if REBALANCE_USE_BUFFERS else 1.0)

    for a, sym in ((a1, SYMBOLS[0]), (a2, SYMBOLS[1])):
        info = live_snapshot['assets'].get(a)
        if not info: continue
        dev = deviations.get(a, 0.0)
        if dev <= -REBALANCE_DEVIATION: continue
        if dev < REBALANCE_DEVIATION:   continue
        px = price_map.get(sym) or info.get('price') or safe_fetch_price(sym)
        if not px or px <= 0: continue
        target_val = equity * targets_pct[a]
        cur_val = float(info['value'])
        sell_val = max(0.0, cur_val - target_val)
        free_qty = float(info.get('free', 0.0)) * (SELL_FUNDS_BUFFER if REBALANCE_USE_BUFFERS else 1.0)
        qty = min(free_qty, sell_val / px)
        if qty * px >= REBALANCE_MIN_ORDER_USD:
            if executor.rebalance_market(sym, 'SELL', qty, px_hint=px):
                usdt_buy_budget += qty * px

    for a, sym in ((a1, SYMBOLS[0]), (a2, SYMBOLS[1])):
        info = live_snapshot['assets'].get(a, {})
        dev = deviations.get(a, 0.0)
        if dev >= REBALANCE_DEVIATION: continue
        if dev > -REBALANCE_DEVIATION: continue
        px = price_map.get(sym) or info.get('price') or safe_fetch_price(sym)
        if not px or px <= 0: continue
        target_val = equity * targets_pct[a]
        cur_val = float(info.get('value', 0.0))
        need_val = max(0.0, target_val - cur_val)
        buy_val = min(need_val, usdt_buy_budget)
        qty = buy_val / px
        if qty * px >= REBALANCE_MIN_ORDER_USD:
            if executor.rebalance_market(sym, 'BUY', qty, px_hint=px):
                usdt_buy_budget -= qty * px

# ------------------------------------------------------------------------------
# Trend helpers (downsample, phase/mode, metrics)
# ------------------------------------------------------------------------------
def _seconds_to_pandas_freq(sec: int) -> str:
    if sec % 86400 == 0: return f"{sec // 86400}D"
    if sec % 3600 == 0:  return f"{sec // 3600}H"
    if sec % 60 == 0:    return f"{sec // 60}min"
    return f"{sec}s"

def _best_base_tf(trend_sec: int) -> tuple[str, int]:
    if trend_sec % 3600 == 0: return '1h', 3600
    for tf, sec in (('15m',900),('5m',300),('3m',180),('1m',60)):
        if trend_sec % sec == 0: return tf, sec
    return '1m', 60

def get_trend_df(sym, trend_tf='2h', updates_per_bar=1, limit_base_max=2000, min_needed_trend_bars=60):
    now_naive = pd.Timestamp.utcnow().tz_localize(None)
    trend_sec = public_exchange.parse_timeframe(trend_tf)
    freq_str  = _seconds_to_pandas_freq(trend_sec)
    base_tf, base_sec = _best_base_tf(trend_sec)
    per_trend  = max(1, trend_sec // base_sec)
    target_trend_bars = max(min_needed_trend_bars, 120)
    limit_base = min(limit_base_max, per_trend * target_trend_bars)
    dfb = fetch_ohlcv(sym, timeframe=base_tf, limit=limit_base)
    if len(dfb) == 0:
        return dfb
    if (now_naive - dfb['timestamp'].iloc[-1]).total_seconds() < base_sec:
        dfb = dfb.iloc[:-1]
        if len(dfb) == 0:
            return dfb
    dft = (
        dfb.set_index('timestamp')
           .resample(freq_str, label='right', closed='right')
           .agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'})
           .dropna(how='any').reset_index()
    )
    bar_start = now_naive.floor(freq_str)
    elapsed   = now_naive - bar_start
    right_cap = bar_start
    if updates_per_bar >= 2 and elapsed >= pd.Timedelta(seconds=trend_sec/2):
        right_cap = bar_start + pd.Timedelta(seconds=trend_sec)
    dft = dft[dft['timestamp'] <= right_cap]
    if len(dft) < min_needed_trend_bars:
        try:
            dfn = fetch_ohlcv(sym, timeframe=trend_tf, limit=min_needed_trend_bars + 50)
            if len(dfn):
                last_ts = dfn['timestamp'].iloc[-1]
                if (now_naive - last_ts).total_seconds() < trend_sec:
                    dfn = dfn.iloc[:-1]
                if len(dfn): dft = dfn
        except Exception:
            pass
    return dft

def trend_mode_from_bull_bear(df_trend, ema_window=13, smooth=5, atr_window=14, thr_atr_mult=0.5):
    if len(df_trend) < max(ema_window, atr_window) + max(smooth, 5):
        return 'neutral', 0.0, 0.0, 0.0, 0.0, 0.0
    ema = EMAIndicator(df_trend['close'], window=ema_window).ema_indicator()
    ema_tail = ema.tail(10).values
    x = np.arange(len(ema_tail))
    ema_slope = np.polyfit(x, ema_tail, 1)[0] if len(ema_tail) >= 2 else 0.0
    bull = df_trend['high'] - ema
    bear = df_trend['low']  - ema
    if smooth and len(bull) >= smooth:
        bull = bull.rolling(smooth).mean()
        bear = bear.rolling(smooth).mean()
    atr_series = AverageTrueRange(
        high=df_trend['high'], low=df_trend['low'], close=df_trend['close'], window=atr_window
    ).average_true_range()
    atr = float(atr_series.iloc[-1]) if not pd.isna(atr_series.iloc[-1]) else 0.0
    thr = atr * thr_atr_mult
    bull_now = float(bull.iloc[-1]) if not pd.isna(bull.iloc[-1]) else 0.0
    bear_now = float(bear.iloc[-1]) if not pd.isna(bear.iloc[-1]) else 0.0
    if ema_slope > 0 and bull_now > thr:
        mode = 'buy'
    elif ema_slope < 0 and bear_now < -thr:
        mode = 'sell'
    else:
        mode = 'neutral'
    if thr <= 0:
        trend_metric = 0.0
    else:
        bullish_prox = bull_now / thr
        bearish_prox = -bear_now / thr
        trend_metric = bullish_prox if ema_slope >= 0 else -bearish_prox
    trend_metric = max(-1.0, min(1.0, float(trend_metric)))
    return mode, bull_now, bear_now, thr, ema_slope, trend_metric

def compute_trend_modes_series(df_trend, ema_window=13, smooth=5, atr_window=14):
    if len(df_trend) < 40: return []
    ema = EMAIndicator(df_trend['close'], window=ema_window).ema_indicator()
    atr = AverageTrueRange(df_trend['high'], df_trend['low'], df_trend['close'], window=atr_window).average_true_range()
    bull = (df_trend['high'] - ema).rolling(smooth).mean() if smooth else (df_trend['high'] - ema)
    bear = (df_trend['low']  - ema).rolling(smooth).mean() if smooth else (df_trend['low']  - ema)
    modes = []
    for i in range(len(df_trend)):
        if i < max(ema_window, atr_window, smooth, 10):
            modes.append('neutral'); continue
        ema_tail = ema.iloc[max(0, i-9):i+1].values
        x = np.arange(len(ema_tail))
        ema_slope = np.polyfit(x, ema_tail, 1)[0] if len(ema_tail) >= 2 else 0.0
        thr = (atr.iloc[i] if not pd.isna(atr.iloc[i]) else 0.0) * 0.25
        bull_now = float(bull.iloc[i]) if not pd.isna(bull.iloc[i]) else 0.0
        bear_now = float(bear.iloc[i]) if not pd.isna(bear.iloc[i]) else 0.0
        if ema_slope > 0 and bull_now > thr: modes.append('buy')
        elif ema_slope < 0 and bear_now < -thr: modes.append('sell')
        else: modes.append('neutral')
    return modes

def trend_phase_summary(df_trend):
    modes = compute_trend_modes_series(df_trend)
    if not modes:
        return {'phase': 'unknown', 'bars_into': 0, 'median_len': 0, 'last_flip_ts': None, 'run_type': 'neutral'}
    runs, last, length = [], modes[0], 1
    for m in modes[1:]:
        if m == last: length += 1
        else: runs.append((last, length)); last, length = m, 1
    runs.append((last, length))
    idx = len(runs) - 1
    while idx >= 0 and runs[idx][0] == 'neutral': idx -= 1
    if idx < 0:
        return {'phase': 'neutral', 'bars_into': runs[-1][1], 'median_len': 0, 'last_flip_ts': None, 'run_type': 'neutral'}
    run_type, bars_into = runs[idx]
    hist = [l for (t,l) in runs[:idx] if t == run_type]
    median_len = int(np.median(hist)) if hist else 0
    if median_len == 0:
        phase = 'early' if bars_into <= 2 else 'mature'
    else:
        frac = bars_into / max(1, median_len)
        phase = 'early' if frac <= 0.33 else 'mature' if frac <= 0.66 else 'late'
    last_flip_ts = df_trend['timestamp'].iloc[-bars_into] if bars_into > 0 else None
    return {'phase': phase, 'bars_into': bars_into, 'median_len': median_len, 'last_flip_ts': last_flip_ts, 'run_type': run_type}

# ------------------------------------------------------------------------------
# Trailing Stop (add-on) - optional R-based monkey patch of exit logic
# ------------------------------------------------------------------------------
TRAIL_ACTIVATE_R      = 1.0
TRAIL_DISTANCE_R      = 0.8
TRAIL_LOCK_PROFIT_R   = 0.2
TRAIL_STEP_MIN_PCT    = 0.05

def _exit_positions_with_trailing(sym_executor, sym, prev_rsi, curr_rsi):
    """
    R-based trailing variant of exit_positions. Applied only if TRAIL_R_IN_EXIT_ENABLED=True.
    Leaves the tick-level trailing (update_trailing) untouched; avoid enabling both unless intentional.
    """
    current = safe_fetch_price(sym)
    if current is None:
        current = _last_price.get(sym)
    if current is None:
        if USE_STALE_PRICE_FOR_DISPLAY and (sym in _last_price) and (time.time() - _last_price_ts.get(sym, 0) <= STALE_PRICE_TTL):
            console.print(f"[warn]Using cached price to display {sym}; skipping exits due to network[/warn]")
        else:
            console.print(f"[warn]Price unavailable for exits on {sym}[/warn]")
        return

    def _trail_long(pos):
        if not TRAILING_ENABLED:
            return
        if '_init_sl' not in pos:
            pos['_init_sl'] = pos['sl']
            pos['_r'] = max(1e-12, pos['entry'] - pos['_init_sl'])
            pos['trail_active'] = False
        r = pos.get('_r', max(1e-12, pos['entry'] - pos['sl']))
        if r <= 0: return
        if not pos.get('trail_active', False) and (current - pos['entry']) >= TRAIL_ACTIVATE_R * r:
            pos['trail_active'] = True
        if not pos['trail_active']: return
        desired = max(pos['sl'], current - TRAIL_DISTANCE_R * r, pos['entry'] + TRAIL_LOCK_PROFIT_R * r)
        desired = round_price(sym, desired)
        min_step = pos['entry'] * (TRAIL_STEP_MIN_PCT / 100.0)
        if desired - pos['sl'] >= max(min_step, 0.0):
            old = pos['sl']; pos['sl'] = desired
            pos['sl_pct'] = (pos['sl'] - pos['entry']) / pos['entry'] * 100.0
            console.print(f"[note]Trail ? LONG {sym}: SL {old:.6f} ? {pos['sl']:.6f}[/note]")

    def _trail_short(pos):
        if not TRAILING_ENABLED:
            return
        if '_init_sl' not in pos:
            pos['_init_sl'] = pos['sl']
            pos['_r'] = max(1e-12, pos['_init_sl'] - pos['entry'])
            pos['trail_active'] = False
        r = pos.get('_r', max(1e-12, pos['sl'] - pos['entry']))
        if r <= 0: return
        if not pos.get('trail_active', False) and (pos['entry'] - current) >= TRAIL_ACTIVATE_R * r:
            pos['trail_active'] = True
        if not pos['trail_active']: return
        desired = min(pos['sl'], current + TRAIL_DISTANCE_R * r, pos['entry'] - TRAIL_LOCK_PROFIT_R * r)
        desired = round_price(sym, desired)
        min_step = pos['entry'] * (TRAIL_STEP_MIN_PCT / 100.0)
        if pos['sl'] - desired >= max(min_step, 0.0):
            old = pos['sl']; pos['sl'] = desired
            pos['sl_pct'] = (pos['sl'] - pos['entry']) / pos['entry'] * 100.0
            console.print(f"[note]Trail ? SHORT {sym}: SL {old:.6f} ? {pos['sl']:.6f}[/note]")

    # LONGs
    for pos in list(sym_executor.positions.get(sym, [])):
        _trail_long(pos)
        hit_sl    = current <= pos['sl']
        hit_tp    = current >= pos['tp']
        rsi_cross = (prev_rsi >= RSI_LONG_EXIT_LEVEL and curr_rsi < RSI_LONG_EXIT_LEVEL)
        if hit_sl or hit_tp or rsi_cross:
            if sym_executor.live:
                try: sym_executor.api.create_market_sell_order(sym, pos['amount'])
                except Exception as e: console.print(f"[warn]Skipping long exit order for {sym}: {e}[/warn]")
            pnl = (current - pos['entry']) * pos['amount']
            action = 'EXIT-RSI45' if rsi_cross else 'EXIT'
            if rsi_cross: _cd_record(sym, 'BUY')
            log_trade(sym, action, pos['entry'], current, pos['sl'], pos['tp'], pos['amount'], pnl, side='BUY')
            sym_executor.equity += pnl
            if not sym_executor.live:
                base = sym.split('/')[0]
                sym_executor.paper.usdt -= current * pos['amount']
                sym_executor.paper.asset[base] += pos['amount']
            sym_executor.positions[sym].remove(pos)
            manager.record_close(sym)
            pct = (current - pos['entry']) / pos['entry'] * 100.0
            console.print(f"[bad]{action} LONG {sym} @ {current:.6f} PnL:{pnl:.4f} ({pct:+.2f}%)[/bad]")

    # SHORTs
    for pos in list(sym_executor.sells.get(sym, [])):
        _trail_short(pos)
        hit_sl    = current >= pos['sl']
        hit_tp    = current <= pos['tp']
        rsi_cross = (prev_rsi <= RSI_SHORT_EXIT_LEVEL and curr_rsi > RSI_SHORT_EXIT_LEVEL)
        if hit_sl or hit_tp or rsi_cross:
            if sym_executor.live:
                try: sym_executor.api.create_market_buy_order(sym, pos['amount'])
                except Exception as e: console.print(f"[warn]Skipping sell exit order for {sym}: {e}[/warn]")
            pnl = (pos['entry'] - current) * pos['amount']
            action = 'EXIT-RSI55' if rsi_cross else 'EXIT-SELL'
            if rsi_cross: _cd_record(sym, 'SELL')
            log_trade(sym, action, pos['entry'], current, pos['sl'], pos['tp'], pos['amount'], pnl, side='SELL')
            sym_executor.equity += pnl
            if not sym_executor.live:
                base = sym.split('/')[0]
                cost = current * pos['amount']
                sym_executor.paper.usdt -= cost
                sym_executor.paper.asset[base] += pos['amount']
            sym_executor.sells[sym].remove(pos)
            manager.record_close(sym)
            pct = (pos['entry'] - current) / pos['entry'] * 100.0
            console.print(f"[info]{action} SELL {sym} @ {current:.6f} PnL:{pnl:.4f} ({pct:+.2f}%)[/info]")

# Apply optional monkey patch only when enabled
if TRAIL_R_IN_EXIT_ENABLED:
    OrderExecutor.exit_positions = lambda self, sym, prev_rsi, curr_rsi: _exit_positions_with_trailing(self, sym, prev_rsi, curr_rsi)

# ------------------------------------------------------------------------------
# Main loop + heartbeat UI + shutdown hooks
# ------------------------------------------------------------------------------
def main():
    global first_run, counts, loop_count

    if telegram_enabled():
        console.print(_section_panel("📣 Telegram", Text.from_markup("[good]Heartbeats enabled[/good]"),
                                     BOX.get("heartbeat","bright_magenta"), box.HEAVY))
    else:
        console.print(_section_panel("📣 Telegram", Text.from_markup("[warn]Disabled - set TELEGRAM_TOKEN & TELEGRAM_CHAT_ID[/warn]"),
                                     BOX.get("pricewarn","yellow"), box.HEAVY))

    # NEW: preflight symbol validation (item 4)
    preflight_validate_symbols(SYMBOLS)

    price_history = {s: [] for s in SYMBOLS}

    load_session()
    perf_guard.bootstrap_from_trades(TRADES_FILE)
    bootstrap_indicator_history()
    phoenix_state = init_phoenix_state()
    last_telegram = 0

    while True:
        loop_count += 1
        try:
            price_map = safe_fetch_prices(SYMBOLS) or {}
        except Exception as e:
            console.print(_section_panel("? Prices", Text.from_markup(f"[warn]Map fetch failed: {e}[/warn]"),
                                         BOX.get("pricewarn","yellow"), box.HEAVY))
            price_map = {}

        any_near = False

        for sym in SYMBOLS:
            try:
                # Core TF analytics (5m by default)
                bars = safe_fetch_ohlcv(sym, timeframe=ENTRY_TF, limit=120)
                df   = pd.DataFrame(bars, columns=['timestamp','open','high','low','close','volume'])
                df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')

                price = price_map.get(sym) or safe_fetch_price(sym)
                if price is None:
                    if USE_STALE_PRICE_FOR_DISPLAY and (sym in _last_price) and (time.time() - _last_price_ts.get(sym, 0) <= STALE_PRICE_TTL):
                        console.print(_section_panel("? Price", Text.from_markup(f"[warn]Using cached price for {sym}; skipping trade actions this tick[/warn]"),
                                                     BOX.get("pricewarn","yellow"), box.HEAVY))
                        price = _last_price[sym]
                    else:
                        console.print(_section_panel("? Price", Text.from_markup(f"[warn]No fresh price for {sym}; skipping[/warn]"),
                                                     BOX.get("pricewarn","yellow"), box.HEAVY))
                        continue

                price_history[sym].append(price); price_history[sym] = price_history[sym][-120:]
                diff  = (df['close'].iloc[-1] - df['close'].iloc[-2]) / (df['close'].iloc[-2] + 1e-12) * 100

                vals = compute_indicators(df)

                # update dynamic history once per closed bar
                bar_end = df['timestamp'].iloc[-1]
                new_bar = (last_bar_time[sym] is None) or (bar_end != last_bar_time[sym])
                if new_bar:
                    # grow sigma buffers
                    indicator_history[sym]['macd'].append(vals['macd'])
                    indicator_history[sym]['slope'].append(vals['slope'])
                    indicator_history[sym]['ao'].append(vals['ao'])
                    for k in ('macd','slope','ao'):
                        indicator_history[sym][k] = indicator_history[sym][k][-max(TH_WINDOW*2, 1200):]
                    last_bar_time[sym] = bar_end
                    # decay SFP/retest windows
                    if sym in sfp_block:
                        sfp_block[sym]['bars_left'] -= 1
                        if sfp_block[sym]['bars_left'] <= 0: sfp_block.pop(sym, None)
                    if sym in pending_retest:
                        pending_retest[sym]['bars_left'] -= 1
                        if pending_retest[sym]['bars_left'] <= 0: pending_retest.pop(sym, None)

                # 🔄 NEW: 1-minute candle-based trailing BEFORE any exit checks
                # Use the last CLOSED 1m bar (captures micro-wicks).
                try:
                    bars_1m = safe_fetch_ohlcv(sym, timeframe='1m', limit=2)
                    if bars_1m and len(bars_1m) >= 1:
                        d1 = pd.DataFrame(bars_1m, columns=['timestamp','open','high','low','close','volume'])
                        bar_high = float(d1['high'].iloc[-1])
                        bar_low  = float(d1['low'].iloc[-1])
                        # Ratchet trailing + BE using candle extremes
                        executor.update_trailing_from_candle(sym, bar_high, bar_low)
                except Exception as e:
                    console.print(f"[warn]1m candle-trailing failed for {sym}: {e}[/warn]")

                # Trend DF + metrics
                df_trend = get_trend_df(sym, TREND_TF, updates_per_bar=TREND_UPDATES_PER_BAR)
                phase = trend_phase_summary(df_trend) if len(df_trend) else None
                trend_mode, bull_now, bear_now, thr, ema_slope, trend_metric = trend_mode_from_bull_bear(df_trend) if len(df_trend) else ('neutral',0,0,0,0,0)
                TM = float(trend_metric)

                regime = classify_regime(df, vals['adx'])

                # Structure detections
                sfp_side, sfp_level = detect_sfp(df, lookback=SFP_LOOKBACK_BARS, atr=vals['atr'])
                if new_bar and sfp_side:
                    sfp_block[sym] = {'side': sfp_side, 'bars_left': SFP_BLOCK_BARS, 'level': float(sfp_level)}

                choch = choch_signal(df)
                br_dir, br_level, br_two = donchian_breakout(df, n=DONCHIAN_N, atr=vals['atr'], k=DONCHIAN_K_ATR)

                # SR info
                sr_high, sr_low, dR, dS = distance_to_sr(df, lookback=SFP_LOOKBACK_BARS, atr=vals['atr'])

                # RSI state for exits & bounce context
                rsi_series = RSIIndicator(df['close'], window=14).rsi()
                prev_rsi = float(rsi_series.iloc[-2]) if len(rsi_series) >= 2 else float(rsi_series.iloc[-1])
                curr_rsi = float(vals['rsi'])
                if not first_run:
                    executor.exit_positions(sym, prev_rsi, curr_rsi)

                # Bounce scoring & signal generation
                bounce_dir = bounce_note = bounce_detail = None
                bounce_diff = 0.0
                phoenix_signal = None
                if phoenix_state:
                    phoenix_signal, phoenix_err = compute_phoenix_signal(sym, phoenix_state)
                    if phoenix_err:
                        last_warn = phoenix_state['warned'].get(sym)
                        if last_warn != phoenix_err:
                            console.print(_section_panel(
                                "Phoenix",
                                Text.from_markup(f"[warn]{sym}: {phoenix_err}[/warn]"),
                                BOX.get("pricewarn", "yellow"), box.HEAVY
                            ))
                            phoenix_state['warned'][sym] = phoenix_err
                    else:
                        phoenix_state['warned'].pop(sym, None)
                if phoenix_signal:
                    bounce_detail = phoenix_signal.reason or 'phoenix'
                    if phoenix_signal.action == 'LONG':
                        bounce_dir = 'BUY'
                        bounce_diff = max(0.05, phoenix_signal.strength) * BOUNCE_SCORE_RANGE
                        bounce_note = 'phoenix-long'
                    elif phoenix_signal.action == 'SHORT':
                        bounce_dir = 'SELL'
                        bounce_diff = -max(0.05, phoenix_signal.strength) * BOUNCE_SCORE_RANGE
                        bounce_note = 'phoenix-short'
                    else:
                        bounce_dir = 'NEUTRAL'
                        bounce_note = 'phoenix-flat'
                if bounce_dir is None:
                    bounce_dir, bounce_diff, bounce_note, bounce_detail = bounce_rejection_signal(
                        df, vals, indicator_history[sym], sr_high, sr_low, dR, dS, TM
                    )

                norm10_base, total_raw, ths = score_indicators_for_final(vals, indicator_history[sym])
                total_raw = bounce_diff
                norm10_base = max(0.0, min(10.0, 5.0 + (bounce_diff / max(BOUNCE_SCORE_RANGE, 1e-6)) * 5.0))
                norm10_adj = norm10_base

                buy_strength, sell_strength, near = aggregate_proximity(vals, ths, trend_metric=TM)
                prox_buy  = buy_strength * 100.0
                prox_sell = sell_strength * 100.0
                prox_neu  = max(0.0, (1.0 - max(buy_strength, sell_strength)) * 100.0)

                intended = 'NEUTRAL'
                acted_note = None
                if bounce_dir == 'BUY':
                    intended = 'BUY'
                    acted_note = f"bounce ({bounce_note})" if bounce_note else 'bounce'
                elif bounce_dir == 'SELL':
                    intended = 'SELL'
                    acted_note = f"rejection ({bounce_note})" if bounce_note else 'rejection'
                acted = intended
                no_open_reason = None

                bounce_intensity = min(1.0, abs(bounce_diff) / max(BOUNCE_SCORE_RANGE, 1e-6))
                risk_mult = 0.65 + 0.45 * bounce_intensity
                counter_trend_intent = (
                    acted in ('BUY', 'SELL')
                    and ((acted == 'BUY' and TM < 0) or (acted == 'SELL' and TM > 0))
                )

                # Dedicated guard for counter-trend bounce plays (use recent stats)
                if (
                    BOUNCE_COUNTERTREND_GUARD and acted_note and acted in ('BUY', 'SELL')
                    and counter_trend_intent and TM != 0
                ):
                    tm_mag = abs(TM)
                    sr_gap = dS if acted == 'BUY' else dR
                    sr_gap_val = float(sr_gap) if sr_gap is not None else None
                    sr_ok = (sr_gap_val is not None) and (sr_gap_val <= BOUNCE_CT_MAX_SR_ATR)
                    intensity_ok = bounce_intensity >= BOUNCE_CT_MIN_INTENSITY
                    if tm_mag >= BOUNCE_CT_VETO_TM and (not sr_ok or not intensity_ok):
                        if no_open_reason is None:
                            sr_txt = f"{sr_gap_val:.2f} ATR" if sr_gap_val is not None else "n/a"
                            no_open_reason = (
                                f"counter-trend bounce rejected (trend_metric={TM:.2f}, SR={sr_txt}, "
                                f"intensity={bounce_intensity:.2f})"
                            )
                        acted = 'NEUTRAL'
                    elif tm_mag >= BOUNCE_CT_PREMIUM_TM and not (sr_ok and intensity_ok):
                        if no_open_reason is None:
                            sr_txt = f"{sr_gap_val:.2f} ATR" if sr_gap_val is not None else "n/a"
                            no_open_reason = (
                                f"counter-trend bounce lacks confluence (trend_metric={TM:.2f}, SR={sr_txt}, "
                                f"intensity={bounce_intensity:.2f})"
                            )
                        acted = 'NEUTRAL'
                    else:
                        if tm_mag >= BOUNCE_CT_PREMIUM_TM:
                            risk_mult *= BOUNCE_CT_RISK_SCALE

                # Soft trend counter-trend premium / veto
                if acted_note is None and acted in ('BUY','SELL') and TM != 0:
                    same_side = ((acted == 'BUY' and TM > 0) or (acted == 'SELL' and TM < 0))
                    if not same_side:
                        if abs(TM) >= TM_VETO_STRONG:
                            if no_open_reason is None: no_open_reason = "counter-trend veto (trend_metric too strong)"
                            acted = 'NEUTRAL'
                        elif abs(TM) >= TM_PREMIUM_LO:
                            rsi_ok = (acted == 'BUY' and vals['rsi'] <= 60) or (acted == 'SELL' and vals['rsi'] >= 40)
                            sr_ok  = (acted == 'BUY' and dR >= 0.35) or (acted == 'SELL' and dS >= 0.35)
                            thresh_ok = (norm10_adj >= BUY_TH_CT) if acted=='BUY' else (norm10_adj <= SELL_TH_CT)
                            if not (thresh_ok and rsi_ok and sr_ok):
                                if no_open_reason is None: no_open_reason = "counter-trend premium not met (threshold/RSI/SR)"
                                acted = 'NEUTRAL'

                # Dynamic RSI reversals guard
                ob_dyn, os_dyn = dynamic_rsi_thresholds(vals['adx'], TM)
                if acted == 'SELL' and vals['rsi'] >= ob_dyn:
                    if not rsi_reversal_permit('SELL', vals['rsi'], vals['rsi_ema'], vals['rsi_slope'],
                                               ob_dyn, os_dyn, TM, dR, dS):
                        if no_open_reason is None: no_open_reason = "RSI reversal not permitted (SELL)"
                        acted = 'NEUTRAL'
                if acted == 'BUY' and vals['rsi'] <= os_dyn:
                    if not rsi_reversal_permit('BUY', vals['rsi'], vals['rsi_ema'], vals['rsi_slope'],
                                               ob_dyn, os_dyn, TM, dR, dS):
                        if no_open_reason is None: no_open_reason = "RSI reversal not permitted (BUY)"
                        acted = 'NEUTRAL'

                # SFP blocks (unless bounce)
                blk = sfp_block.get(sym)
                if blk and acted_note is None:
                    if blk['side'] == 'bullish' and acted == 'SELL':
                        if no_open_reason is None: no_open_reason = "SFP block (bullish)"
                        acted = 'NEUTRAL'
                    if blk['side'] == 'bearish' and acted == 'BUY':
                        if no_open_reason is None: no_open_reason = "SFP block (bearish)"
                        acted = 'NEUTRAL'

                # ChoCH requirement (unless bounce)
                if acted_note is None:
                    if acted == 'SELL' and choch != 'bear_break':
                        if no_open_reason is None: no_open_reason = "ChoCH not satisfied (need bear_break)"
                        acted = 'NEUTRAL'
                    if acted == 'BUY'  and choch != 'bull_break':
                        if no_open_reason is None: no_open_reason = "ChoCH not satisfied (need bull_break)"
                        acted = 'NEUTRAL'

                # Stronger trend alignment (unless strong Donchian+volume)
                bs_strong, _atr_b, _vz = breakout_strength(
                    df, atr_mult=(1.4 if regime=='range' else 1.2), vol_z=(2.0 if regime=='range' else 1.5)
                )
                if acted_note is None:
                    if acted == 'SELL' and TM > -0.15:
                        if not (br_dir == 'down' and br_two and bs_strong):
                            if no_open_reason is None: no_open_reason = "trend alignment insufficient for SELL"
                            acted = 'NEUTRAL'
                    if acted == 'BUY' and TM < +0.15:
                        if not (br_dir == 'up' and br_two and bs_strong):
                            if no_open_reason is None: no_open_reason = "trend alignment insufficient for BUY"
                            acted = 'NEUTRAL'

                # Donchian retest pending (unless validated)
                pend = pending_retest.get(sym)
                if acted_note is None and pend and pend['bars_left'] > 0:
                    tol = RETEST_TOL_ATR * vals['atr']
                    row = df.iloc[-1]
                    close = float(row['close'])
                    if pend['dir'] == 'down' and acted == 'SELL':
                        upper_wick = row['high'] - max(row['open'], row['close'])
                        if (abs(close - pend['level']) <= tol and
                            upper_wick >= 0.4*vals['atr'] and
                            close < pend['level'] - 0.1*vals['atr'] ):
                            pending_retest.pop(sym, None)
                        else:
                            if no_open_reason is None: no_open_reason = "Donchian retest not validated (SELL)"
                            acted = 'NEUTRAL'
                    elif pend['dir'] == 'up' and acted == 'BUY':
                        lower_wick = min(row['open'], row['close']) - row['low']
                        if (abs(close - pend['level']) <= tol and
                            lower_wick >= 0.4*vals['atr'] and
                            close > pend['level'] + 0.1*vals['atr'] ):
                            pending_retest.pop(sym, None)
                        else:
                            if no_open_reason is None: no_open_reason = "Donchian retest not validated (BUY)"
                            acted = 'NEUTRAL'

                # S/R no-trade zone (unless bounce)
                if acted_note is None:
                    if min(dR, dS) < SR_NO_TRADE_ATR:
                        if no_open_reason is None: no_open_reason = f"too close to S/R (<{SR_NO_TRADE_ATR:.2f} ATR)"
                        acted = 'NEUTRAL'

                # Post-impulse cool-off
                if acted_note is None:
                    if acted == 'SELL' and post_impulse_block(df, 'SELL'):
                        if no_open_reason is None: no_open_reason = "post-impulse cool-off (SELL)"
                        acted = 'NEUTRAL'
                    if acted == 'BUY'  and post_impulse_block(df, 'BUY'):
                        if no_open_reason is None: no_open_reason = "post-impulse cool-off (BUY)"
                        acted = 'NEUTRAL'

                # RSI state gate
                if acted_note is None and acted in ('BUY','SELL'):
                    if rsi_recent_cross_block(df, acted, TM, br_dir, bs_strong, bars=RSI_CROSS_BARS):
                        if no_open_reason is None: no_open_reason = "RSI state gate (recent cross)"
                        acted = 'NEUTRAL'

                # 🛡️ Opposite-side hedging guard (also enforced inside executor)
                if NO_HEDGE and acted in ('BUY','SELL'):
                    if acted == 'BUY' and executor.has_open_side(sym, 'SELL'):
                        if no_open_reason is None: no_open_reason = "anti-hedge: open short exists"
                        acted = 'NEUTRAL'
                    elif acted == 'SELL' and executor.has_open_side(sym, 'BUY'):
                        if no_open_reason is None: no_open_reason = "anti-hedge: open long exists"
                        acted = 'NEUTRAL'

                # RSI cooldown (unless bounce and bypass=true)
                if acted in ('BUY', 'SELL'):
                    if not (BOUNCE_BYPASS_COOLDOWN and acted == 'BUY' and acted_note):
                        if not _cd_allows(sym, acted, curr_rsi):
                            if no_open_reason is None:
                                d = rsi_cooldown.get(sym, {})
                                until = d.get(acted)
                                until_s = until.isoformat() if until else "active"
                                no_open_reason = f"RSI cooldown active until {until_s}"
                            acted = 'NEUTRAL'


                # Execute or explain NO-OPEN
                counts[acted] += 1
                opened = False
                if acted == 'BUY' and ENABLE_BUY:
                    if manager.can_open(sym):
                        guard_reason = perf_guard.block_reason(sym, 'BUY')
                        if guard_reason:
                            console.print(_section_panel("NO-OPEN", Text.from_markup(f"[warn]{sym} BUY: {guard_reason}[/warn]"),
                                                         BOX.get("pricewarn","yellow"), box.HEAVY))
                        else:
                            guard_scale = perf_guard.risk_multiplier(sym, 'BUY')
                            if acted_note:
                                console.print(_section_panel("?? Bounce",
                                    Text.from_markup(
                                        f"[note]SELL ? BUY[/note] on [hl]{sym}[/hl] (RSI={curr_rsi:.1f}; {acted_note}); "
                                        f"SLx={BOUNCE_SL_ATR_MULT}, TPx={BOUNCE_TP_ATR_MULT}"
                                    ),
                                    BOX.get("cooldowns","bright_magenta"), box.HEAVY))
                                long_risk = guard_scale * risk_mult * (RISK_LONG_SCALE_COUNTER if TM < 0 else RISK_LONG_SCALE_ALIGN)
                                executor.buy(sym, vals['atr'], price,
                                             sl_mult=BOUNCE_SL_ATR_MULT, tp_mult=BOUNCE_TP_ATR_MULT,
                                             note="BUY-BOUNCE", risk_mult=long_risk)
                            else:
                                long_risk = guard_scale * risk_mult * (RISK_LONG_SCALE_COUNTER if TM < 0 else 1.0)
                                executor.buy(sym, vals['atr'], price, risk_mult=long_risk)
                            opened = True
                    else:
                        reason = manager.cannot_open_reason(sym) or "capacity/cooldown"
                        console.print(_section_panel("NO-OPEN", Text.from_markup(f"[warn]{sym} BUY: {reason}[/warn]"),
                                                     BOX.get("pricewarn","yellow"), box.HEAVY))

                elif acted == 'SELL' and ENABLE_SELL:
                    if manager.can_open(sym):
                        guard_reason = perf_guard.block_reason(sym, 'SELL')
                        if guard_reason:
                            console.print(_section_panel("NO-OPEN", Text.from_markup(f"[warn]{sym} SELL: {guard_reason}[/warn]"),
                                                         BOX.get("pricewarn","yellow"), box.HEAVY))
                        else:
                            sell_scale = perf_guard.risk_multiplier(sym, 'SELL')
                            executor.sell(sym, vals['atr'], price, risk_mult=risk_mult * sell_scale)
                            opened = True
                    else:
                        reason = manager.cannot_open_reason(sym) or "capacity/cooldown"
                        console.print(_section_panel("NO-OPEN", Text.from_markup(f"[warn]{sym} SELL: {reason}[/warn]"),
                                                     BOX.get("pricewarn","yellow"), box.HEAVY))

                elif acted == 'NEUTRAL' and intended in ('BUY','SELL'):
                    console.print(_section_panel("NO-OPEN",
                        Text.from_markup(f"[warn]{sym} {intended}: {no_open_reason or 'gates not satisfied'}[/warn]"),
                        BOX.get("pricewarn","yellow"), box.HEAVY))

                # Logs & BOXED print
                base_dir = 'BUY' if norm10_base >= BUY_TH_BASE else 'SELL' if norm10_base <= SELL_TH_BASE else 'NEUTRAL'
                log_signal(sym, base_dir, norm10_base, total_raw, price)
                acted_out = f"{acted}-BOUNCE" if acted_note else acted
                phase_out = phase or {'phase':'unknown'}
                cd_block = not _cd_allows(sym, acted if acted in ('BUY','SELL') else 'BUY', curr_rsi)
                log_signal_plus(
                    sym, base_dir, acted_out, norm10_adj, total_raw, price,
                    trend_mode, TM, phase_out, cd_block,
                    bounce_intensity=bounce_intensity,
                    block_reason=no_open_reason,
                    counter_trend=counter_trend_intent
                )

                print_symbol_card(sym, price, diff, vals, near, base_dir, norm10_adj, total_raw,
                                  trend_mode, bull_now, bear_now, thr, ema_slope, TM,
                                  price_history[sym], phase_out,
                                  prox_buy, prox_neu, prox_sell,
                                  sr_info=(sr_high, sr_low, dR, dS),
                                  rsi_ob=ob_dyn, rsi_os=os_dyn)

                # Faster polling if SL/TP near
                def _near(any_positions):
                    for p in any_positions:
                        sl_prox = abs(price - p['sl']) / price
                        tp_prox = abs(price - p['tp']) / price
                        if min(sl_prox, tp_prox) <= NEAR_PCT: return True
                    return False
                if _near(executor.positions.get(sym, [])) or _near(executor.sells.get(sym, [])):
                    any_near = True

            except Exception as e:
                console.print(_section_panel("? Error", Text.from_markup(f"[bad]{sym}: {e}[/bad]"),
                                             BOX.get("error","red"), box.DOUBLE_EDGE))
                continue

        first_run = False

        # ❤️ Heartbeat - colorful with sub-boxes (+ clock)
        total_long = long_wins + long_losses
        long_wr = (long_wins / total_long * 100) if total_long else 0.0
        total_sell = short_wins + short_losses
        sell_wr = (short_wins / total_sell * 100) if total_sell else 0.0
        overall_pnl_pct = (total_pnl / INITIAL_EQUITY) * 100

        long_lines = []
        for s, poses in executor.positions.items():
            for i, p in enumerate(poses, 1):
                long_lines.append(
                    f"[good]LONG[/] [hl]{s}[/] #{i}  entry={p['entry']:.6f}  "
                    f"SL={p['sl']:.6f} ({p['sl_pct']:+.2f}%)  "
                    f"TP={p['tp']:.6f} ({p['tp_pct']:+.2f}%)  "
                    f"Val=${p['entry'] * p['amount']:.2f}"
                )
        short_lines = []
        for s, poses in executor.sells.items():
            for i, p in enumerate(poses, 1):
                short_lines.append(
                    f"[bad]SHORT[/] [hl]{s}[/] #{i}  entry={p['entry']:.6f}  "
                    f"SL={p['sl']:.6f} ({p['sl_pct']:+.2f}%)  "
                    f"TP={p['tp']:.6f} ({p['tp_pct']:+.2f}%)  "
                    f"Val=${p['entry'] * p['amount']:.2f}"
                )

        longs_panel = _section_panel("📈 Longs", Align.left(Text.from_markup("\n".join(long_lines) if long_lines else "none")),
                                     BOX.get("longs","bright_green"), box.HEAVY_HEAD)
        shorts_panel = _section_panel("📉 Shorts", Align.left(Text.from_markup("\n".join(short_lines) if short_lines else "none")),
                                      BOX.get("shorts","bright_red"), box.HEAVY_HEAD)

        # Live line
        live_line = ""
        if live_snapshot['equity'] is not None:
            parts = [f"USDT~{live_snapshot['usdt']['free']:.2f} ({live_snapshot['usdt']['pct']:.1f}%)"]
            for s in SYMBOLS:
                asset = s.split('/')[0]
                info = live_snapshot['assets'].get(asset)
                if info:
                    parts.append(f"{asset}~{info['free']:.6f} (~${info['value']:.2f}, {info['pct']:.1f}%)")
            asset1 = SYMBOLS[0].split('/')[0]; asset2 = SYMBOLS[1].split('/')[0]
            tgt = live_snapshot.get('target', {})
            tgt_line = f"Target: USDT ${tgt.get('USDT_value',0):.2f}; {asset1} {tgt.get(asset1+'_qty',0):.6f}; {asset2} {tgt.get(asset2+'_qty',0):.6f}"
            live_line = f"{'  '.join(parts)}  |  {tgt_line}"

        stats_line = Text.from_markup(
            f"[good]BUY[/]={counts['BUY']}   [bad]SELL[/]={counts['SELL']}   [warn]NEU[/]={counts['NEUTRAL']}   "
            f"[hl2]MaxOpened[/hl2]=[title]{manager.total_opened}[/]   "
            f"[hl2]PnL[/hl2]=[title]${total_pnl:.2f} ({overall_pnl_pct:+.2f}%)[/]   "
            f"[hl2]Fees[/hl2]=${total_fees:.2f}   "
            f"[hl2]LongWR[/hl2]={long_wr:.1f}%   [hl2]SellWR[/hl2]={sell_wr:.1f}%"
        )
        if live_line:
            stats_line.append("\n" + live_line)

        now_local = datetime.now().astimezone()
        now_utc   = datetime.now(timezone.utc)
        heart = '❤️' if (loop_count % 2) == 0 else '💜'
        clock_line = Text.from_markup(
            f"{heart} [hl2]{now_local.strftime('%Y-%m-%d %H:%M:%S %Z')}[/]  "
            f"([muted]{now_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}[/])  *  "
            f"[note]loop[/]: {loop_count}"
        )

        hb_grid = Table.grid(expand=True, padding=(0,1))
        hb_grid.add_column(ratio=50)
        hb_grid.add_column(ratio=50)
        hb_grid.add_row(longs_panel, shorts_panel)

        hb_body = Table.grid(expand=True)
        hb_body.add_row(stats_line)
        hb_body.add_row(clock_line)
        hb_body.add_row(hb_grid)

        console.print(_section_panel("❤️ Heartbeat", hb_body, BOX.get("heartbeat","bright_magenta"), box.DOUBLE_EDGE))

        if telegram_enabled() and (time.time() - last_telegram >= 15*60):
            send_telegram_heartbeat()
            last_telegram = time.time()

        if (loop_count % RECONCILE_EVERY_N_LOOPS) == 0:
            reconcile_equity(price_map)
            maybe_rebalance(price_map)

        time.sleep(NEAR_POLL_S if any_near else POLL_S)

def shutdown(*_):
    console.print(_section_panel("⏻ Shutdown", Text.from_markup("[bad]Saving session & exiting...[/bad]"),
                                 BOX.get("error","red"), box.DOUBLE_EDGE))
    save_session()
    sys.exit(0)

signal.signal(signal.SIGINT, shutdown)
signal.signal(signal.SIGTERM, shutdown)

# ------------------------------------------------------------------------------
# Entrypoint
# ------------------------------------------------------------------------------
if __name__ == '__main__':
    executor = OrderExecutor(live_exchange, args.live, INITIAL_EQUITY)
    main()





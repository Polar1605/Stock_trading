"""
Entry point for automated nightly trading.
Task Scheduler runs this via start_trading.bat.

Flow: start gateway → Selenium login → run trading logic → shut down gateway
"""

import sys
import json
import sqlite3
import logging
import datetime as dt
from pathlib import Path

# --- Logging (set up before any project imports so all modules inherit it) ---
LOG_DIR = Path(__file__).parent / "logs"
LOG_DIR.mkdir(exist_ok=True)
_log_file = LOG_DIR / f"trading_{dt.date.today()}.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    handlers=[
        logging.FileHandler(_log_file, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger(__name__)
logging.getLogger("WDM").setLevel(logging.WARNING)

# --- Project imports (after logging is configured) ---
import pandas as pd
from dotenv import load_dotenv
load_dotenv()

from gateway_login import start_gateway, login_ibkr, shutdown_gateway
from LLM_logic import LLM_trader
from Broker import (
    confirmstatus,
    JSON_pass,
    place_market_order,
    get_price,
    get_held_positions,
    account_id,
    watchlist,
    Quantity,
)

DB_PATH = Path(__file__).parent / "Database.db"

KNOWN_TABLES = {"GPT_5", "GPT_5_mini", "claude_sonnet_4_6", "claude_opus_4_8"}


def _log_and_trade(cursor, table, ticker, cols, price, ibkr_avg_costs):
    side     = cols["action"]
    avg_cost = ibkr_avg_costs.get(ticker)
    pnl      = (price - avg_cost) * Quantity if side == "SELL" and avg_cost is not None else None
    pnl_str = f"${pnl:.2f}" if pnl is not None else "n/a"
    log.info(f"  [{table}] {side} {Quantity}x {ticker} @ ${price:.2f}  (pnl≈{pnl_str})")
    place_market_order(account_id, watchlist[ticker], side, price, Quantity)
    cursor.execute(
        f"INSERT INTO {table} "
        "(ticker, action, reasoning, risk_posture, signal_alignment, profitloss, date) "
        "VALUES (?,?,?,?,?,?,?)",
        (
            ticker,
            side,
            json.dumps(cols["reasoning"]),
            cols["risk_posture"],
            json.dumps(cols["signal_alignment"]),
            pnl,
            dt.datetime.now(),
        ),
    )


def run_trading_session():
    log.info("=" * 60)
    log.info(f"Trading session started — {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S SGT')}")

    # 1. Start the IBKR gateway and log in
    start_gateway()
    login_ibkr()

    # 2. Confirm the API is live
    confirmstatus()

    # 3. Gather market data and get decisions from all LLMs
    log.info("Fetching market data and indicators...")
    payload = JSON_pass()
    held = get_held_positions(account_id) or []
    ibkr_avg_costs = {p["ticker"]: p["avg_cost"] for p in held}
    log.info("Sending data to LLMs for trade decisions...")
    all_decisions = LLM_trader(payload)
    # all_decisions = {"gpt-5": {"AAPL": {...}, ...}, "gpt-5-mini": {...}, ...}

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    # 4. Execute trades per LLM independently and log to each model's table
    for table, decisions in all_decisions.items():
        if table not in KNOWN_TABLES:
            log.warning(f"Unknown table key '{table}' from LLM response, skipping")
            continue

        df     = pd.DataFrame.from_dict(decisions, orient="index")
        trades = df[df["action"].isin(["BUY", "SELL"])]

        if trades.empty:
            log.info(f"[{table}] No trades today — all HOLD / NOT_BUY")
            cursor.execute(
                f"INSERT INTO {table} "
                "(ticker, action, reasoning, risk_posture, signal_alignment, profitloss, date) "
                "VALUES (?,?,?,?,?,?,?)",
                (None, None, None, None, None, None, dt.datetime.now()),
            )
        else:
            for ticker, cols in trades.iterrows():
                price = get_price(ticker)
                _log_and_trade(cursor, table, ticker, cols, price, ibkr_avg_costs)

    conn.commit()
    conn.close()
    log.info("Trading session completed successfully")
    log.info("=" * 60)


def main():
    try:
        run_trading_session()
    except Exception:
        log.exception("Trading session FAILED — see traceback above")
        sys.exit(1)
    finally:
        shutdown_gateway()


if __name__ == "__main__":
    main()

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
    account_id,
    watchlist,
    Quantity,
)

DB_PATH = Path(__file__).parent / "Database.db"


def run_trading_session():
    log.info("=" * 60)
    log.info(f"Trading session started — {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S SGT')}")

    # 1. Start the IBKR gateway and log in
    start_gateway()
    login_ibkr()

    # 2. Confirm the API is live
    confirmstatus()

    # 3. Gather market data and get the LLM decision
    log.info("Fetching market data and indicators...")
    payload = JSON_pass()
    log.info("Sending data to LLM for trade decisions...")
    raw = LLM_trader(payload)
    decisions = json.loads(raw)

    df = pd.DataFrame.from_dict(decisions, orient="index")
    trades = df[df["action"].isin(["BUY", "SELL"])]

    # 4. Execute trades and log to DB
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    if trades.empty:
        log.info("LLM decision: no trades today — all HOLD / NOT_BUY")
        cursor.execute(
            "INSERT INTO LLM_TRADES "
            "(ticker, action, reasoning, risk_posture, signal_alignment, profitloss, date) "
            "VALUES (?,?,?,?,?,?,?)",
            (None, None, None, None, None, None, dt.datetime.now()),
        )
    else:
        for ticker, cols in trades.iterrows():
            conid  = watchlist[ticker]
            price  = get_price(ticker)
            side   = cols["action"]
            pnl    = (cols["avg_cost"] - price) * Quantity

            log.info(f"  {side} {Quantity}x {ticker} @ ${price:.2f}  (avg_cost=${cols['avg_cost']}, pnl≈${pnl:.2f})")
            place_market_order(account_id, conid, side, price, Quantity)

            cursor.execute(
                "INSERT INTO LLM_TRADES "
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

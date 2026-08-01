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

KNOWN_TABLES = {"GPT_5", "GPT_5_mini", "claude_sonnet_4_6", "claude_opus_4_8"}


def _ensure_price_column(cursor):
    """Each LLM table needs its own execution-price history to compute its own cost basis
    (see _get_llm_position) — IBKR's account-level avg_cost is blended across all 4 LLMs."""
    for table in KNOWN_TABLES:
        try:
            cursor.execute(f"ALTER TABLE {table} ADD COLUMN price REAL")
        except sqlite3.OperationalError:
            pass  # column already exists


def _get_llm_position(cursor, table, ticker):
    """This LLM's own (quantity, weighted-avg cost) for ticker, replayed from its own trade
    log only — never mixed with the other 3 LLMs' trades on the same ticker or with IBKR's
    account-blended figures."""
    cursor.execute(
        f"SELECT action, price FROM {table} WHERE ticker = ? AND price IS NOT NULL ORDER BY date ASC",
        (ticker,),
    )
    qty, cost = 0, 0.0
    for action, trade_price in cursor.fetchall():
        if action == "BUY":
            cost += trade_price * Quantity
            qty += Quantity
        elif action == "SELL" and qty > 0:
            avg = cost / qty
            cost -= avg * Quantity
            qty -= Quantity
    avg_cost = cost / qty if qty > 0 else None
    return qty, avg_cost


def _get_llm_held_positions(cursor, table):
    """This LLM's own shadow Held_positions, to send to that LLM only — not IBKR's blended
    account view, which mixes in whatever the other 3 LLMs are doing."""
    positions = []
    for ticker in watchlist:
        qty, avg_cost = _get_llm_position(cursor, table, ticker)
        if qty > 0:
            positions.append({"ticker": ticker, "quantity": qty, "avg_cost": avg_cost})
    return positions or None


def _log_and_trade(cursor, table, ticker, cols, price):
    side = cols["action"]
    qty, avg_cost = _get_llm_position(cursor, table, ticker)

    if side == "SELL" and qty < Quantity:
        log.warning(
            f"  [{table}] SELL {ticker} skipped — this LLM's own shadow position is only "
            f"{qty} shares (needs {Quantity}); refusing to sell another LLM's shares"
        )
        return

    log.info(f"  [{table}] {side} {Quantity}x {ticker} @ ~${price:.2f} — submitting")

    try:
        result = place_market_order(account_id, watchlist[ticker], side, price, Quantity)
    except RuntimeError as e:
        log.warning(f"  [{table}] {side} {ticker} rejected by broker, skipping: {e}")
        return

    # Only a fill is a trade. Recording anything else is what let the ledger drift to
    # 50 phantom AAPL shares against a real position of zero.
    if result["status"] != "Filled":
        log.warning(
            f"  [{table}] {side} {Quantity}x {ticker} NOT recorded — order "
            f"{result['order_id']} ended as {result['status']} "
            f"(filled {result['filled_qty']:g}/{Quantity}). Ledger left unchanged."
        )
        return

    if result["filled_qty"] != Quantity:
        log.error(
            f"  [{table}] {side} {ticker} PARTIALLY filled "
            f"({result['filled_qty']:g}/{Quantity}) — not recorded. The ledger assumes a "
            f"fixed lot of {Quantity}, so this needs manual reconciliation."
        )
        return

    # Book the price IBKR actually executed at, not the quote we guessed when submitting.
    price = result["fill_price"] if result["fill_price"] is not None else price

    pnl = (price - avg_cost) * Quantity if side == "SELL" and avg_cost is not None else None
    pnl_str = f"${pnl:.2f}" if pnl is not None else "n/a"
    log.info(f"  [{table}] {side} {Quantity}x {ticker} FILLED @ ${price:.2f}  (pnl~{pnl_str})")

    cursor.execute(
        f"INSERT INTO {table} "
        "(ticker, action, reasoning, risk_posture, signal_alignment, profitloss, price, date) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (
            ticker,
            side,
            json.dumps(cols["reasoning"]),
            cols["risk_posture"],
            json.dumps(cols["signal_alignment"]),
            pnl,
            price,
            dt.datetime.now(),
        ),
    )
    cursor.connection.commit()


def run_trading_session():
    log.info("=" * 60)
    log.info(f"Trading session started — {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S SGT')}")

    # 1. Start the IBKR gateway and log in
    start_gateway()
    login_ibkr()

    # 2. Confirm the API is live
    confirmstatus()

    # 3. Gather market data (shared) and each LLM's own shadow positions (not shared)
    log.info("Fetching market data and indicators...")
    base_payload = JSON_pass()

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    _ensure_price_column(cursor)

    held_by_model = {table: _get_llm_held_positions(cursor, table) for table in KNOWN_TABLES}

    log.info("Sending data to LLMs for trade decisions...")
    all_decisions = LLM_trader(base_payload, held_by_model)
    # all_decisions = {"gpt-5": {"AAPL": {...}, ...}, "gpt-5-mini": {...}, ...}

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
            cursor.connection.commit()
        else:
            for ticker, cols in trades.iterrows():
                price = get_price(ticker)
                if price is None:
                    log.warning(f"  [{table}] {cols['action']} {ticker} skipped — no price data available")
                    continue
                _log_and_trade(cursor, table, ticker, cols, price)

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

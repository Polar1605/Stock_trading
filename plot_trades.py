"""Plot per-model trading performance from Database.db.

Schema, as written by orchestrator.py:
  - one table per model (see TABLES) instead of the single old LLM_TRADES table
  - a row with ticker IS NULL is a "no trades today" heartbeat, one per model per session;
    those rows are the only record of which days the bot actually ran
  - profitloss is *realized* P&L, set only on SELL rows that closed against a known cost
    basis — BUY rows carry NULL, so an open position contributes nothing to the curve
  - price is the fill price IBKR reported, used to replay each model's own cost basis
"""

import argparse
import sqlite3
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd

from Broker import Quantity

DB_PATH = Path(__file__).parent / "Database.db"

TABLES = {
    "GPT-5":         "GPT_5",
    "GPT-5 Mini":    "GPT_5_mini",
    "Claude Sonnet": "claude_sonnet_4_6",
    "Claude Opus":   "claude_opus_4_8",
}

# Keyed by model so a model that has not traded yet keeps its colour instead of
# shifting everyone else's along.
COLORS = {
    "GPT-5":         "steelblue",
    "GPT-5 Mini":    "darkorange",
    "Claude Sonnet": "green",
    "Claude Opus":   "crimson",
}


def load_model(connection, table):
    df = pd.read_sql_query(
        f"SELECT ticker, action, profitloss, price, date FROM {table} ORDER BY date ASC",
        connection,
        parse_dates=["date"],
    )
    df["date"] = df["date"].dt.normalize()
    df["profitloss"] = pd.to_numeric(df["profitloss"], errors="coerce").fillna(0.0)
    return df


def cumulative_realized(df, session_dates):
    """Realized P&L to date, on the shared session timeline so every model's line spans
    the same x-range — including models with no trades at all (flat $0)."""
    trades = df[df["ticker"].notna()]
    daily = trades.groupby("date")["profitloss"].sum()
    return daily.reindex(session_dates, fill_value=0.0).cumsum()


def open_positions(df):
    """This model's still-open lots, replayed from its own fills only — the same
    weighted-average walk orchestrator._get_llm_position does."""
    books = {}
    for _, row in df[df["price"].notna()].iterrows():
        qty, cost = books.get(row["ticker"], (0, 0.0))
        if row["action"] == "BUY":
            qty += Quantity
            cost += row["price"] * Quantity
        elif row["action"] == "SELL" and qty > 0:
            avg = cost / qty
            qty -= Quantity
            cost -= avg * Quantity
        books[row["ticker"]] = (qty, cost)
    return {t: (q, c / q) for t, (q, c) in books.items() if q > 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=Path(__file__).parent / "trade_performance.png")
    parser.add_argument("--no-show", action="store_true", help="save the chart without opening a window")
    args = parser.parse_args()

    connection = sqlite3.connect(DB_PATH)
    try:
        frames = {label: load_model(connection, table) for label, table in TABLES.items()}
    finally:
        connection.close()

    all_dates = pd.DatetimeIndex(
        sorted({d for df in frames.values() for d in df["date"]})
    )
    if all_dates.empty:
        print("No sessions recorded yet — nothing to plot.")
        return

    fig, axes = plt.subplots(2, 1, figsize=(14, 11))
    fig.suptitle("LLM Trade Performance by Model", fontsize=16, fontweight="bold")

    # --- Top: cumulative realized P&L per model ---
    ax1 = axes[0]
    for label, df in frames.items():
        curve = cumulative_realized(df, all_dates)
        ax1.plot(curve.index, curve.values, label=label, color=COLORS[label], linewidth=2)

    ax1.axhline(0, color="gray", linewidth=0.8, linestyle="--")
    ax1.set_title("Cumulative realized P&L (open positions excluded)")
    ax1.set_ylabel("USD")
    ax1.legend()
    ax1.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax1.xaxis.set_major_locator(mdates.AutoDateLocator())
    # Not fig.autofmt_xdate(): it blanks the tick labels on every subplot but the bottom
    # one, and the bottom one is a categorical bar chart that shares no x-axis with this.
    ax1.tick_params(axis="x", rotation=30)

    # --- Bottom: realized P&L per ticker, grouped by model ---
    # Only SELL rows carry realized P&L; including BUYs would draw a 0 bar for every
    # ticker a model merely opened a position in.
    ax2 = axes[1]
    closed = {
        label: df[df["action"] == "SELL"].groupby("ticker")["profitloss"].sum().rename(label)
        for label, df in frames.items()
    }
    pnl_by_ticker = pd.concat(closed.values(), axis=1).fillna(0.0)

    if pnl_by_ticker.empty:
        ax2.text(0.5, 0.5, "No closed trades yet — nothing realized to break down.",
                 ha="center", va="center", transform=ax2.transAxes, color="gray")
        ax2.set_axis_off()
    else:
        pnl_by_ticker.plot(
            kind="bar",
            ax=ax2,
            color=[COLORS[c] for c in pnl_by_ticker.columns],
            edgecolor="black",
            linewidth=0.5,
        )
        ax2.axhline(0, color="gray", linewidth=0.8, linestyle="--")
        ax2.set_ylabel("USD")
        ax2.set_xlabel("")
        ax2.tick_params(axis="x", rotation=0)
        ax2.legend()
    ax2.set_title("Realized P&L by ticker per model")

    plt.tight_layout()
    plt.savefig(args.out, dpi=150)
    print(f"Chart saved to {args.out}")

    sessions = len(all_dates)
    print(f"\n{sessions} session(s) recorded, {all_dates[0]:%Y-%m-%d} to {all_dates[-1]:%Y-%m-%d}")
    for label, df in frames.items():
        realized = df["profitloss"].sum()
        trades = int(df["price"].notna().sum())
        held = open_positions(df)
        held_str = ", ".join(f"{q}x {t} @ ${avg:.2f}" for t, (q, avg) in held.items()) or "flat"
        print(f"  {label:<14} realized ${realized:>9.2f}   fills: {trades:<3} open: {held_str}")

    if not args.no_show:
        plt.show()


if __name__ == "__main__":
    main()

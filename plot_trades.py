import sqlite3
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

connection = sqlite3.connect("Database.db")

df = pd.read_sql_query(
    "SELECT * FROM LLM_TRADES WHERE ticker IS NOT NULL ORDER BY date ASC",
    connection,
    parse_dates=["date"]
)

if df.empty:
    print("No trade data to plot yet.")
    exit()

df["profitloss"] = pd.to_numeric(df["profitloss"], errors="coerce").fillna(0)
df["cumulative_pnl"] = df["profitloss"].cumsum()

fig, axes = plt.subplots(3, 1, figsize=(12, 14))
fig.suptitle("LLM Trade Performance", fontsize=16, fontweight="bold")

# ── 1. Cumulative P&L over time ───────────────────────────────────────────────
ax1 = axes[0]
ax1.plot(df["date"], df["cumulative_pnl"], color="steelblue", linewidth=2)
ax1.axhline(0, color="gray", linewidth=0.8, linestyle="--")
ax1.fill_between(df["date"], df["cumulative_pnl"], 0,
                 where=df["cumulative_pnl"] >= 0, alpha=0.2, color="green")
ax1.fill_between(df["date"], df["cumulative_pnl"], 0,
                 where=df["cumulative_pnl"] < 0,  alpha=0.2, color="red")
ax1.set_title("Cumulative P&L")
ax1.set_ylabel("USD")
ax1.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
ax1.xaxis.set_major_locator(mdates.AutoDateLocator())
fig.autofmt_xdate()

# ── 2. P&L per ticker (bar chart) ────────────────────────────────────────────
ax2 = axes[1]
pnl_by_ticker = df.groupby("ticker")["profitloss"].sum().sort_values()
colors = ["green" if v >= 0 else "red" for v in pnl_by_ticker]
pnl_by_ticker.plot(kind="bar", ax=ax2, color=colors, edgecolor="black", linewidth=0.5)
ax2.axhline(0, color="gray", linewidth=0.8, linestyle="--")
ax2.set_title("Total P&L by Ticker")
ax2.set_ylabel("USD")
ax2.set_xlabel("")
ax2.tick_params(axis="x", rotation=0)

# ── 3. Trade action counts ────────────────────────────────────────────────────
ax3 = axes[2]
action_counts = df.groupby(["ticker", "action"]).size().unstack(fill_value=0)
action_counts.plot(kind="bar", ax=ax3, edgecolor="black", linewidth=0.5)
ax3.set_title("Trade Actions per Ticker")
ax3.set_ylabel("Count")
ax3.set_xlabel("")
ax3.tick_params(axis="x", rotation=0)
ax3.legend(title="Action")

plt.tight_layout()
plt.savefig("trade_performance.png", dpi=150)
plt.show()
print("Chart saved to trade_performance.png")

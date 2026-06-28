import sqlite3
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

DB_PATH = "Database.db"

TABLES = {
    "GPT-5":          "GPT_5",
    "GPT-5 Mini":     "GPT_5_mini",
    "Claude Sonnet":  "claude_sonnet_4_6",
    "Claude Opus":    "claude_opus_4_8",
}

connection = sqlite3.connect(DB_PATH)

model_frames = {}
for label, table in TABLES.items():
    df = pd.read_sql_query(
        f"SELECT * FROM {table} WHERE ticker IS NOT NULL ORDER BY date ASC",
        connection,
        parse_dates=["date"],
    )
    if not df.empty:
        df["profitloss"] = pd.to_numeric(df["profitloss"], errors="coerce").fillna(0)
        df["cumulative_pnl"] = df["profitloss"].cumsum()
        model_frames[label] = df

connection.close()

if not model_frames:
    print("No trade data to plot yet.")
    exit()

COLORS = ["steelblue", "darkorange", "green", "crimson"]
fig, axes = plt.subplots(2, 1, figsize=(14, 11))
fig.suptitle("LLM Trade Performance by Model", fontsize=16, fontweight="bold")

# --- Top: Cumulative P&L per model ---
ax1 = axes[0]
for (label, df), color in zip(model_frames.items(), COLORS):
    ax1.plot(df["date"], df["cumulative_pnl"], label=label, color=color, linewidth=2)

ax1.axhline(0, color="gray", linewidth=0.8, linestyle="--")
ax1.set_title("Cumulative P&L")
ax1.set_ylabel("USD")
ax1.legend()
ax1.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
ax1.xaxis.set_major_locator(mdates.AutoDateLocator())
fig.autofmt_xdate()

# --- Bottom: P&L per ticker grouped by model ---
ax2 = axes[1]
pnl_by_ticker = pd.concat(
    [df.groupby("ticker")["profitloss"].sum().rename(label) for label, df in model_frames.items()],
    axis=1,
).fillna(0)

pnl_by_ticker.plot(kind="bar", ax=ax2, color=COLORS[:len(model_frames)], edgecolor="black", linewidth=0.5)
ax2.axhline(0, color="gray", linewidth=0.8, linestyle="--")
ax2.set_title("Total P&L by Ticker per Model")
ax2.set_ylabel("USD")
ax2.set_xlabel("")
ax2.tick_params(axis="x", rotation=0)
ax2.legend()

plt.tight_layout()
plt.savefig("trade_performance.png", dpi=150)
plt.show()
print("Chart saved to trade_performance.png")

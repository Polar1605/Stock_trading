from LLM_logic import LLM_trader
from Broker import *
import json
import pandas as pd
import datetime
import sqlite3


connection = sqlite3.connect("Database.db")
db = connection.cursor()

pd.set_option("display.max_columns", None)
pd.set_option("display.max_colwidth", None)

confirmstatus()

LLM_response = json.loads(LLM_trader(JSON_pass()))

dataframe_response = pd.DataFrame.from_dict(LLM_response, orient="index")
filtered_dataframe_response = dataframe_response[dataframe_response["action"].isin(["BUY", "SELL"])]
print(filtered_dataframe_response)

if filtered_dataframe_response.empty:
    db.execute("INSERT INTO LLM_TRADES (ticker, action, reasoning, risk_posture, signal_alignment, profitloss, date) VALUES(?, ?, ?, ?, ?, ?, ?)",
                (None, None, None, None, None, None, datetime.datetime.now()))
    print("No trades made today")
else:
    for row, columns in filtered_dataframe_response.iterrows():
        if columns["action"] == "BUY":
            print(f"Bought {Quantity} {row} at USD {columns['buying_price']}")                                 
            place_market_order(account_id, watchlist[row], "BUY", get_price(row), Quantity) 
        elif columns["action"] == "SELL":
            print(f"Sold {Quantity} {row} at USD {columns['selling_price']}")
            place_market_order(account_id, watchlist[row], "SELL", get_price(row), Quantity)
        profitloss = (columns["Buying_price"] - get_price(row)) * Quantity
        db.execute("INSERT INTO LLM_TRADES (ticker, action, reasoning, risk_posture, signal_alignment, profitloss, date) VALUES(?, ?, ?, ?, ?, ?, ?)",
                    (row, columns["action"], json.dumps(columns["reasoning"]), columns["risk_posture"], json.dumps(columns["signal_alignment"]), profitloss, datetime.datetime.now()))
        

##connection.commit()
df = pd.read_sql_query(
    "SELECT * FROM LLM_TRADES ORDER BY date DESC",
    connection
)
print(df)


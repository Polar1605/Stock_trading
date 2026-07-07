import requests
import urllib3
import numpy as np
import pandas as pd
import sqlite3
import json
import sys
import yfinance as yf
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
# Show all rows
pd.set_option('display.max_rows', None)

# Show all columns
pd.set_option('display.max_columns', None)
connection = sqlite3.connect("Database.db")
db = connection.cursor()
base_url = "https://localhost:5000/v1/api/"
account_id = "DUO906511"
watchlist = {
    "AAPL": 265598,
    "MSFT": 272093,
    "AMZN": 3691937,
    "GOOGL": 208813719,
    "META": 107113386,
    "NVDA": 4815747,
    "TSLA": 76792991
}

watchlist_reverse = {
    265598: "AAPL",
    272093: "MSFT",
    3691937: "AMZN",
    208813719: "GOOGL",
    107113386: "META",
    4815747: "NVDA",
    76792991: "TSLA"
}

## Base amount set per trade
Quantity = 10
## Check IBKR connection status
def confirmstatus():

    endpoint = "iserver/auth/status"
    try:
        resp = requests.get(url=base_url+endpoint, verify=False).text
    except:
        sys.exit("IBKR gateway not connected")   
    
    if not resp:
        sys.exit("IBKR API not connected")
        
    Connection_status = json.loads(requests.get(url=base_url+endpoint, verify=False).text)
    if Connection_status["authenticated"] != True or Connection_status["connected"] != True:
        sys.exit("IBKR API not connected")
    
    else:
        print("Connected to IBKR API")

##Get net_liquidation and total cash left
def get_portfolio_value(account_id):
    """Fetch total portfolio value (cash + positions)"""
    resp = requests.get(
        f"{base_url}/portfolio/{account_id}/summary"
        ,verify=False
    )
    data = resp.json()
    json_data = {
        "netLiquidation": data["netliquidation"]["amount"],
        "totalCashValue": data["totalcashvalue"]["amount"],
        "currency": data["netliquidation"]["currency"]
    }
    return json_data

## Get Currently owned positions
def get_held_positions(account_id):
    """Fetch currently held positions"""
    resp = requests.get(
        f"{base_url}/portfolio/{account_id}/positions",
        verify=False
    )
    positions = []
    if resp.json():
        for p in resp.json():
            positions.append({
                "ticker": p['contractDesc'],
                "conid": p["conid"],
                "quantity": p['position'],
                "avg_cost": p['avgCost'],
                "pct_market_value": p['mktValue']/get_portfolio_value(account_id)["netLiquidation"],
                "pct_unrealizedPnl": p['unrealizedPnl'] / (p['avgCost'] * p['position']) if (p['avgCost'] * p['position']) != 0 else 0
            })
    else:
        return None
    return positions

## Buying or Selling stocks
def place_market_order(account_id, conid, order_type, price, Qty):
    ## Stops Shorting
    if get_held_positions(account_id):
        for positions in get_held_positions(account_id):
            if positions["conid"] == conid:
                if positions["quantity"] < Qty:
                    sys.exit("Qty to sell is greater than quantity possessed")
    
    url = f"{base_url}/iserver/account/{account_id}/orders"
    order = {
        "orders": [
            {
                "conid": int(conid),          # Contract ID (NOT ticker)
                "orderType": "LMT",      # Market order
                "side": order_type,      # Long only
                "quantity": Qty,
                "price": price,
                "tif": "DAY",
                "outsideRTH": False,
                "isSuppressed": True             
            }
        ]
    }
    resp = requests.post(
        url,
        json=order,
        verify=False
    )
    print(f"{order_type} {Qty} {watchlist_reverse[conid]} at USD {price}")

    data = resp.json()

    ## IBKR returns a confirmation prompt (e.g. percentage constraint warnings)
    ## instead of an order confirmation when a precheck triggers. Auto-confirm
    ## and keep replying until an actual order confirmation comes back.
    while isinstance(data, list) and data and "id" in data[0] and "message" in data[0]:
        reply_id = data[0]["id"]
        print(f"Order confirmation required: {data[0]['message']} -> auto-confirming")
        reply_resp = requests.post(
            f"{base_url}/iserver/reply/{reply_id}",
            json={"confirmed": True},
            verify=False
        )
        print(reply_resp.text)
        data = reply_resp.json()

    print(data)
    return data

## Currently placed orders whcih havent been executed
def current_orders(account_id):
    url = f"{base_url}/iserver/account/orders"
    resp = requests.get(
            url, 
            verify=False
            )
    
    data = resp.json()
    orders = []
    for order in data["orders"]:
        orders.append(
            {"orderId": order["orderId"], 
              "ticker": order["ticker"], 
              "price" :order["price"],
              "status": order["status"]
              }
        )
    print(orders)
    return orders

# Getting the OHLCT data for 200 days
def get_OHLCT(conid, period="200d", bar="1d"):
    url = f"{base_url}/iserver/marketdata/history"
    params = {
        "conid": conid,
        "period": period,   # e.g. 14d, 1m, 3m
        "bar": bar,         # 1d, 5min, etc
        "outsideRth": False
    }

    r = requests.get(url, params=params, verify=False)
    r.raise_for_status()
    return r.json()["data"]

def update_rsi(conid):
    avg_gain, avg_loss = db.execute(
        "SELECT avg_gain, avg_loss FROM indicators WHERE conid = ?",
        (conid,)
    ).fetchone()

    ohlc = get_OHLCT(conid, "2d", "1d")
    daily_change = ohlc[1]["c"] - ohlc[0]["c"]

    gain = max(daily_change, 0)
    loss = abs(min(daily_change, 0))

    updated_avg_gain = (avg_gain * 13 + gain) / 14
    updated_avg_loss = (avg_loss * 13 + loss) / 14

    if updated_avg_loss == 0:
        rsi = 100
    else:
        rs = updated_avg_gain / updated_avg_loss
        rsi = 100 - (100 / (1 + rs))

    db.execute(
        """
        UPDATE indicators
        SET avg_gain = ?, avg_loss = ?, rsi = ?
        WHERE ID = ?
        """,
        (updated_avg_gain, updated_avg_loss, rsi, conid)
    )

def update_ema(conid):
    most_recent_price = get_OHLCT(conid, "1d")[0]["c"]
    k = 2 / (14 + 1)
    current_ema = db.execute("SELECT ema FROM indicators WHERE conid = ?", (conid,)).fetchone()[0]
    updated_ema = (most_recent_price * k) + (current_ema * (1 - k))
    db.execute("UPDATE indicators SET ema = ? WHERE conid = ?", (updated_ema, conid, ))
    
def update_atr(conid):
    OHLCV_values = get_OHLCT(conid, "2d")[0]
    High_low = abs(OHLCV_values[1]["h"] - OHLCV_values[1]["l"])
    High_prev_close = abs(OHLCV_values[1]["h"] - OHLCV_values[0]["c"])
    Low_prev_close = abs(OHLCV_values[1]["l"] - OHLCV_values[0]["c"])
    TR = max(High_low, High_prev_close, Low_prev_close)
    ATRystd = db.execute("SELECT atr FROM indicators WHERE conid = ?",(conid, )).fetchone()[0]
    updated_atr = ((ATRystd * 13) + TR)/14
    db.execute("UPDATE indicators SET atr = ? WHERE conid = ?",(updated_atr, conid, ))

## getting the ohlcv for all the stocks on the watchlist
def get_all_ohlcv_symbols():
        Symbols_dict = {}
        Symbols_dict["candle_order"] = "ascending_time"
        for tickers, conids in watchlist.items():
            Symbols_dict[tickers] = get_OHLCT(conids)
        return Symbols_dict

## GEt the last price of a stock from yfinance
def get_price(ticker: str):
    t = yf.Ticker(ticker)

    hist = t.history(period="1d", interval="1m")
    if hist.empty:
        return None

    return round(float(hist["Close"].iloc[-1]), 2)

##getting the last price of all the stocks on the watchlist from yfinance
def get_all_current_price():
    all_current_prices = {}
    for tickers, conids in watchlist.items():        
        all_current_prices[tickers] = {
            "conid" : conids,
            "raw_current_price" : get_price(tickers),
            "price_pct_of_net_worth" : get_price(tickers) /get_portfolio_value(account_id)["netLiquidation"]
        }
    return all_current_prices

## Calculating the indicators
def calculate_indicators(ohlcv_data):
    # Convert JSON to DataFrame
    df = pd.DataFrame(ohlcv_data)
    df = df[['o', 'h', 'l', 'c', 'v', 't']].copy()
    df.rename(columns={'o':'open', 'h':'high', 'l':'low', 'c':'close', 'v':'volume', 't':'timestamp'}, inplace=True)
    
    # --- SMA ---
    df['SMA_20'] = df['close'].rolling(20).mean()
    df['SMA_50'] = df['close'].rolling(50).mean()
    
    # --- EMA ---
    df['EMA_12'] = df['close'].ewm(span=12, adjust=False).mean()
    df['EMA_26'] = df['close'].ewm(span=26, adjust=False).mean()
    
    # --- MACD ---
    df['MACD'] = df['EMA_12'] - df['EMA_26']
    df['MACD_signal'] = df['MACD'].ewm(span=9, adjust=False).mean()
    df['MACD_histogram'] = df['MACD'] - df['MACD_signal']
    
    # --- RSI-14 (Wilder smoothing) ---
    delta = df['close'].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    # Initialize the first average gain/loss (simple mean of first 14 periods)
    avg_gain = gain.rolling(14).mean().iloc[14]  # the 14th value
    avg_loss = loss.rolling(14).mean().iloc[14]
    # Prepare a list to store RSI values
    rsi_values = [np.nan] * 13  # first 13 values are NaN
    rsi_values.append(100 - (100 / (1 + (avg_gain / avg_loss))))  # 14th value

    # Compute Wilder RSI recursively
    for i in range(14, len(df)):
        avg_gain = (avg_gain * 13 + gain.iloc[i]) / 14
        avg_loss = (avg_loss * 13 + loss.iloc[i]) / 14
        rs = avg_gain / avg_loss if avg_loss != 0 else np.inf
        rsi = 100 - (100 / (1 + rs))
        rsi_values.append(rsi)

    df['RSI_14'] = rsi_values
    
    # --- ATR-14 ---
    high_low = df['high'] - df['low']
    high_close = (df['high'] - df['close'].shift()).abs()
    low_close = (df['low'] - df['close'].shift()).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['ATR_14'] = tr.rolling(14).mean()
    
    # --- Bollinger Bands (20) ---
    df['BB_mid'] = df['close'].rolling(20).mean()
    df['BB_std'] = df['close'].rolling(20).std()
    df['Bollinger_upper'] = df['BB_mid'] + 2 * df['BB_std']
    df['Bollinger_lower'] = df['BB_mid'] - 2 * df['BB_std']
    
    # --- Stochastic Oscillator 14,3 ---
    low_min = df['low'].rolling(14).min()
    high_max = df['high'].rolling(14).max()
    df['stochastic_k'] = (df['close'] - low_min) / (high_max - low_min) * 100
    df['stochastic_14_3'] = df['stochastic_k'].rolling(3).mean()
    
    # --- Volume Trend ---
    df['volume_sma_10'] = df['volume'].rolling(10).mean()
    df['volume_trend'] = np.where(df['volume'] > df['volume_sma_10'], 'increasing',
                          np.where(df['volume'] < df['volume_sma_10'], 'decreasing', 'stable'))
    
    # --- Recent High/Low (20 periods) ---
    df['recent_high'] = df['high'].rolling(20).max()
    df['recent_low'] = df['low'].rolling(20).min()
    
    # Select last row (most recent indicators)
    last_row = df.iloc[-1][[
       'RSI_14',
        'SMA_20',
        'SMA_50',
        'MACD_histogram',
        'ATR_14',
        'volume_trend',
        'recent_high',
        'recent_low'
    ]]
    return last_row.to_dict()

def get_all_indicators():
    Indicators = {}
    for tickers, conids in watchlist.items():
        Indicators[tickers] = calculate_indicators(get_OHLCT(conids))
    return Indicators
def JSON_pass():
    JSON = {
        "Held_positions": get_held_positions(account_id),
        "Portfolio_value": get_portfolio_value(account_id),
        "risk_parameters": {   
            "max_loss_pct": 0.05,            
            "stop_loss_pct": 0.03,           
            "take_profit_pct": 0.1         
        },
        "trading_constraints": {
            "trade_frequency": "daily",      
            "order_type_preference": ["LMT", "MKT"], 
            "allowed_tickers": ["AAPL", "MSFT", "AMZN", "GOOGL", "META", "NVDA", "TSLA"]
        },
        "Indicators": get_all_indicators(),
        "Stock_prices": get_all_current_price()
    }
    return JSON
if __name__ == "__main__":
    confirmstatus()


    
    
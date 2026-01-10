import requests
import urllib3
from Broker import confirmstatus
import pandas as pd
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# IBKR REST API base URL
base_url = "https://localhost:5000/v1/api"  # adjust if needed

# List of Magnificent 7 tickers
tickers = ["AAPL", "MSFT", "AMZN", "GOOGL", "META", "NVDA", "TSLA"]
data = pd.DataFrame([])
print(data)
if data.empty:
    print(1)
# Dictionary to store results
# Stock_trading
This is a pet Project Started in 2025 winter break Y1 December and finished "kinda" in May summer 2026. The basis of this project is using Multiple different LLMs to do swing trading using the IBKR web API.It also only tracks the Magnificent 7 tech stocks. The trades are placed at 2359 SGT Mon - Fri by feeding the different LLMs OHLCV data as well as other technical indicators such as RSI, MACD, SMA ... it then places the trade based these values on IBKR. The trades are live / paper depending on the setting of the account.

After the trades are placed, they are all stored inside a locally hosted Sqlite3 database which records the Pnl of each trade, Currently the data is still being collected and plotted and after data collection has finished, The LLMs performance will be plotted against each other and compared to the snp 500 to see how well they perform.

=

# Requirements
requests
pandas
numpy
yfinance
openai
anthropic
selenium
python-dotenv
pyotp
matplotlib
urllib3
webdriver-manager


-Connection to the IBKR web API requires the IBKR login setup
-pandas for the easier dataframe management
-yfinance since IBKR realtime data is slow 



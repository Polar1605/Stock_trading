# Stock_trading
This is a pet Project Started in 2025 winter break Y1 December and finished "kinda" in May summer 2026. The basis of this project is using Multiple different LLMs to do swing trading using the IBKR web API.It also only tracks the Magnificent 7 tech stocks. Currently it suceeds in placeing trades but The problem is the Web API, It seems impossible to automate login and as such We need to constantly login whenever the IBKR session times out, futhermore IBKR also always forces a log out at 12am US time so theres no point in tickling it, perhaps in the future I'll vibe code the automated login system using selenium.

The project uses the IBKR web API to collect the OHLCV data and other data such as current prices/buying prices of the stocks such that it knows how many % its up on a trade etc etc to force it to maintain something like a stop loss as well as a mandatory take profit percentage.
The data collected is then used to plot a graph comparing how well the LLMs performed relative to each other and then relative to the SnP 500 index, data as of today is still currently being collected.

# Requirements
requests
pandas
numpy
yfinance
openai
selenium
python-dotenv
pyotp
matplotlib
urllib3

-Connection to the IBKR web API run the config yaml thing
-OPENAI API KEY its somehow just in the computer I forgot the reason why
-pandas for the easier dataframe management
-I legit cant remember using numpy
-yfinance since IBKR realtime data is slow



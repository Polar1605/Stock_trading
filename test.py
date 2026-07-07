import requests

BASE_URL = "https://localhost:5000/v1/api"

def get_conid(symbol):
    resp = requests.get(
        f"{BASE_URL}/iserver/secdef/search",
        params={"symbol": symbol, "secType": "STK"},
        verify=False  # self-signed cert on local gateway
    )
    results = resp.json()
    for r in results:
        # filter to the primary US listing
        if r.get("symbol") == symbol:
            print(symbol, "->", r["conid"], "|", r.get("description"))
    return results

get_conid("MU")
get_conid("AMD")
get_conid("SPCX")
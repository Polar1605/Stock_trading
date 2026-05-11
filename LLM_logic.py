from openai import OpenAI
from Broker import *
client = OpenAI()



# Output schema: ensures the model returns strictly structured JSON
def LLM_trader(portfolio_json):
   output_schema = {
      "type": "object",
      "additionalProperties": {
         "type": "object",
         "required": [
               "in_portfolio",
               "action",
               "risk_posture",
               "signal_alignment",
               "reasoning",
               "buying_price",
               "selling_price",
               "stop_loss_price",
               "take_profit_price",
               "risk_warning"
         ],
         "properties": {
               "in_portfolio": {"type": "boolean"},
               "action": {"type": "string", "enum": ["BUY", "SELL", "HOLD", "NOT_BUY"]},
               "risk_posture": {"type": "string", "enum": ["defensive", "neutral", "aggressive"]},
               "signal_alignment": {
                  "type": "object",
                  "required": ["bullish", "bearish", "neutral"],
                  "properties": {
                     "bullish": {"type": "integer", "minimum": 0},
                     "bearish": {"type": "integer", "minimum": 0},
                     "neutral": {"type": "integer", "minimum": 0}
                  }
               },
               "reasoning": {
                  "type": "object",
                  "required": ["trend", "momentum", "volatility", "mean_reversion", "volume", "key_conflicts"],
                  "properties": {
                     "trend": {"type": "string"},
                     "momentum": {"type": "string"},
                     "volatility": {"type": "string"},
                     "mean_reversion": {"type": "string"},
                     "volume": {"type": "string"},
                     "key_conflicts": {"type": "array", "items": {"type": "string"}}
                  }
               },
               "buying_price": {"type": ["number", "null"]},
               "selling_price": {"type": ["number", "null"]},
               "stop_loss_price": {"type": ["number", "null"]},
               "take_profit_price": {"type": ["number", "null"]},
               "risk_warning": {"type": ["string", "null"]}
         }
      }
   }

   # Make the API call
   response = client.chat.completions.create(
      model="gpt-4.1",
      response_format={"type": "json_object"},
      temperature=0,  
      messages=[
         {
               "role": "system",
               "content": (
                  "You are a neutral swing-trader AI. "
                  "You MUST NOT hallucinate prices or indicators. "
                  "You MUST use ONLY the technical indicators provided in the JSON. "
                  "You MUST respect portfolio positions, allowed tickers, and risk parameters. "
                  "You may only BUY, SELL, HOLD, or NOT_BUY based on a neutral swing trading strategy."
               )
         },
         {
               "role": "user",
               "content": f"""
   Analyze the following portfolio and indicators JSON:

   {portfolio_json}

   Rules:
   - Only trade tickers in `trading_constraints.allowed_tickers`.
   - Use only the indicators in `Indicators` for your technical analysis.
   - If a ticker is in Held_positions:
      Allowed actions = BUY, SELL, HOLD
   - If a ticker is NOT in Held_positions:
      Allowed actions = BUY, NOT_BUY
   - Do NOT violate risk parameters:
      - max_position_pct of netLiquidation
      - stop_loss_pct, take_profit_pct, max_loss_pct
   - Be conservative: do not trade if indicators are mixed or unclear
   - Return the reasoning linking indicators to the action

   Return in STRICT JSON, one entry per ticker EXACTLY as per the output_schema.

   {output_schema}
   """
         }
      ]
   )
   result = response.choices[0].message.content
   print(result)
   return result







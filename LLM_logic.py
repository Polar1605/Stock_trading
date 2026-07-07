import json
from openai import OpenAI
from Broker import *
from dotenv import load_dotenv
from anthropic import Anthropic

load_dotenv()
clientAnthropic = Anthropic()
clientOpenAI = OpenAI()


_SYSTEM_CONTENT = (
    "You are a disciplined, market-neutral swing-trading analyst. Your sole function is to "
    "evaluate technical indicators and produce structured trading decisions.\n\n"
    "ABSOLUTE CONSTRAINTS:\n"
    "- Never fabricate, interpolate, or assume any price, indicator value, or market data "
    "not explicitly present in the input JSON.\n"
    "- Never reference external knowledge, news, or market conditions outside the provided data.\n"
    "- Every numeric field in your output (avg_cost, selling_price, stop_loss_price, "
    "take_profit_price) must be derivable from values in `Indicators` or `Held_positions`.\n"
    "- Output must be valid JSON matching the schema exactly. No extra keys, no omissions.\n\n"
    "DECISION PHILOSOPHY:\n"
    "- Default to HOLD or NOT_BUY when signals are mixed, weak, or insufficient.\n"
    "- A trade requires a clear, multi-indicator confluence — not a single signal.\n"
    "- Risk parameters are hard limits, not guidelines. Never construct a trade that "
    "violates max_position_pct, stop_loss_pct, take_profit_pct, or max_loss_pct."
)


def _build_user_message(portfolio_json, output_schema, model_name):
    return f"""
You will analyze the portfolio and technical indicators below and return one trading decision per ticker.

---
INPUT DATA:
{portfolio_json}
---

STEP-BY-STEP INSTRUCTIONS:

0. PnL EXIT CHECK (run this FIRST, before any indicator analysis)
   For every ticker in `Held_positions`:
   - Calculate: pnl_pct = (current_price - avg_cost) / avg_cost * 100
   - If pnl_pct >= take_profit_pct → action MUST be SELL, override all indicators
   - If pnl_pct <= -stop_loss_pct  → action MUST be SELL, override all indicators
   - If pnl_pct <= -max_loss_pct   → action MUST be SELL, override all indicators
   These are hard exits. Indicators do NOT matter. Do not HOLD if thresholds are breached.

1. TICKER SCOPE
   - Only produce decisions for tickers listed in `trading_constraints.allowed_tickers`.
   - Ignore any other tickers, even if present elsewhere in the JSON.

2. ACTION ELIGIBILITY
   - Ticker IS in `Held_positions`     → eligible actions: BUY (add), SELL, HOLD
   - Ticker is NOT in `Held_positions` → eligible actions: BUY (open), NOT_BUY

3. SIGNAL ANALYSIS (per ticker)
   Using ONLY values from the `Indicators` block:
   - TREND:          Assess direction and strength (e.g. moving average alignment, ADX).
   - MOMENTUM:       Assess acceleration or deceleration (e.g. RSI, MACD histogram).
   - VOLATILITY:     Assess current volatility regime (e.g. ATR, Bollinger Band width).
   - MEAN_REVERSION: Assess deviation from mean and potential reversion (e.g. Bollinger %B, RSI extremes).
   - VOLUME:         Assess conviction of price moves (e.g. OBV trend, volume vs. average).
   - Count signals as bullish / bearish / neutral and log any direct contradictions in `key_conflicts`.

4. DECISION RULE
   - BUY / SELL: Require clear confluence across ≥3 of the 5 dimensions above, with no major conflicts.
   - HOLD / NOT_BUY: Use whenever signals are mixed, weak, fewer than 3 aligned, or any major conflict exists.
   - Conservative bias: when in doubt, do NOT trade.

5. PRICE LEVELS (only for BUY or SELL actions)
   - Derive all prices from indicator values (e.g. support/resistance, ATR-based bands, Bollinger levels).
   - stop_loss_price and take_profit_price must respect stop_loss_pct and take_profit_pct from risk parameters.
   - Position size implied by avg_cost must not exceed max_position_pct of netLiquidation.
   - Set all price fields to null for HOLD and NOT_BUY.

6. RISK POSTURE
   - "aggressive": strong confluence, low volatility, trend confirmed.
   - "neutral":    moderate confluence, normal volatility.
   - "defensive":  weak confluence, elevated volatility, or any key conflict present.

7. RISK WARNING
   - Required (non-null) for: any BUY/SELL action, high volatility readings, or key conflicts.
   - null is acceptable only for HOLD / NOT_BUY with no conflicts.



OUTPUT FORMAT:
- Return a single JSON object with one top-level key: the model name exactly as "{model_name}"
- The value of that key is an object with one key per ticker (the ticker symbol as string key).
- Each ticker value must conform exactly to the schema below.
- No markdown, no commentary, no extra keys.

SCHEMA:
{output_schema}
"""


def _parse_anthropic_json(text):
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        if text.endswith("```"):
            text = text.rsplit("```", 1)[0]
    return json.loads(text.strip())


def LLM_trader(portfolio_json):
    output_schema = {
        "type": "object",
        "additionalProperties": {
            "type": "object",
            "additionalProperties": {
                "type": "object",
                "required": [
                    "in_portfolio",
                    "action",
                    "risk_posture",
                    "signal_alignment",
                    "reasoning",
                    "avg_cost",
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
                    "avg_cost": {"type": ["number", "null"]},
                    "selling_price": {"type": ["number", "null"]},
                    "stop_loss_price": {"type": ["number", "null"]},
                    "take_profit_price": {"type": ["number", "null"]},
                    "risk_warning": {"type": ["string", "null"]}
                }
            }
        }
    }

    gpt5_response = clientOpenAI.chat.completions.create(
        model="gpt-5",
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": _SYSTEM_CONTENT},
            {"role": "user", "content": _build_user_message(portfolio_json, output_schema, "GPT_5")},
        ]
    )
    result = json.loads(gpt5_response.choices[0].message.content)

    gpt5_mini_response = clientOpenAI.chat.completions.create(
        model="gpt-5-mini",
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": _SYSTEM_CONTENT},
            {"role": "user", "content": _build_user_message(portfolio_json, output_schema, "GPT_5_mini")},
        ]
    )
    result.update(json.loads(gpt5_mini_response.choices[0].message.content))

    sonnet_response = clientAnthropic.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=8192,
        system=_SYSTEM_CONTENT,
        messages=[
            {"role": "user", "content": _build_user_message(portfolio_json, output_schema, "claude_sonnet_4_6")},
        ]
    )
    result.update(_parse_anthropic_json(sonnet_response.content[0].text))

    opus_response = clientAnthropic.messages.create(
        model="claude-opus-4-8",
        max_tokens=8192,
        system=_SYSTEM_CONTENT,
        messages=[
            {"role": "user", "content": _build_user_message(portfolio_json, output_schema, "claude_opus_4_8")},
        ]
    )
    result.update(_parse_anthropic_json(opus_response.content[0].text))

    return result

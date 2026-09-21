import json
import logging
from openai import OpenAI
from Broker import *
from dotenv import load_dotenv
from anthropic import Anthropic

load_dotenv()

# GPT-5 reasoning on this payload runs ~2.5 min, so the timeout has to be generous --
# but not absent: an unbounded default let a DNS blip hang a session for 5m23s.
clientAnthropic = Anthropic(timeout=300.0, max_retries=2)
clientOpenAI = OpenAI(timeout=300.0, max_retries=2)

log = logging.getLogger(__name__)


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
    "violates max_position_pct or max_loss_pct."
)


_STEP_INSTRUCTIONS = """
STEP-BY-STEP INSTRUCTIONS:

0. PnL EXIT CHECK (run this FIRST, before any indicator analysis)
   For every ticker in `Held_positions`:
   - Calculate: pnl_pct = (current_price - avg_cost) / avg_cost * 100
   - If pnl_pct <= -max_loss_pct → action MUST be SELL, override all indicators
   This is a hard exit. Indicators do NOT matter. Do not HOLD if the threshold is breached.
   There is no take-profit or stop-loss threshold: profitable positions are exited on
   indicator confluence alone (see steps 3-4), never on a fixed percentage gain.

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
   - stop_loss_price and take_profit_price are advisory levels derived from indicators
     (e.g. ATR bands, recent_low / recent_high); no fixed percentage bounds constrain them.
   - Position size implied by avg_cost must not exceed max_position_pct of netLiquidation.
   - Set all price fields to null for HOLD and NOT_BUY.

6. RISK POSTURE
   - "aggressive": strong confluence, low volatility, trend confirmed.
   - "neutral":    moderate confluence, normal volatility.
   - "defensive":  weak confluence, elevated volatility, or any key conflict present.

7. RISK WARNING
   - Required (non-null) for: any BUY/SELL action, high volatility readings, or key conflicts.
   - null is acceptable only for HOLD / NOT_BUY with no conflicts.
"""


def _build_user_message(portfolio_json, output_schema, model_name):
    return f"""
You will analyze the portfolio and technical indicators below and return one trading decision per ticker.

---
INPUT DATA:
{portfolio_json}
---
{_STEP_INSTRUCTIONS}

OUTPUT FORMAT:
- Return a single JSON object with one top-level key: the model name exactly as "{model_name}"
- The value of that key is an object with one key per ticker (the ticker symbol as string key).
- Each ticker value must conform exactly to the schema below.
- No markdown, no commentary, no extra keys.

SCHEMA:
{output_schema}
"""


def _build_user_message_tool(portfolio_json, tickers):
    return f"""
You will analyze the portfolio and technical indicators below and return one trading decision per ticker.

---
INPUT DATA:
{portfolio_json}
---
{_STEP_INSTRUCTIONS}

OUTPUT FORMAT:
- Call the submit_decisions tool exactly once.
- Its `decisions` array must contain exactly one entry per ticker in {tickers} — no more, no fewer —
  with that ticker symbol in the entry's `ticker` field.
"""


def _nullable(json_type):
    return {"anyOf": [{"type": json_type}, {"type": "null"}]}


def _decision_schema(tickers):
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "ticker",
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
            "ticker": {"type": "string", "enum": list(tickers)},
            "in_portfolio": {"type": "boolean"},
            "action": {"type": "string", "enum": ["BUY", "SELL", "HOLD", "NOT_BUY"]},
            "risk_posture": {"type": "string", "enum": ["defensive", "neutral", "aggressive"]},
            "signal_alignment": {
                "type": "object",
                "additionalProperties": False,
                "required": ["bullish", "bearish", "neutral"],
                "properties": {
                    "bullish": {"type": "integer"},
                    "bearish": {"type": "integer"},
                    "neutral": {"type": "integer"}
                }
            },
            "reasoning": {
                "type": "object",
                "additionalProperties": False,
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
            "avg_cost": _nullable("number"),
            "selling_price": _nullable("number"),
            "stop_loss_price": _nullable("number"),
            "take_profit_price": _nullable("number"),
            "risk_warning": _nullable("string")
        }
    }


def _build_decisions_tool(tickers):
    """Forces Claude to answer via a validated tool call (input_schema, strict: true) instead of
    free-text JSON — the API rejects/repairs non-conforming input before it ever reaches us, so
    there's no "extra data after the JSON" failure mode to parse around.

    Decisions are a flat ARRAY, not one property per ticker. Strict mode compiles the schema into
    a constrained-decoding grammar and caps a request at 16 union-typed (anyOf / nullable) params;
    a property-per-ticker shape multiplies our 5 nullable price fields by the ticker count and
    blows that budget at 4 tickers. The array shape holds it at a constant 5 however many tickers
    we trade. `required` can no longer enforce one entry per ticker, so _decisions_by_ticker does
    that check in Python instead."""
    return {
        "name": "submit_decisions",
        "description": "Submit one trading decision per ticker.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["decisions"],
            "properties": {
                "decisions": {
                    "type": "array",
                    "items": _decision_schema(tickers)
                }
            }
        }
    }


def _decisions_by_ticker(decisions, tickers, model_name):
    """Re-key the decisions array to {ticker: decision}, the shape the orchestrator's
    DataFrame.from_dict(orient="index") expects. The schema can't enforce exactly-one-entry-per
    -ticker (see _build_decisions_tool), so a short model gets logged and skipped rather than
    silently trading on a partial view."""
    by_ticker = {}
    for decision in decisions:
        ticker = decision["ticker"]
        if ticker in by_ticker:
            log.warning(f"[{model_name}] duplicate decision for {ticker}, keeping the first")
            continue
        by_ticker[ticker] = {k: v for k, v in decision.items() if k != "ticker"}

    missing = [t for t in tickers if t not in by_ticker]
    if missing:
        log.warning(f"[{model_name}] no decision returned for {', '.join(missing)} — skipping those")

    return by_ticker


def _extract_decisions(response, tickers, model_name, tool_name="submit_decisions"):
    for block in response.content:
        if block.type == "tool_use" and block.name == tool_name:
            return _decisions_by_ticker(block.input["decisions"], tickers, model_name)
    raise ValueError(f"Expected a '{tool_name}' tool_use block, got: {response.content}")


def _validated(by_ticker, model_name):
    """Drop entries missing `action`. The orchestrator selects on df["action"], so a single
    malformed entry would raise KeyError and take down the whole multi-model session."""
    clean = {}
    for ticker, decision in by_ticker.items():
        if isinstance(decision, dict) and decision.get("action") in {"BUY", "SELL", "HOLD", "NOT_BUY"}:
            clean[ticker] = decision
        else:
            log.warning(f"[{model_name}] dropping malformed decision for {ticker}: {decision}")
    if not clean:
        raise ValueError(f"[{model_name}] no usable decisions in response")
    return clean


def _openai_decisions(model, model_name, payload, output_schema):
    """OpenAI models answer as free-text JSON (no strict tool schema), so the top-level key
    is whatever the model felt like emitting -- normalise it back to model_name."""
    response = clientOpenAI.chat.completions.create(
        model=model,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": _SYSTEM_CONTENT},
            {"role": "user", "content": _build_user_message(payload, output_schema, model_name)},
        ]
    )
    parsed = json.loads(response.choices[0].message.content)

    if model_name in parsed:
        by_ticker = parsed[model_name]
    elif len(parsed) == 1:
        key, by_ticker = next(iter(parsed.items()))
        log.warning(f"[{model_name}] response keyed as '{key}', re-keying")
    else:
        raise ValueError(f"[{model_name}] unexpected top-level keys: {list(parsed)}")

    return _validated(by_ticker, model_name)


def _anthropic_decisions(model, model_name, payload, tickers, decisions_tool):
    response = clientAnthropic.messages.create(
        model=model,
        max_tokens=8192,
        system=_SYSTEM_CONTENT,
        tools=[decisions_tool],
        tool_choice={"type": "tool", "name": "submit_decisions"},
        messages=[
            {"role": "user", "content": _build_user_message_tool(payload, tickers)},
        ]
    )
    return _validated(_extract_decisions(response, tickers, model_name), model_name)


def LLM_trader(base_payload, held_by_model):
    """held_by_model maps table name -> that LLM's own shadow Held_positions (see
    orchestrator._get_llm_held_positions). Each model must only see its own position, never
    IBKR's blended account view, since 4 LLMs share one real account."""

    def _payload_for(model_name):
        payload = dict(base_payload)
        payload["Held_positions"] = held_by_model.get(model_name)
        return payload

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

    tickers = base_payload["trading_constraints"]["allowed_tickers"]
    decisions_tool = _build_decisions_tool(tickers)

    # Each model is polled independently: the four are competing strategies, so one model's
    # network blip or malformed response must not discard the other three's decisions.
    runners = [
        ("GPT_5",
         lambda: _openai_decisions("gpt-5", "GPT_5", _payload_for("GPT_5"), output_schema)),
        ("GPT_5_mini",
         lambda: _openai_decisions("gpt-5-mini", "GPT_5_mini", _payload_for("GPT_5_mini"), output_schema)),
        ("claude_sonnet_4_6",
         lambda: _anthropic_decisions("claude-sonnet-4-6", "claude_sonnet_4_6",
                                      _payload_for("claude_sonnet_4_6"), tickers, decisions_tool)),
        ("claude_opus_4_8",
         lambda: _anthropic_decisions("claude-opus-4-8", "claude_opus_4_8",
                                      _payload_for("claude_opus_4_8"), tickers, decisions_tool)),
    ]

    result = {}
    for model_name, runner in runners:
        try:
            result[model_name] = runner()
        except Exception as e:
            log.error(f"[{model_name}] decision request failed, sitting today out: {e}")

    if not result:
        raise RuntimeError("All LLM decision requests failed — no trading decisions available")

    if len(result) < len(runners):
        log.warning(f"Proceeding with {len(result)}/{len(runners)} models: {', '.join(result)}")

    return result

import json
from datetime import datetime, timezone
from decimal import Decimal
from http.client import HTTPException as HTTPClientError
from http.client import HTTPSConnection
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel

from providers import DEFAULT_MODEL, read_api_key, tls_context

PRICING_URL = "https://www.siliconflow.cn/pricing"
PRICING_CHECKED_ON = "2026-12-11"
BEIJING = ZoneInfo("Asia/Shanghai")
MILLION = 1_000_000
EXAMPLE_INPUT_TOKENS = 1_000
EXAMPLE_OUTPUT_TOKENS = 500


class Rate(BaseModel):
    input: Decimal
    output: Decimal
    cached_input: Decimal | None = None


class ModelPrice(BaseModel):
    id: str
    label: str
    strength: str
    tier: Literal["低", "中", "高"]
    rate: Rate
    overnight_rate: Rate | None = None


class ModelCatalog(BaseModel):
    models: list[ModelPrice]
    default_model: str
    checked_on: str
    pricing_url: str
    example_input_tokens: int
    example_output_tokens: int


class BillingEstimate(BaseModel):
    siliconflow_cny: Decimal | None
    tavily_usd: Decimal | None
    total_cny: Decimal | None
    tavily_free_quota: bool
    cache_assumed_miss: bool
    pricing_checked_on: str


MODELS = [
    ModelPrice(
        id="zai-org/GLM-5.3-Flash", label="GLM 5.3 Flash",
        strength="省预算的日常问答、改写和中文总结", tier="低",
        rate=Rate(input="0.80", output="2.80", cached_input="0.23"),
    ),
    ModelPrice(
        id=DEFAULT_MODEL, label="DeepSeek V4.1 Flash",
        strength="日常推理、联网查资料和多步工具调用", tier="中",
        rate=Rate(input="2.00", output="8.00", cached_input="0.04"),
        overnight_rate=Rate(input="1.00", output="4.00", cached_input="0.02"),
    ),
    ModelPrice(
        id="Qwen/Qwen3.8-27B", label="Qwen 3.8 27B",
        strength="长文阅读、材料整理和结构化提炼", tier="中",
        rate=Rate(input="3.00", output="12.00"),
    ),
    ModelPrice(
        id="moonshotai/Kimi-K2.7-Code", label="Kimi K2.7 Code",
        strength="复杂代码、调试和长流程开发任务", tier="高",
        rate=Rate(input="6.50", output="27.00", cached_input="1.30"),
    ),
    ModelPrice(
        id="deepseek-ai/DeepSeek-V4-Pro", label="DeepSeek V4 Pro",
        strength="复杂推理、长文档分析和高难度多步任务", tier="高",
        rate=Rate(input="12.00", output="24.00", cached_input="1.00"),
    ),
]
MODEL_BY_ID = {model.id: model for model in MODELS}


def model_catalog() -> ModelCatalog:
    return ModelCatalog(
        models=MODELS, default_model=DEFAULT_MODEL, checked_on=PRICING_CHECKED_ON, pricing_url=PRICING_URL,
        example_input_tokens=EXAMPLE_INPUT_TOKENS, example_output_tokens=EXAMPLE_OUTPUT_TOKENS,
    )


def model_cost(
    model_id: str, input_tokens: int, output_tokens: int,
    cached_tokens: int | None, called_at: datetime,
) -> tuple[Decimal | None, bool]:
    model = MODEL_BY_ID.get(model_id)
    if model is None:
        return None, False
    rate = model.rate
    if model.overnight_rate and 2 <= called_at.astimezone(BEIJING).hour < 8:
        rate = model.overnight_rate
    cache_assumed_miss = rate.cached_input is not None and cached_tokens is None
    discounted = min(input_tokens, cached_tokens or 0) if rate.cached_input is not None else 0
    amount = (
        (input_tokens - discounted) * rate.input
        + discounted * (rate.cached_input or Decimal(0))
        + output_tokens * rate.output
    ) / MILLION
    return amount, cache_assumed_miss


def billing_time(completion: dict, fallback: datetime) -> datetime:
    created = completion.get("created")
    if type(created) is int:
        try:
            return datetime.fromtimestamp(created, timezone.utc)
        except (ValueError, OverflowError, OSError):
            pass
    return fallback


def tavily_on_free_quota() -> bool:
    connection = HTTPSConnection("api.tavily.com", timeout=4, context=tls_context)
    try:
        key = read_api_key("TAVILY_API_KEY")
        connection.request("GET", "/usage", headers={"Authorization": f"Bearer {key}"})
        with connection.getresponse() as response:
            if response.status != 200:
                return False
            account = json.load(response)["account"]
        return (
            account["current_plan"] == "Researcher"
            and account["paygo_usage"] == 0
            and 0 <= account["plan_usage"] <= account["plan_limit"]
        )
    except (HTTPException, HTTPClientError, OSError, ValueError, KeyError, TypeError):
        return False
    finally:
        connection.close()


def total_billing(call_costs: list[Decimal | None], search_requests: int, cache_assumed_miss: bool) -> BillingEstimate:
    known_costs = [cost for cost in call_costs if cost is not None]
    model_total = sum(known_costs, Decimal(0)) if len(known_costs) == len(call_costs) else None
    free_quota = search_requests > 0 and tavily_on_free_quota()
    search_cost = Decimal(0) if search_requests == 0 or free_quota else None
    return BillingEstimate(
        siliconflow_cny=model_total,
        tavily_usd=search_cost,
        total_cny=model_total if search_cost == 0 else None,
        tavily_free_quota=free_quota,
        cache_assumed_miss=cache_assumed_miss,
        pricing_checked_on=PRICING_CHECKED_ON,
    )

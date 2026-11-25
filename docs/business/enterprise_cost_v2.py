"""Illustrative enterprise unit economics; no cloud calls or live price claims.

Run: python docs/business_case_model/enterprise_cost_v2.py
All prices are editable planning assumptions, USD unless explicitly INR.
"""
from dataclasses import dataclass

FX = 90
HOURS = 730
CPU_HOUR = 0.045
MEMORY_HOUR = 0.005
IN_PER_M = 1.0
OUT_PER_M = 4.0
RESERVE = 0.20
SUPPORT_HOUR_INR = 1500


def inference_cost(count: int, input_tokens: int, output_tokens: int, multiplier=1.0):
    return count * (input_tokens * IN_PER_M + output_tokens * OUT_PER_M) / 1_000_000 * multiplier


@dataclass(frozen=True)
class Scenario:
    name: str
    users: int
    questions: int
    changes: int
    messages: int
    vcpu_hours: float
    gib_hours: float
    database: float
    evidence_storage: float
    network: float
    telemetry: float
    processing: float  # OCR/audio/retries allowance, excluding text inference
    support_hours: int
    subscription_inr: int


SCENARIOS = (
    Scenario("Founder staging", 0, 1000, 100, 1000, 400, 800, 35, 5, 25, 15, 10, 0, 0),
    Scenario("Dedicated pilot", 50, 10000, 100, 10000, 7 * HOURS, 14 * HOURS, 100, 15, 100, 35, 30, 10, 200000),
    Scenario("HA enterprise", 250, 50000, 500, 50000, 14 * HOURS, 28 * HOURS, 300, 45, 240, 100, 100, 20, 450000),
)


def estimate(s: Scenario, model_multiplier=1.0):
    compute = s.vcpu_hours * CPU_HOUR + s.gib_hours * MEMORY_HOUR
    answer = inference_cost(s.questions, 8000, 1000, model_multiplier)
    extraction = inference_cost(s.changes, 10000, 2000, model_multiplier)
    triage = inference_cost(s.messages, 500, 50, model_multiplier)
    raw = compute + s.database + s.evidence_storage + s.network + s.telemetry + s.processing + answer + extraction + triage
    cloud = raw * (1 + RESERVE)
    support = s.support_hours * SUPPORT_HOUR_INR
    cogs = cloud * FX + support
    return dict(compute=compute, answer=answer, extraction=extraction, triage=triage,
                raw=raw, cloud=cloud, support=support, cogs=cogs,
                margin=(1 - cogs / s.subscription_inr) if s.subscription_inr else None,
                price_60=cogs / 0.4)


if __name__ == "__main__":
    for s in SCENARIOS:
        print(s.name)
        for mult in (1, 3):
            r = estimate(s, mult)
            print(f"  model {mult}x: cloud ${r['cloud']:,.2f}, COGS INR {r['cogs']:,.0f}, price at 60% INR {r['price_60']:,.0f}, margin {r['margin']:.1%}" if r['margin'] is not None else f"  model {mult}x: cloud ${r['cloud']:,.2f}, COGS INR {r['cogs']:,.0f}")
        print("  baseline breakdown:", {k: round(v, 2) if isinstance(v, (float, int)) else v for k, v in estimate(s).items()})
    s = SCENARIOS[2]
    r = estimate(s)
    for n in (5, 20, 50):
        revenue = n * s.subscription_inr * 12
        direct_cost = n * r['cogs'] * 12
        print(f"{n} HA customers: ARR INR {revenue:,.0f}, annual direct cost INR {direct_cost:,.0f}, contribution INR {revenue - direct_cost:,.0f}")
    print(f"Initial 500-doc text inference: ${inference_cost(500, 10000, 2000):.2f}")

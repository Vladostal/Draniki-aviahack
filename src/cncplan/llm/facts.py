"""Поля, которые агенты передают провайдеру для подготовки пояснений."""

from cncplan.contracts.forecast import ForecastReport, format_risk
from cncplan.contracts.norms import NormsReport
from cncplan.contracts.route import RoutePlan


def norms_facts(report: NormsReport) -> dict:
    """Факты A1: применимые пункты с причиной и пункты, не учтённые программой."""
    return {
        "applicable_rules": [
            {"rule_id": rule.rule_id, "purpose": rule.applies_to, "excerpt": rule.text_excerpt, "reason": rule.reason}
            for rule in report.rules
        ],
        "not_applicable": [{"rule_id": rule.rule_id, "reason": rule.reason} for rule in report.not_applicable],
        "unencoded_rule_ids": [rule.rule_id for rule in report.unencoded],
    }


def route_facts(plan: RoutePlan) -> dict:
    """Факты A3: назначения, все кандидаты с причинами и риском, правила и вопросы.

    Риск передаётся тем же текстом, что и в картах (format_risk), чтобы фильтр чисел
    пропускал пояснение, опирающееся на эти значения.
    """
    return {
        "operations": [
            {
                "operation_id": op.op_code, "seq": op.seq, "name": op.name,
                "machine": op.machine_id, "status": op.status, "reason": op.reason_code,
                "features": op.features, "requirement_ids": op.requirement_ids,
                "rule_ids": op.decision.rule_ids, "risk_effect": op.decision.risk_effect,
                "candidates": [
                    {
                        "machine": c.machine, "verdict": c.verdict, "reason_code": c.reason_code,
                        "level": c.level, "risk": format_risk(c.risk) if c.risk is not None else None,
                        "detail": c.detail,
                    }
                    for c in op.candidates
                ],
            }
            for op in plan.ops
        ],
        "questions": [
            {"text": question.text, "what_to_clarify": question.what_to_clarify}
            for question in plan.questions
        ],
    }


def forecast_facts(report: ForecastReport) -> dict:
    """Готовые оценки и факторы A6 для пояснения."""
    return {"forecasts": [
        {
            "machine_id": forecast.machine_id,
            "as_of": forecast.as_of.isoformat(),
            "horizon_h": forecast.horizon_h,
            "risk": format_risk(forecast.risk) if forecast.risk is not None else None,
            "level": forecast.level,
            "status": forecast.status,
            "factors": [
                {"label": factor.label_ru, "value": f"{factor.value:g}", "contribution": f"{factor.contribution:+.2f}"}
                for factor in forecast.top_factors
            ],
        }
        for forecast in report.forecasts
    ]}

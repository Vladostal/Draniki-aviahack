"""Поля, которые агенты передают провайдеру для подготовки пояснений."""

from cncplan.contracts.norms import NormsReport
from cncplan.contracts.route import RoutePlan


def norms_facts(report: NormsReport) -> dict:
    return {
        "applicable_rules": [
            {"rule_id": rule.rule_id, "purpose": rule.applies_to, "excerpt": rule.text_excerpt}
            for rule in report.rules
        ],
        "unencoded_rule_ids": [rule.rule_id for rule in report.unencoded],
    }


def route_facts(plan: RoutePlan) -> dict:
    return {
        "operations": [
            {
                "operation_id": op.op_code, "seq": op.seq, "name": op.name,
                "machine": op.machine_id, "status": op.status, "reason": op.reason_code,
                "risk_effect": op.decision.risk_effect,
            }
            for op in plan.ops
        ],
        "questions": [question.text for question in plan.questions],
    }

"""Проверки A1, A3 и фактов для LLM на комплектах NP-01…NP-04 и SYNTHETIC-изменениях в памяти."""

import json
from itertools import pairwise
from pathlib import Path

import pytest
from docx import Document

from cncplan.agents import a1_norms, a3_route
from cncplan.contracts.forecast import ForecastReport, MachineForecast
from cncplan.contracts.geometry import Dimensions, Feature, GeometryLink, GeometryReport
from cncplan.contracts.route import Infeasibility
from cncplan.io.kit_loader import load_kit, source_ref
from cncplan.llm.facts import route_facts
from cncplan.llm.provider import fact_tokens
from cncplan.orchestrator.checks import check_route

KITS = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи"
KINDS = {"Сквозное отверстие": "through_hole", "Глухой карман": "pocket", "Продольный уступ": "step"}


def kit_of(team: int = 3):
    """Комплект команды; копия, чтобы тест мог менять справочники в памяти."""
    return load_kit(KITS / f"Команда_{team}").model_copy(deep=True)


def test_changed_rule_with_same_id_requires_review(tmp_path):
    """Правило U03 с прежним номером, но другим текстом не применяется молча: A1 задаёт вопрос."""
    kit = kit_of()
    document = Document(kit.path("A04"))
    original = next(p for p in document.paragraphs if p.text.startswith("U03."))
    original.text = "U03. SYNTHETIC: применить другую политику выбора оборудования."
    revised = tmp_path / "A04_SYNTHETIC.docx"
    document.save(revised)
    kit.files["A04"] = source_ref(revised)

    result = a1_norms.run(kit)
    assert any(rule.rule_id == "U03" for rule in result.payload.unencoded)
    assert all(rule.rule_id != "U03" for rule in result.payload.rules)
    assert any(q.qid == "A1-changed-U03" and q.severity == "warn" for q in result.questions)


def synthetic_geometry(kit) -> GeometryReport:
    """SYNTHETIC: геометрия из строк A02 вместо STEP, чтобы проверять A3 отдельно от A2."""
    rows = kit.requirements
    size = {
        r["parameter"].casefold(): float(r["nominal_or_limit"]) for r in rows.values() if r["feature_type"] == "Габарит"
    }
    features, links = [], []
    for element in sorted({row["element_id"] for row in rows.values()}):
        own = [key for key, row in rows.items() if row["element_id"] == element]
        kind = next((KINDS[rows[key]["feature_type"]] for key in own if rows[key]["feature_type"] in KINDS), None)
        if kind is None:
            continue
        first = rows[own[0]]
        fid = f"F{len(features) + 1:03}"
        features.append(
            Feature(
                fid=fid,
                kind=kind,
                access_dirs=["+Z", "-Z"] if kind == "through_hole" else ["+Z"],
                position={axis: float(first[f"{axis}_mm"]) for axis in ("x", "y") if first[f"{axis}_mm"]},
            )
        )
        links.append(GeometryLink(fid=fid, element_id=element, requirement_ids=own))
    return GeometryReport(
        step_sha256=kit.files["step"].sha256,
        units="mm",
        features=features,
        links=links,
        bbox=Dimensions(x=size["габарит_x"], y=size["габарит_y"], z=size["толщина_z"]),
        data_type="SYNTHETIC",
    )


def synthetic_forecast(kit, **override) -> ForecastReport:
    """SYNTHETIC: прогноз по станкам с шпинделем; override задаёт поля отдельных станков."""
    base = {"M01": (3.0e-7, "low"), "M02": (1.3e-7, "low"), "M03": (2.0e-7, "low")}
    forecasts = []
    for machine_id in kit.machine_tool_ids():
        risk, level = base.get(machine_id, (1e-3, "low"))
        fields = {"machine_id": machine_id, "as_of": kit.order.as_of, "risk": risk, "level": level, "status": "ok"}
        if machine_id in override and override[machine_id] is None:
            continue  # прогноза по станку нет совсем
        fields.update(override.get(machine_id, {}))
        forecasts.append(MachineForecast(**fields))
    return ForecastReport(forecasts=forecasts, data_type="SYNTHETIC")


def route(kit, geometry=None, forecast=None, refusals=()):
    """Прямой вызов A3 без раннера."""
    geometry = geometry or synthetic_geometry(kit)
    forecast = forecast or synthetic_forecast(kit)
    return a3_route.run(kit, a1_norms.run(kit).payload, geometry, forecast, list(refusals), 1).payload


def ops(plan):
    """Ключ позиции → позиция маршрута."""
    return {op.key: op for op in plan.ops}


def set_available(kit, **values):
    """SYNTHETIC: меняет A05_01.available у станков."""
    for machine_id, value in values.items():
        kit.machines[machine_id] = kit.machines[machine_id].model_copy(update={"available": value})
    return kit


def fid_of(geometry, element_id):
    """fid элемента A2 по id из A02."""
    return next(link.fid for link in geometry.links if link.element_id == element_id)


def add_element(kit, geometry, element_id, kind, position, access, diameter="11", ra=False):
    """SYNTHETIC: дополнительный элемент в A02 и в геометрии."""
    template = dict(next(iter(kit.requirements.values())))
    keys = []
    rows = [("Диаметр", diameter, "0", "0.1")] + ([("Ra_макс", "1.6", "", "")] if ra else [])
    for index, (parameter, nominal, lower, upper) in enumerate(rows):
        key = f"RQ-S{len(kit.requirements) + index}"
        kit.requirements[key] = {
            **template,
            "requirement_id": key,
            "element_id": element_id,
            "feature_type": "SYNTHETIC",
            "parameter": parameter,
            "nominal_or_limit": nominal,
            "lower_deviation": lower,
            "upper_deviation": upper,
        }
        keys.append(key)
    fid = f"F{900 + len(geometry.features)}"
    geometry.features.append(
        Feature.model_construct(
            fid=fid,
            kind=kind,
            dims={},
            position=position,
            access_dirs=access,
        )
    )
    geometry.links.append(GeometryLink(fid=fid, element_id=element_id, requirement_ids=keys))
    return fid


def assert_transfers(plan):
    """Между соседними станочными позициями на разных станках есть OP15 (заблокированные пропускаются)."""
    placed = [op for op in plan.ops if op.machine_id or op.op_code == "OP15"]
    for left, right in pairwise(placed):
        if "OP15" not in (left.op_code, right.op_code):
            assert left.machine_id == right.machine_id, (left.seq, right.seq)


def assert_questions_filled(plan):
    """У каждого вопроса A3 заполнены «что уточнить» и «что принято по умолчанию»."""
    for question in plan.questions:
        assert question.what_to_clarify and question.default_assumed, question.qid
        assert question.affected_ops


@pytest.mark.parametrize("team", [1, 2, 3, 4])
def test_training_routes_and_honest_risk_text(team):
    """Штатные маршруты NP-01…NP-04 и честный текст влияния риска при равных уровнях."""
    kit = kit_of(team)
    plan = route(kit)
    assert [(op.key, op.machine_id, op.status) for op in plan.ops] == [
        *((code, "M02", "planned") for code in ("OP10", "OP20", "OP25", "OP30", "OP40", "OP50", "OP60", "OP75")),
        ("OP15:OP75:OP80", "LOG01", "planned"),
        ("OP80", "Q01", "planned"),
    ]
    assert all(check.ok for check in check_route(kit, plan, None))
    effect = ops(plan)["OP10"].decision.risk_effect
    assert effect == "Уровни равны (low); выбран станок с меньшей оценкой риска A6: M02 1.3e-07 против M01 3.0e-07."
    assert not any("0.000" in (op.decision.risk_effect or "") for op in plan.ops)
    assert not plan.questions


def test_unavailable_machines_give_named_reason_and_dependent_ops():
    """Убраны M01 и M02: причина MACHINE_UNAVAILABLE, конкретный вопрос и условные зависимые операции."""
    kit = set_available(kit_of(), M01="no", M02="no")
    plan = route(kit)
    by_key = ops(plan)
    assert by_key["OP10"].reason_code == "MACHINE_UNAVAILABLE"
    assert {c.machine: c.reason_code for c in by_key["OP10"].candidates}["M03"] == "NOT_ALLOWED_A05"
    question = next(q for q in plan.questions if q.qid == "A3-OP25")
    assert "S01" in question.text and "RQ-29" in question.text and "M01: недоступен" in question.text
    assert "M01, M02" in question.what_to_clarify
    # Операции от баз OP10/OP20 условны, и вопрос по ним один.
    assert by_key["OP40"].status == "conditional" and by_key["OP40"].reason_code == "PREDECESSOR_BLOCKED"
    predecessor = [q for q in plan.questions if q.qid == "A3-PREDECESSOR_BLOCKED"]
    assert len(predecessor) == 1 and by_key["OP40"].seq in predecessor[0].affected_ops
    assert_questions_filled(plan)


def test_service_ops_do_not_list_inapplicable_machine_as_unavailable():
    """Для OP15/OP80 станок вне A05_02 отклоняется как неприменимый, а не как недоступный."""
    plan = route(set_available(kit_of(), M02="no"))
    for op in plan.ops:
        if op.op_code in {"OP15", "OP80"}:
            assert {c.machine: c.reason_code for c in op.candidates}["M02"] == "NOT_ALLOWED_A05"
    assert ops(plan)["OP10"].decision.risk_effect == (
        "Замены нет: M01 (low, 3.0e-07); исключены: M02 — недоступен (A05_01.available = no)."
    )


def test_risk_levels_and_missing_forecast():
    """Высокий риск переносит операцию на станок с меньшим уровнем; без прогноза станок unknown."""
    kit = kit_of()
    high = synthetic_forecast(kit, M01={"risk": 0.99, "level": "high"}, M02={"risk": 0.995, "level": "high"})
    plan = route(kit, forecast=high)
    by_key = ops(plan)
    assert by_key["OP40"].machine_id == "M03"
    assert (
        by_key["OP40"].decision.risk_effect
    ) == "Риск изменил выбор: M03 (low, 2.0e-07) вместо M01 (high, 0.990) — уровень low ниже, чем high."
    risk_question = next(q for q in plan.questions if q.qid == "A3-HIGH_RISK-M01")
    assert "M01 (high, 0.990)" in risk_question.text and "M02 (high, 0.995)" in risk_question.text
    assert risk_question.affected_ops == [by_key[code].seq for code in ("OP10", "OP20", "OP25", "OP30")]
    assert_transfers(plan)
    # Нет прогноза по станку — станок unknown, прогон не падает.
    plan = route(set_available(kit_of(), M02="no"), forecast=synthetic_forecast(kit, M01=None))
    assert ops(plan)["OP10"].reason_code == "RISK_UNCONFIRMED"
    # Уровень сравнивается раньше числа перемещений: OP40 уходит с unknown M01 на low M03.
    assert (
        ops(plan)["OP40"].machine_id == "M03"
        and "уровень low ниже, чем unknown" in ops(plan)["OP40"].decision.risk_effect
    )
    assert "M01 (unknown, нет оценки)" in plan.questions[0].text
    assert_questions_filled(plan)


def test_a4_whole_refusal_keeps_reason_and_evidence():
    """Отказ A4 на всю операцию: причина REJECTED_BY_A4 с текстом и evidence из Infeasibility."""
    kit = kit_of()
    refusals = [
        Infeasibility(
            op_code="OP30",
            machine_id=machine,
            reason_code="FIXTURE_TEST",
            text="SYNTHETIC: нет прижима",
            evidence=[{"check": "fixture", "data_type": "SYNTHETIC"}],
        )
        for machine in ("M01", "M02")
    ]
    plan = route(kit, refusals=refusals)
    op = ops(plan)["OP30"]
    assert op.status == "blocked" and op.reason_code == "REJECTED_BY_A4"
    candidate = next(c for c in op.candidates if c.machine == "M02")
    assert candidate.reason_code == "REJECTED_BY_A4" and "нет прижима" in candidate.detail
    assert candidate.evidence == [{"check": "fixture", "data_type": "SYNTHETIC"}]
    assert "FIXTURE_TEST" in next(q.text for q in plan.questions if q.qid == "A3-OP30")


def test_a4_feature_refusal_moves_or_splits_elements():
    """Отказ A4 по элементу: перенос на другой станок либо вынос элемента в отдельную позицию."""
    kit = set_available(kit_of(), M01="no")
    geometry = synthetic_geometry(kit)
    hole = fid_of(geometry, "H01")
    refusal = Infeasibility(
        op_code="OP40", machine_id="M02", reason_code="TEST", features=[hole], text="SYNTHETIC: вылет"
    )
    # Есть другой станок без отказа: операция целиком переходит на него.
    plan = route(kit, geometry, refusals=[refusal])
    assert ops(plan)["OP40"].machine_id == "M03" and hole in ops(plan)["OP40"].features
    # Отказ на всех допустимых станках: элемент выносится, остальное остаётся выполнимым.
    second = refusal.model_copy(update={"machine_id": "M03"})
    plan = route(kit, geometry, refusals=[refusal, second])
    by_key = ops(plan)
    assert by_key["OP40"].machine_id == "M02" and by_key["OP40"].status == "planned"
    assert hole not in by_key["OP40"].features and "RQ-16" not in by_key["OP40"].requirement_ids
    split = by_key[f"refused:OP40:{hole}"]
    assert split.status == "blocked" and split.reason_code == "REJECTED_BY_A4" and "H01" in split.name
    assert "вылет" in next(q.text for q in plan.questions if q.qid == f"A3-{split.key}")
    assert_transfers(plan)


def test_complementary_refusals_split_independent_elements():
    """SYNTHETIC: ни один станок не берёт всю группу, но каждый элемент можно обработать."""
    kit = set_available(kit_of(), M01="no")
    geometry = synthetic_geometry(kit)
    hole = fid_of(geometry, "H01")
    original = ops(route(kit, geometry))["OP40"].features
    remaining = set(original) - {hole}
    assert remaining
    plan = route(
        kit,
        geometry,
        refusals=[
            Infeasibility(op_code="OP40", machine_id="M02", reason_code="TEST", features=[hole]),
            Infeasibility(op_code="OP40", machine_id="M03", reason_code="TEST", features=sorted(remaining)),
        ],
    )

    groups = [op for op in plan.ops if op.op_code == "OP40"]
    assert {op.machine_id: set(op.features) for op in groups} == {"M02": remaining, "M03": {hole}}
    assert len({op.key for op in groups}) == len(groups) == 2
    assert all(op.status == "conditional" and op.reason_code == "SPLIT_NORM_REVIEW" for op in groups)
    assert any(q.qid == "A3-SPLIT_NORM_REVIEW" for q in plan.questions)
    by_key = ops(plan)
    assert by_key["OP50"].machine_id == by_key["OP60"].machine_id
    assert_transfers(plan)


def test_unsupported_and_new_kind_are_named_without_crash():
    """Неподдержанный и новый тип элемента дают именованную позицию и вопрос без падения."""
    kit = kit_of()
    geometry = synthetic_geometry(kit)
    hole = add_element(kit, geometry, "X05", "through_hole", {"x": 50, "y": 10}, ["+Z", "-Z"], diameter="8")
    chamfer = add_element(kit, geometry, "X06", "chamfer", {"x": 60, "y": 10}, ["+Z"])
    plan = route(kit, geometry)
    blocked = ops(plan)[f"unsupported:{hole}"]
    assert blocked.name == "Элемент X05 (сквозное отверстие, +Z/-Z): технология не подобрана"
    question = next(q for q in plan.questions if q.qid == f"A3-unsupported:{hole}")
    assert hole in question.text and "Ø8" in question.text and "RQ-S" in question.text
    assert "X05" in question.what_to_clarify
    assert ops(plan)[f"unsupported:{chamfer}"].name == "Элемент X06 (фаска/зенковка, +Z): технология не подобрана"
    assert "chamfer" in next(q.text for q in plan.questions if q.qid == f"A3-unsupported:{chamfer}")
    assert_questions_filled(plan)


def test_transfer_inserted_across_blocked_position():
    """OP15 вставляется между станками и через заблокированную позицию."""
    kit = set_available(kit_of(), M01="no")
    geometry = synthetic_geometry(kit)
    axis = next(f for f in geometry.features if f.fid == fid_of(geometry, "H01")).position
    add_element(kit, geometry, "X01", "counterbore", dict(axis), ["-Z"])
    add_element(kit, geometry, "X02", "chamfer", {"x": axis["x"] + 30, "y": axis["y"]}, ["+Z"])
    plan = route(kit, geometry, synthetic_forecast(kit, M02={"risk": 0.995, "level": "high"}))
    codes = [op.op_code or op.key.split(":")[0] for op in plan.ops]
    assert codes.index("OP70") < codes.index("unsupported") < codes.index("OP75")
    assert_transfers(plan)


@pytest.mark.parametrize("kind", ["counterbore", "bottom_step"])
def test_bottom_element_off_axis_gets_op70_with_warning(kind):
    """Элемент снизу вне оси из A05_03: OP70 условна до подтверждения привязки."""
    kit = kit_of()
    geometry = synthetic_geometry(kit)
    axis = next(f for f in geometry.features if f.fid == fid_of(geometry, "H01")).position
    aligned = add_element(kit, geometry, "X01", kind, dict(axis), ["-Z"])
    off = add_element(kit, geometry, "X02", kind, {"x": axis["x"] + 30, "y": axis["y"]}, ["-Z"])
    plan = route(kit, geometry)
    op70 = ops(plan)["OP70"]
    assert op70.status == "conditional" and op70.reason_code == "SETUP_UNCONFIRMED"
    assert {aligned, off} <= set(op70.features)
    assert not [op for op in plan.ops if op.status == "blocked"]
    question = next(q for q in plan.questions if q.qid == "A3-ANCHOR-OP70")
    assert question.severity == "warn" and question.affected_ops == [op70.seq]
    assert off in question.text and aligned not in question.text and "не соосен оси H01" in question.text
    assert "переустанова" in question.what_to_clarify and "ОК технического контроля" in question.default_assumed
    assert_questions_filled(plan)
    # Если A4 вынесла в блокировку только элемент без оси, у оставшейся операции есть привязка.
    refusals = [
        Infeasibility(op_code="OP70", machine_id=m, reason_code="TEST", features=[off]) for m in ("M01", "M02", "M03")
    ]
    after_split = route(kit, geometry, refusals=refusals)
    assert ops(after_split)["OP70"].status == "planned"
    assert all(q.qid != "A3-ANCHOR-OP70" for q in after_split.questions)
    # Якорь соосного элемента сохраняется: блокировка операции оси делает OP70 условной.
    axis_op = next(op.op_code for op in plan.ops if op.op_code and fid_of(geometry, "H01") in op.features)
    refusals = [Infeasibility(op_code=axis_op, machine_id=m, reason_code="TEST") for m in ("M01", "M02", "M03")]
    plan = route(kit, geometry, refusals=refusals)
    assert ops(plan)["OP70"].status == "conditional"
    # Операции OP70 нет в A05_02: элемент снизу по-прежнему блокируется с RESOURCE_MISSING.
    kit.operations.pop("OP70")  # SYNTHETIC
    plan = route(kit, geometry)
    assert ops(plan)[f"unsupported:{off}"].reason_code == "RESOURCE_MISSING"


def test_equal_levels_name_transfer_as_deciding_criterion():
    """Равные уровни, но выбран станок с большей оценкой: текст называет перенос OP15 (U04), а не риск."""
    kit = set_available(kit_of(), M02="no")
    plan = route(kit)
    effect = ops(plan)["OP40"].decision.risk_effect
    assert ops(plan)["OP40"].machine_id == "M01"
    assert effect.startswith("Уровни равны (low); выбран M01, чтобы не добавлять межоперационное перемещение OP15")
    assert "M03 2.0e-07 меньше, чем M01 3.0e-07" in effect and "U04" in effect
    assert "меньшей оценкой риска A6" not in effect
    # Предел оборотов M02 исключает его для OP20: OP10 остаётся на M01 вместе с OP20.
    kit = kit_of()
    kit.machines["M02"] = kit.machines["M02"].model_copy(update={"max_spindle_rpm": 4000.0})  # SYNTHETIC
    plan = route(kit)
    assert ops(plan)["OP10"].machine_id == "M01"
    assert "M02 1.3e-07 меньше, чем M01 3.0e-07" in ops(plan)["OP10"].decision.risk_effect
    # Меньшая оценка недопустима для второй операции установа OP50/OP60: так и написано.
    kit = set_available(kit_of(), M02="no")
    refusal = [Infeasibility(op_code="OP60", machine_id="M03", reason_code="TEST")]
    plan = route(kit, refusals=refusal)
    assert ops(plan)["OP50"].machine_id == "M01"
    assert "не допустимы для второй операции общего установа OP50/OP60" in ops(plan)["OP50"].decision.risk_effect


def mode_conflict(kit, code="OP20", machine="M01"):
    """Отказ transition_conflict для операции на станке."""
    return a3_route.transition_conflict(kit, code, kit.machines[machine])


def test_transition_conflict_names_actual_cause():
    """Пустой диапазон режима, не заданный предел станка и непересечение различаются кодом и текстом."""
    kit = kit_of()
    assert mode_conflict(kit) is None
    mode = kit.transitions[kit.operations["OP20"].transition_ids[0]]["cutting_resource_id"]
    row = dict(kit.modes[mode])
    machine = kit.machines["M01"]
    cases = [
        ({"n_max_rpm": "1"}, {}, "MODE_RANGE_EMPTY", f"n_min_rpm {row['n_min_rpm']} > n_max_rpm 1"),
        ({}, {"max_spindle_rpm": None}, "RPM_LIMIT_MISSING", "не задан max_spindle_rpm"),
        ({}, {"max_spindle_rpm": 1.0}, "RPM_RANGE_EMPTY", f"{row['n_min_rpm']} об/мин > max_spindle_rpm станка 1"),
        (
            {"feed_max_mm_min": "1"},
            {},
            "MODE_RANGE_EMPTY",
            f"feed_min_mm_min {row['feed_min_mm_min']} > feed_max_mm_min 1",
        ),
        ({}, {"max_feed_mm_min": None}, "FEED_LIMIT_MISSING", "не задан max_feed_mm_min"),
        ({}, {"max_feed_mm_min": 1.0}, "FEED_RANGE_EMPTY", "мм/мин > max_feed_mm_min станка 1"),
        ({"material": "SYNTHETIC"}, {}, "NO_MODE_ROW", "задан для материала «SYNTHETIC»"),
        ({"tool_id": "T99"}, {}, "NO_MODE_ROW", "задан для инструмента T99"),
        ({"machine_ids": "M99"}, {}, "NO_MODE_ROW", "не задан для станка M01"),
    ]
    for mode_update, machine_update, code, text in cases:
        kit.modes[mode] = {**row, **mode_update}  # SYNTHETIC
        kit.machines["M01"] = machine.model_copy(update=machine_update)
        conflict = mode_conflict(kit)
        assert conflict and conflict[0] == code and text in conflict[1], (code, conflict)
        assert "выше предела" not in conflict[1]


def test_bottom_step_axis_from_reamed_hole_and_predecessor():
    """Ось ступени снизу ищется среди всех отверстий; блокировка оси делает OP70 условной."""
    kit = kit_of()
    for key in kit.operations["OP70"].transition_ids:
        kit.transitions[key] = {**kit.transitions[key], "action": kit.transitions[key]["action"].replace("H01", "H04")}
    geometry = synthetic_geometry(kit)
    reamed = fid_of(geometry, "H04")
    position = next(f for f in geometry.features if f.fid == reamed).position
    add_element(kit, geometry, "X01", "bottom_step", dict(position), ["-Z"])
    plan = route(kit, geometry)
    assert ops(plan)["OP70"].status == "planned"
    refusals = [Infeasibility(op_code="OP60", machine_id=m, reason_code="TEST") for m in ("M01", "M02", "M03")]
    plan = route(kit, geometry, refusals=refusals)
    assert ops(plan)["OP60"].status == "blocked"
    assert ops(plan)["OP70"].status == "conditional" and ops(plan)["OP70"].reason_code == "PREDECESSOR_BLOCKED"


@pytest.mark.parametrize(
    ("table", "key", "text"),
    [
        ("resources", "T05", "T05"),
        ("modes", "RES_POCK_F", "RES_POCK_F"),
        ("transitions", "P30B", "P30B"),
    ],
)
def test_removed_catalog_row_blocks_with_resource_missing(table, key, text):
    """Убранная строка справочника блокирует операцию с RESOURCE_MISSING и вопросом."""
    kit = kit_of()
    getattr(kit, table).pop(key)  # SYNTHETIC: строка убрана из справочника
    plan = route(kit)
    blocked = [op for op in plan.ops if op.status == "blocked"]
    assert blocked and all(op.reason_code == "RESOURCE_MISSING" for op in blocked)
    assert any(text in q.text and text in q.what_to_clarify for q in plan.questions)
    assert all(op.op_code or op.name.endswith("нет строки справочника") for op in blocked)
    assert_questions_filled(plan)


def test_machine_row_removed_from_a05_01():
    """Станок убран из A05_01: операция уходит на другой, кандидат помечен NOT_IN_A05_01."""
    kit = kit_of()
    kit.machines.pop("M02")  # SYNTHETIC: станок убран из A05_01, но остался в A05_02
    plan = route(kit)
    assert ops(plan)["OP10"].machine_id == "M01"
    assert "NOT_IN_A05_01" in {c.reason_code for c in ops(plan)["OP10"].candidates}


def test_norms_depend_on_kit():
    """Причины применимости пунктов A04 зависят от данных комплекта."""
    kit = kit_of()
    report = a1_norms.run(kit).payload
    reasons = {rule.rule_id: rule.reason for rule in report.rules}
    assert "OP10" in reasons["U03"] and "28.11.2026 09:00" in reasons["U08"]
    assert all(rule.source.row_key == rule.rule_id for rule in report.rules)
    for row in kit.requirements.values():  # SYNTHETIC: без допусков и предельных значений
        row.update(lower_deviation="", upper_deviation="", parameter=row["parameter"].replace("_макс", ""))
    kit.operations = {
        code: op.model_copy(update={"machine_ids": op.machine_ids[:1]}) for code, op in kit.operations.items()
    }
    changed = a1_norms.run(kit).payload
    assert "U02" in {rule.rule_id for rule in changed.not_applicable}
    assert {rule.rule_id: rule.reason for rule in changed.rules}["U03"] != reasons["U03"]


def test_route_facts_let_correct_explanation_pass():
    """Факты A3 для LLM пропускают корректное пояснение и отсекают выдуманные числа."""
    plan = route(kit_of())
    context = json.dumps(route_facts(plan), ensure_ascii=False, sort_keys=True)
    text = "M02 выбран вместо M01: риск 1.3e-07 ниже 3.0e-07; M03 не выполняет OP30, U03."
    assert fact_tokens(text) <= fact_tokens(context)
    assert not fact_tokens("Для уступа нужна фреза Ø999.") <= fact_tokens(context)


def test_active_failure_reason_and_effect():
    """Станок в отказе по A6: причина ACTIVE_FAILURE в вопросе и в тексте «замены нет»."""
    kit = kit_of()
    failed = synthetic_forecast(kit, M01={"risk": None, "level": "unknown", "status": "in_failure"})
    plan = route(kit, forecast=failed)
    assert ops(plan)["OP10"].machine_id == "M02"
    assert "M01 — отказ активен" in ops(plan)["OP10"].decision.risk_effect
    plan = route(set_available(kit_of(), M02="no"), forecast=failed)
    op = ops(plan)["OP10"]
    assert op.status == "blocked" and op.reason_code == "ACTIVE_FAILURE"
    question = next(q for q in plan.questions if q.qid == "A3-OP10")
    assert "M01: отказ активен" in question.text and "M01" in question.what_to_clarify
    assert_questions_filled(plan)

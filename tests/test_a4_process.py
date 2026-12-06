"""A4 (переходы, режимы, выполнимость) прямыми вызовами: A1 → A2 → (A3 ↔ A4) без CLI и A5.

Комплекты — настоящие NP-01…NP-04. Изменённые условия — SYNTHETIC-копии справочников во
временной папке pytest (в копию кладётся файл SYNTHETIC.txt). Прогноз A6 — SYNTHETIC.
"""

import ast
import csv
import re
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from cncplan.agents import a1_norms, a3_route
from cncplan.agents.a2_geometry.agent import analyze_kit
from cncplan.agents.a4_process.agent import formed_bases, rebase_qid, rebase_question, refusal, setup_text
from cncplan.agents.a4_process.agent import run as a4_run
from cncplan.agents.a4_process.facts import Bound, Depth, op_facts
from cncplan.agents.a4_process.feasibility import check_pair, check_reach, check_transition
from cncplan.agents.a4_process.inspection import build_lines, instrument_check, parse_instrument
from cncplan.agents.a4_process.modes import select_mode
from cncplan.agents.a4_process.tables import Shop, fmt, num
from cncplan.contracts.forecast import ForecastReport
from cncplan.io.kit_loader import load_kit
from cncplan.orchestrator.runner import RunContext, validated_result

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "03_Новые_детали_и_чертежи"
COMMON = "00_Общие_материалы"
TEAMS = [DATA / f"Команда_{n}" for n in range(1, 5)]
MAX_ITERATIONS = 5


# ---------- помощники ----------


def copy_kit(tmp_path: Path, team: Path, table: str | None = None, edit=None) -> Path:
    """SYNTHETIC: копия общего каталога и комплекта; `edit(rows)` правит строки таблицы `table` (A05_01…)."""
    root = tmp_path / "kit"
    shutil.copytree(DATA / COMMON, root / COMMON)
    shutil.copytree(team, root / team.name)
    (root / "SYNTHETIC.txt").write_text("SYNTHETIC: изменённая копия комплекта для теста A4\n", encoding="utf-8")
    if table:
        path = next((root / COMMON).rglob(f"!{table}*.csv"))
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            columns, rows = reader.fieldnames, list(reader)
        rows = edit(rows)
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
    return root / team.name


def synthetic_forecast(kit) -> ForecastReport:
    """SYNTHETIC-прогноз: риск растёт по порядку станков (первый — низкий)."""
    levels = (("low", 0.05), ("medium", 0.2), ("high", 0.8))
    return ForecastReport.model_validate(
        {
            "data_type": "SYNTHETIC",
            "forecasts": [
                {
                    "machine_id": machine,
                    "as_of": kit.order.as_of.isoformat(),
                    "risk": levels[min(i, 2)][1],
                    "level": levels[min(i, 2)][0],
                    "status": "ok",
                }
                for i, machine in enumerate(kit.machine_tool_ids())
            ],
        }
    )


def plan(kit_dir: Path, tmp_path: Path) -> dict:
    """Цикл A3 ↔ A4 как в раннере: отказы A4 копятся и передаются A3, прошлый A4 — в ctx.results."""
    kit = load_kit(kit_dir)
    norms = a1_norms.run(kit)
    geometry = analyze_kit(kit)
    forecast = synthetic_forecast(kit)
    refusals, processes, routes = [], [], []
    results = {"A1": norms, "A2": geometry}
    for iteration in range(1, MAX_ITERATIONS + 1):
        route = a3_route.run(kit, norms.payload, geometry.payload, forecast, refusals, iteration)
        results["A3"] = route
        process = validated_result("A4", a4_run(RunContext(kit, kit.order.as_of, tmp_path, dict(results))))
        results["A4"] = process
        routes.append(route)
        processes.append(process)
        if not process.payload.infeasible:
            break
        refusals.extend(process.payload.infeasible)
    return {"kit": kit, "geometry": geometry.payload, "routes": routes, "processes": processes}


def set_cell(key_column: str, keys: set[str], column: str, value: str):
    """Правка для copy_kit: в строках с ключом из `keys` ставит `column` = `value`."""

    def edit(rows):
        for row in rows:
            if row[key_column] in keys:
                row[column] = value
        return rows

    return edit


def all_questions(result: dict) -> list:
    """Вопросы последней итерации A3 и A4."""
    route, process = result["routes"][-1], result["processes"][-1]
    return [*route.questions, *route.payload.questions, *process.questions]


def op_facts_for(shop: Shop, geometry, op):
    """Факты операции маршрута так же, как их собирает A4."""
    tids = shop.transition_ids(op.op_code)
    actions = [shop.transition(t).get("action", "") for t in tids]
    return tids, op_facts(shop, geometry, op.requirement_ids, op.features, actions)


@pytest.fixture(scope="module")
def regular(tmp_path_factory):
    """Штатные прогоны NP-01…NP-04 (без изменений условий)."""
    return {team.name: plan(team, tmp_path_factory.mktemp(team.name)) for team in TEAMS}


# ---------- штатные комплекты ----------


@pytest.mark.parametrize("team", [t.name for t in TEAMS])
def test_regular_kit_is_feasible_with_clean_checks(regular, team):
    """NP-01…NP-04: одна итерация, без отказов; проверки без дублей; ссылки «см. вопрос» не висят."""
    result = regular[team]
    process = result["processes"][-1]
    assert len(result["processes"]) == 1 and process.payload.infeasible == []
    qids = {q.qid for q in all_questions(result)}
    for card in process.payload.op_cards:
        for qid in re.findall(r"см\. вопрос ([\w-]+)", card["setup_text"] + card["risk_note"]):
            assert qid in qids, (card["card_id"], qid)
        assert re.search(r"уровень (низкий|средний|высокий|не определён)", card["risk_note"]), card["risk_note"]
    for row in process.payload.feasibility_table:
        pairs = [(c["check"], c["text"]) for c in row["checks"]]
        assert len(pairs) == len(set(pairs)), row


@pytest.mark.parametrize("team", [t.name for t in TEAMS])
def test_reach_uses_element_depth_not_cut(regular, team):
    """Вылет сверяется с глубиной элемента (A02), а не со съёмом чернового/чистового перехода."""
    result = regular[team]
    shop = Shop(result["kit"])
    checked = 0
    for op in result["routes"][-1].payload.ops:
        if op.machine_id is None or op.op_code is None or op.status == "blocked":
            continue
        tids, facts = op_facts_for(shop, result["geometry"], op)
        for check in check_reach(shop, facts, tids):
            label = check.text.split(":", 1)[0]
            item = next((e for e in facts.items if e.label == label), None)
            if item is not None and item.depth.kind == "blind":
                assert f"≥ {fmt(item.depth.value)} + " in check.text, check.text
                checked += 1
    assert checked, "в комплекте нет глухого элемента — проверка ничего не проверила"


@pytest.mark.parametrize("team", [t.name for t in TEAMS])
def test_pre_ream_drilling_checks_allowance(regular, team):
    """Подготовительное сверление: Ø инструмента меньше нижнего предела, припуск под развёртку посчитан."""
    process = regular[team]["processes"][-1]
    allowance = [
        c
        for row in process.payload.feasibility_table
        if row["chosen"]
        for c in row["checks"]
        if c["check"] == "allowance"
    ]
    assert allowance and all(c["ok"] and "припуск под окончательную обработку" in c["text"] for c in allowance)


# ---------- выполнимость по элементам ----------


def test_partial_refusal_names_only_failed_elements(regular):
    """Узкий SYNTHETIC-карман в операции: отказ только на его fid, штатный карман остаётся."""
    result = regular["Команда_3"]
    shop = Shop(result["kit"])
    route = result["routes"][-1].payload
    op, tids, facts, pocket = next(
        (op, tids, facts, e)
        for op in route.ops
        if op.machine_id and op.op_code
        for tids, facts in [op_facts_for(shop, result["geometry"], op)]
        for e in facts.items
        if e.closed_width and e.fids
    )
    narrow = replace(pocket, element_id="SYN-P", fids=["SYN-F"], closed_width=Bound(0.5, [], "SYNTHETIC ширина 0,5 мм"))
    facts.items.append(narrow)
    checks = check_pair(shop, op.op_code, op.machine_id, tids, facts, set(), result["geometry"].bbox)
    failed = [c for c in checks if not c.ok]
    assert failed and all(c.elements == ["SYN-P"] for c in failed)
    item = refusal(op, op.machine_id, failed, facts)
    assert item.features == ["SYN-F"] and item.reason_code == "TOOL_DIA_GT_WIDTH"
    assert "Остальные элементы" in item.text and pocket.label in item.text

    # Если невыполнимы все элементы операции — отказ на всю операцию (features пуст).
    facts.items[:] = [replace(e, closed_width=Bound(0.5, [], "SYNTHETIC")) for e in facts.items]
    failed = [
        c for c in check_pair(shop, op.op_code, op.machine_id, tids, facts, set(), result["geometry"].bbox) if not c.ok
    ]
    assert refusal(op, op.machine_id, failed, facts).features == []


# ---------- возврат A4 → A3 на изменённых справочниках ----------


def test_positioning_refusal_returns_to_a3(regular, tmp_path):
    """SYNTHETIC A05_01: у станка первой итерации точность позиционирования хуже допусков.

    A4 отказывает (POSITIONING_LIMIT, знак «>»), A3 перепланирует, исходная причина видна
    в итоговой таблице выполнимости.
    """
    base = regular["Команда_3"]
    machine = next(op.machine_id for op in base["routes"][0].payload.ops if op.features and op.machine_id)
    kit_dir = copy_kit(
        tmp_path, DATA / "Команда_3", "A05_01", set_cell("machine_id", {machine}, "positioning_limit_mm", "10")
    )
    result = plan(kit_dir, tmp_path)
    first = result["processes"][0].payload.infeasible
    refused = [i for i in first if i.machine_id == machine and i.reason_code == "POSITIONING_LIMIT"]
    assert refused and all("positioning 10 мм" in i.text and " > " in i.text for i in refused)
    assert len(result["processes"]) > 1
    final_route = result["routes"][-1].payload
    final = result["processes"][-1].payload
    for item in refused:
        op = next(o for o in final_route.ops if o.op_code == item.op_code)
        assert op.machine_id != machine
        row = next(r for r in final.feasibility_table if r["op_code"] == item.op_code and r["machine_id"] == machine)
        assert "POSITIONING_LIMIT" in " ".join(c["text"] for c in row["checks"]), row


def test_reach_refusal_reason_kept_in_blocked_card(regular, tmp_path):
    """SYNTHETIC A06_01: вылет инструментов первой операции резания 0,5 мм → TOOL_REACH на всех станках.

    После перепланирования лист-заглушка и вопросы называют TOOL_REACH, а не только «отклонён A4».
    """
    base = regular["Команда_3"]
    shop = Shop(base["kit"])
    op = next(
        o
        for o in base["routes"][0].payload.ops
        if o.machine_id
        and o.op_code
        and any(shop.transition(t).get("cutting_resource_id") for t in shop.transition_ids(o.op_code))
    )
    tools = {shop.transition(t).get("tool_id") for t in shop.transition_ids(op.op_code)} - {""}
    kit_dir = copy_kit(tmp_path, DATA / "Команда_3", "A06_01", set_cell("resource_id", tools, "work_length_mm", "0.5"))
    result = plan(kit_dir, tmp_path)
    assert any(i.reason_code == "TOOL_REACH" for p in result["processes"] for i in p.payload.infeasible)
    final = result["processes"][-1].payload
    card = next(c for c in final.blocked_cards if c["op_code"] == op.op_code)
    assert "TOOL_REACH" in card["block_reason"] and "вылет" in card["feasibility_text"]
    blocking = [q for q in all_questions(result) if q.severity == "blocker" and "TOOL_REACH" in q.text]
    assert blocking


def test_blocked_inspection_keeps_single_card(regular, tmp_path):
    """SYNTHETIC A05_01: рабочие места контроля недоступны → одна ОК ТК со статусом blocked, без второй заглушки."""
    kit = regular["Команда_3"]["kit"]
    inspection = next(
        op
        for op in regular["Команда_3"]["routes"][-1].payload.ops
        if op.op_code and op.op_code == regular["Команда_3"]["processes"][-1].payload.inspection_card["op_code"]
    )
    places = set(kit.operations[inspection.op_code].machine_ids)
    kit_dir = copy_kit(tmp_path, DATA / "Команда_3", "A05_01", set_cell("machine_id", places, "available", "no"))
    result = plan(kit_dir, tmp_path)
    process = result["processes"][-1]
    assert not [c for c in process.payload.blocked_cards if c["op_code"] == inspection.op_code]
    tk = process.payload.inspection_card
    assert tk["status"] == "blocked" and tk["block_reason"]
    controls = [t["control_text"] for c in process.payload.op_cards for t in c["transitions"] if t["requirement_refs"]]
    assert controls and all("контроль не назначен" in text for text in controls)
    question = next(q for q in process.questions if q.qid == "A4-TK-BLOCKED")
    assert question.what_to_clarify and question.default_assumed


def test_cards_on_blocked_bases_are_conditional(regular, tmp_path):
    """SYNTHETIC A05_01: станки первой операции (формирует базы) недоступны → последующие ОК условные."""
    kit = regular["Команда_3"]["kit"]
    first = regular["Команда_3"]["routes"][-1].payload.ops[0]
    kit_dir = copy_kit(
        tmp_path,
        DATA / "Команда_3",
        "A05_01",
        set_cell("machine_id", set(kit.operations[first.op_code].machine_ids), "available", "no"),
    )
    result = plan(kit_dir, tmp_path)
    process = result["processes"][-1]
    assert any(c["op_code"] == first.op_code for c in process.payload.blocked_cards)
    qids = {q.qid for q in all_questions(result)}
    assert process.payload.op_cards
    for card in process.payload.op_cards:
        assert card["status"] == "conditional", card["card_id"]
        assert "Условно: базы" in card["setup_text"]
        assert re.search(r"см\. вопрос ([\w-]+)", card["setup_text"]).group(1) in qids
        # Рядом с номером вопроса — его суть словами (что уточнить), а не только qid.
        qid, gist = re.search(r"см\. вопрос ([\w-]+) — ([^)]+)\)", card["setup_text"]).groups()
        question = next(q for q in all_questions(result) if q.qid == qid)
        expected = question.what_to_clarify.rstrip(". ")
        assert gist == expected[:1].lower() + expected[1:]


def test_missing_reference_rows_do_not_raise(regular, tmp_path):
    """Отсутствующие инструмент, режим или переход → отказ с кодом, а не исключение; прогон без инструмента идёт."""
    result = regular["Команда_3"]
    kit = result["kit"].model_copy(deep=True)
    shop = Shop(kit)
    machine = next(m for m in kit.machine_tool_ids())
    tid = next(
        t
        for t, row in kit.transitions.items()
        if row.get("tool_id")
        and row.get("cutting_resource_id")
        and machine in kit.resources.get(row["tool_id"], {}).get("machine_ids", "")
    )
    row = kit.transitions[tid]
    kit.modes.pop(row["cutting_resource_id"])
    assert "MODE_MISSING" in {c.reason_code for c in check_transition(shop, tid, machine)}
    kit.resources.pop(row["tool_id"])
    assert "TOOL_MISSING" in {c.reason_code for c in check_transition(shop, tid, machine)}
    assert check_transition(shop, "SYN-NO-TRANSITION", machine)[0].reason_code == "TRANSITION_MISSING"

    # SYNTHETIC A06_01 без режущего инструмента: прогон проходит, позиция заблокирована с причиной.
    tool = row["tool_id"]
    kit_dir = copy_kit(
        tmp_path, DATA / "Команда_3", "A06_01", lambda rows: [r for r in rows if r["resource_id"] != tool]
    )
    planned = plan(kit_dir, tmp_path)
    blocked = planned["processes"][-1].payload.blocked_cards
    assert blocked and all(card["feasibility_text"] for card in blocked)


def test_changed_machine_limits_reach_modes(regular, tmp_path):
    """SYNTHETIC A05_01 с пониженными n_max и F_max: режимы в ОК не выше предела, источник — изменённый файл."""
    kit = regular["Команда_3"]["kit"]
    limits = {}
    for machine_id in kit.machine_tool_ids():
        machine = kit.machines[machine_id]
        limits[machine_id] = (round(machine.max_spindle_rpm * 0.5), round(machine.max_feed_mm_min * 0.5))

    def edit(rows):
        for row in rows:
            if row["machine_id"] in limits:
                row["max_spindle_rpm"], row["max_feed_mm_min"] = map(str, limits[row["machine_id"]])
        return rows

    kit_dir = copy_kit(tmp_path, DATA / "Команда_3", "A05_01", edit)
    process = plan(kit_dir, tmp_path)["processes"][-1].payload
    modes = [(card["machine"], t["mode"]) for card in process.op_cards for t in card["transitions"] if t["mode"]]
    assert modes
    for machine_id, mode in modes:
        n_max, f_max = limits[machine_id]
        assert mode["n"]["value"] <= n_max and mode["F"]["value"] <= f_max
        assert f"{fmt(n_max)} {machine_id}" in mode["n"]["derivation"]
        refs = [s for s in mode["n"]["sources"] if s["column"] == "max_spindle_rpm"]
        assert refs and str(tmp_path) in refs[0]["file"]


# ---------- карты, вопросы, ОК ТК ----------


def test_rebase_question_matches_card_reference(regular):
    """Переустанов на сторону A (-Z): карта ссылается на вопрос, и он заполнен (что уточнить, что принято)."""
    result = regular["Команда_3"]
    shop = Shop(result["kit"])
    op = next(o for o in result["routes"][-1].payload.ops if o.machine_id and o.features and o.op_code)
    tids, facts = op_facts_for(shop, result["geometry"], op)
    facts.side = "-Z"  # SYNTHETIC: тот же элемент, обработанный после переустанова
    lines = {line.requirement_id: line for line in build_lines(shop)[0]}
    text = setup_text(shop, op.machine_id, facts, tids, rebase_qid(op))
    question = rebase_question(shop, op, facts, lines)
    assert f"см. вопрос {question.qid}" in text
    assert question.what_to_clarify and question.default_assumed and op.seq in question.affected_ops


@pytest.mark.parametrize("team", [t.name for t in TEAMS])
def test_setup_rests_only_on_ready_bases(regular, team):
    """Ни одна ОК не опирается на базу, которую формирует сама или которая ещё не сформирована.

    Порядок баз берётся из маршрута: база готова после операции, к которой A3 привязал её строки A02.
    """
    result = regular[team]
    shop = Shop(result["kit"])
    cards = {c["seq"]: c for c in result["processes"][-1].payload.op_cards}
    inspection = result["processes"][-1].payload.inspection_card["seq"]
    bases = [name for name, _ in shop.base_elements()]
    assert bases
    ready: set[str] = set()
    forming_seen = 0
    for op in result["routes"][-1].payload.ops:
        if op.seq == inspection:
            continue
        rows = [(rq, shop.kit.requirements[rq]) for rq in op.requirement_ids if rq in shop.kit.requirements]
        here = formed_bases(shop, rows)
        card = cards.get(op.seq)
        if card is not None:
            text = card["setup_text"]
            for name in bases:
                if name not in ready:
                    assert not re.search(rf"\b{name} \(\d точк", text), (card["card_id"], name, text)
            if here and "Установ 1" not in text:
                forming_seen += 1
                assert f"базы {', '.join(here)} формируются в этой операции" in text
                assert "чернов" in text
        ready.update(here)
    assert forming_seen, "в маршруте нет операции, формирующей базы схемой на плите"


def test_first_op_forming_primary_base_does_not_rest_on_it(regular):
    """SYNTHETIC: операция без переустанова формирует все базы → опора на заготовку, не на A/B/C."""
    result = regular["Команда_3"]
    shop = Shop(result["kit"])
    route = result["routes"][-1].payload
    op = next(
        o
        for o in route.ops
        if o.machine_id
        and o.op_code
        and formed_bases(
            shop, [(rq, shop.kit.requirements[rq]) for rq in o.requirement_ids if rq in shop.kit.requirements]
        )
        and not any(
            "переустанов" in shop.transition(t).get("action", "").casefold() for t in shop.transition_ids(o.op_code)
        )
    )
    tids, facts = op_facts_for(shop, result["geometry"], op)
    text = setup_text(shop, op.machine_id, facts, tids, rebase_qid(op), ready=set())
    primary = shop.base_elements()[0][0]
    assert f"вместо {primary} (черновая база)" in text
    assert not re.search(r"\b[A-ZА-Я] \(\d точк", text), text
    # После формирования всех баз та же операция получает обычную схему 3-2-1 (готовые базы).
    later = op_facts_for(shop, result["geometry"], op)[1]
    later.rows = []
    full = setup_text(shop, op.machine_id, later, tids, rebase_qid(op), ready={n for n, _ in shop.base_elements()})
    assert f"Схема 3-2-1: опора на {primary} (3 точки)" in full


def test_inspection_questions_address_route_seq(regular):
    """SYNTHETIC A02 без СИ и с нечисловым значением: вопросы A4-SI/A4-VAL адресованы номеру операции контроля."""
    base = regular["Команда_3"]
    kit = base["kit"].model_copy(deep=True)
    numeric_rq = next(rq for rq, row in kit.requirements.items() if num(row["nominal_or_limit"]) is not None)
    kit.requirements[numeric_rq]["measurement_id"] = ""
    text_rq = next(
        rq
        for rq, row in kit.requirements.items()
        if rq != numeric_rq and "базов" not in row.get("feature_type", "").casefold()
    )
    kit.requirements[text_rq]["nominal_or_limit"] = "SYNTHETIC без числа"
    results = {"A1": a1_norms.run(kit), "A2": analyze_kit(kit), "A3": base["routes"][-1]}
    process = a4_run(RunContext(kit, kit.order.as_of, ROOT, results))
    seq = process.payload.inspection_card["seq"]
    assert seq and not seq.startswith("OP")
    asked = {q.qid: q.affected_ops for q in process.questions if q.qid.startswith(("A4-SI-RQ", "A4-VAL-"))}
    assert f"A4-SI-{numeric_rq}" in asked and f"A4-VAL-{text_rq}" in asked
    assert all(ops == [seq] for ops in asked.values()), asked


def test_instrument_kind_is_checked(regular):
    """СИ не того вида величины: Ra не измеряют КИМ/штангенциркулем, размер — не профилометром."""
    kit = regular["Команда_3"]["kit"]
    shop = Shop(kit)
    infos = [info for rid in kit.resources if (info := parse_instrument(shop, rid)) and info.lo is not None]
    roughness = next(i for i in infos if i.roughness)
    sizer = next(i for i in infos if not i.roughness and not i.visual)
    ra_row = next(r for r in kit.requirements.values() if r.get("parameter", "").casefold().startswith("ra"))
    size_row = next(r for r in kit.requirements.values() if r.get("parameter", "").casefold() == "диаметр")
    fits, note = instrument_check(shop, sizer, ra_row, None, num(ra_row["nominal_or_limit"]))
    assert fits is False and "шероховатость" in note
    fits, note = instrument_check(shop, roughness, size_row, None, num(size_row["nominal_or_limit"]))
    assert fits is False and "только шероховатость" in note


def test_passes_are_reported_for_each_pocket(regular):
    """Несколько глухих элементов в операции: вывод ap называет проходы каждого (SYNTHETIC второй элемент)."""
    result = regular["Команда_3"]
    shop = Shop(result["kit"])
    op, tids, facts = next(
        (op, tids, facts)
        for op in result["routes"][-1].payload.ops
        if op.machine_id and op.op_code
        for tids, facts in [op_facts_for(shop, result["geometry"], op)]
        if facts.depth.kind == "blind"
    )
    tid = next(
        t
        for t in tids
        if num(result["kit"].modes.get(shop.transition(t).get("cutting_resource_id", ""), {}).get("ap_max_mm"))
    )
    other = Depth(facts.depth.value / 2, "blind", [], "SYNTHETIC глубина второго кармана")
    mode, _ = select_mode(shop, tid, op.machine_id, facts.depth.value, facts.depth, [("SYN-P", other.value, other)])
    assert "SYN-P: съём" in mode.ap.derivation and "прох." in mode.ap.derivation.split("SYN-P")[1]


def test_a4_code_has_russian_docstrings():
    """Правило 8: у модуля, каждого класса и функции A4 — докстринг на русском."""
    missing = []
    for path in (ROOT / "src" / "cncplan" / "agents" / "a4_process").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        nodes = [tree, *(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef)))]
        for node in nodes:
            doc = ast.get_docstring(node)
            if not doc or not re.search(r"[а-яё]", doc, re.IGNORECASE):
                missing.append(f"{path.name}:{getattr(node, 'name', '<module>')}")
    assert not missing, missing

"""3D-модель детали для веб-интерфейса: сетка треугольников из STEP и объёмы, которые снимает каждый элемент.

Сетку строит OpenCascade — та же библиотека, которой A2 разбирает STEP. Деталь переносится в систему
баз A/B/C (нижний угол габарита в нуле), как координаты элементов в 02_geometry.json.

Снимаемый объём элемента — пересечение полостей «габарит детали − деталь» с габаритом элемента,
который нашёл A2 (extract_geometry). Порядок элементов тот же, что у A2, поэтому номера F001, F002…
совпадают с 02_geometry.json того же STEP.

Шаги анимации берутся из маршрута A3 (03_route.json):
- элемент снимается первой незаблокированной операцией, в которой он назначен;
- припуск заготовки по оси снимается первой станочной операцией, у которой есть требование A02
  к детали в целом по этой оси: габарит или толщина «…_X/_Y/_Z» или база («z=0» из datum A2);
- вид шага (kind) — по данным, а не по коду операции: blocked — позиция заблокирована; cut — снимает
  элементы или припуск; finish — проходит по уже снятому элементу (развёртывание); edges — станок со
  шпинделем без элементов (снятие заусенцев по кромкам); inspect — не станок, но есть требования A02
  (контроль); move — не станок и без требований (перемещение).
Номера операций и элементов в коде не заданы: всё читается из файлов прогона.
"""

import re
import threading
from pathlib import Path

from OCP.BRep import BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Shape

from cncplan.agents.a2_geometry.brep import AXES, Bounds, extract_geometry, read_solid, subshapes
from cncplan.io.kit_loader import (
    COMMON_DIRECTORY,
    files_under,
    participant_path,
    read_order,
    read_table,
    single_file,
    source_ref,
)

from .summary import payload, read_json

# Наибольшее отклонение хорды от поверхности — доля наибольшего габарита детали
# (для детали 100 мм это 0,08 мм: отверстие Ø6,6 получает около 40 граней по окружности).
DEFLECTION_SHARE = 0.0008
# Наибольший угол между соседними гранями сетки, рад.
ANGULAR_DEFLECTION = 0.3
# Знаков после запятой в координатах, мм.
DIGITS = 3
# Параметр A02 с осью в конце: «Габарит_X», «Толщина_Z».
AXIS_SUFFIX = re.compile(r"_([XYZ])$", re.IGNORECASE)
# База из datum A2: «z=0» → ось z.
DATUM_PLANE = re.compile(r"^\s*([xyz])\s*=", re.IGNORECASE)

# Готовые модели по SHA-256 STEP и размеру заготовки: OCC считает их секунды, сервер отдаёт повторно.
CACHE: dict[tuple, dict] = {}
# OCC не рассчитан на одновременные вызовы из потоков ThreadingHTTPServer.
LOCK = threading.Lock()


def triangles(shape: TopoDS_Shape, origin: tuple[float, float, float], deflection: float) -> dict:
    """Сетка формы: координаты вершин (x, y, z подряд, мм от origin) и тройки индексов треугольников.

    Вершины у каждой грани свои: на рёбрах между гранями нормали в браузере не сглаживаются.
    У грани с обратной ориентацией обход треугольников меняется, чтобы нормали смотрели наружу.
    """
    BRepMesh_IncrementalMesh(shape, deflection, False, ANGULAR_DEFLECTION, True)
    positions: list[float] = []
    indices: list[int] = []
    for item in subshapes(shape, TopAbs_FACE):
        face = TopoDS.Face_s(item)
        location = TopLoc_Location()
        poly = BRep_Tool.Triangulation_s(face, location)
        if poly is None:
            continue
        transform = location.Transformation()
        base = len(positions) // 3
        for index in range(1, poly.NbNodes() + 1):
            point = poly.Node(index).Transformed(transform)
            positions.extend(
                round(value - shift, DIGITS)
                for value, shift in zip((point.X(), point.Y(), point.Z()), origin, strict=True)
            )
        flip = face.Orientation() == TopAbs_REVERSED
        for index in range(1, poly.NbTriangles() + 1):
            triangle = poly.Triangle(index)
            a, b, c = (triangle.Value(corner) for corner in (1, 2, 3))
            if flip:
                b, c = c, b
            indices.extend((base + a - 1, base + b - 1, base + c - 1))
    return {"positions": positions, "indices": indices}


def box(lower: tuple[float, ...], upper: tuple[float, ...]) -> TopoDS_Shape:
    """Прямоугольный параллелепипед OCC по двум углам."""
    return BRepPrimAPI_MakeBox(gp_Pnt(*lower), gp_Pnt(*upper)).Shape()


def blank_box(bbox: tuple[float, float, float], blank: dict | None) -> dict | None:
    """Заготовка в системе баз: размер и нижний угол.

    Где заготовка стоит относительно детали, в задании не сказано. Принято, что припуск по каждой оси
    поровну с двух сторон — так же A4 делит припуск на торцы (глубина = (заготовка − толщина) / 2).
    """
    if not blank:
        return None
    size = [max(float(blank[axis]), extent) for axis, extent in zip(AXES, bbox, strict=True)]
    return {
        "size": dict(zip(AXES, size, strict=True)),
        "origin": [round(-(full - extent) / 2, DIGITS) for full, extent in zip(size, bbox, strict=True)],
    }


def build_model(step: Path, blank: dict | None) -> dict:
    """Модель для браузера: деталь, снимаемые объёмы элементов A2 и заготовка (если известна)."""
    digest = source_ref(step).sha256
    key = (digest, tuple(sorted((blank or {}).items())))
    with LOCK:
        if key in CACHE:
            return CACHE[key]
        solid, notes = read_solid(step)
        part = Bounds.of(solid)
        size = part.size()
        deflection = max(size) * DEFLECTION_SHARE
        geometry = extract_geometry(step)
        cut = BRepAlgoAPI_Cut(box(part.lower, part.upper), solid)
        voids = cut.Shape() if cut.IsDone() else None
        features = []
        for index, element in enumerate(geometry.elements, 1):
            lower = tuple(low + shift for low, shift in zip(element.bounds.lower, part.lower, strict=True))
            upper = tuple(high + shift for high, shift in zip(element.bounds.upper, part.lower, strict=True))
            if element.kind == "boss":
                # Бобышка — оставленный материал: снимается слой вокруг неё во весь план детали
                # на высоте бобышки, а не объём внутри её габарита
                lower = (part.lower[0], part.lower[1], lower[2])
                upper = (part.upper[0], part.upper[1], upper[2])
            mesh = None
            if voids is not None and all(high - low > 1e-6 for low, high in zip(lower, upper, strict=True)):
                common = BRepAlgoAPI_Common(voids, box(lower, upper))
                if common.IsDone():
                    mesh = triangles(common.Shape(), part.lower, deflection)
            features.append(
                {
                    "fid": f"F{index:03d}",
                    "kind": element.kind,
                    "mesh": mesh if mesh and mesh["indices"] else None,
                    "bounds": {
                        "lower": [round(value, DIGITS) for value in element.bounds.lower],
                        "upper": [round(value, DIGITS) for value in element.bounds.upper],
                    },
                    "access_dirs": list(element.access_dirs),
                }
            )
        model = {
            "sha256": digest,
            "bbox": {axis: round(extent, DIGITS) for axis, extent in zip(AXES, size, strict=True)},
            "blank": blank_box(size, blank),
            "part": triangles(solid, part.lower, deflection),
            "features": features,
            "notes": [*notes, *geometry.notes],
            "steps": [],
        }
        CACHE[key] = model
        return model


def kit_model(folder: Path) -> dict:
    """Модель по папке комплекта: STEP и заготовка из задания, без маршрута.

    Нужны только файлы детали (STEP и задание), общие справочники цеха — нет: комплект может лежать
    отдельно от 00_Общие_материалы. Задание без заготовки или не читается — модель без заготовки.
    """
    folder = participant_path(folder)
    files = [path for path in files_under(folder) if COMMON_DIRECTORY not in path.relative_to(folder).parts]
    step = single_file([p for p in files if p.suffix.lower() in {".step", ".stp"}], "STEP", [folder])
    orders = [p for p in files if p.suffix.lower() == ".docx" and "задание" in p.stem.casefold()]
    blank = None
    if len(orders) == 1:
        try:
            blank = read_order(orders[0]).blank.model_dump()
        except (OSError, ValueError):
            blank = None
    return build_model(step, blank)


def requirement_axis(row: dict[str, str] | None, linked: set[str], datum: dict) -> str | None:
    """Ось, по которой требование A02 задаёт деталь в целом (габарит, толщина, база); иначе None.

    Требования элементов, связанных A2 со STEP (карман, отверстие), припуск заготовки не задают.
    """
    if not row or row.get("element_id") in linked:
        return None
    if match := AXIS_SUFFIX.search(row.get("parameter", "")):
        return match.group(1).lower()
    plane = datum.get(row.get("element_id", ""))
    if isinstance(plane, str) and (match := DATUM_PLANE.match(plane)):
        return match.group(1).lower()
    return None


def run_files(run_dir: Path) -> dict[str, Path]:
    """Входные файлы прогона: снимки inputs/ (если есть), иначе исходные пути из manifest.json."""
    manifest = read_json(run_dir / "manifest.json", {}) or {}
    files = {}
    for key, ref in (manifest.get("source_inputs") or {}).items():
        snapshot = (manifest.get("input_snapshots") or {}).get(key)
        path = run_dir / snapshot if snapshot else Path(ref.get("file", ""))
        if path.is_file():
            files[key] = path
    return files


def route_steps(run_dir: Path, requirements: dict[str, dict[str, str]]) -> list[dict]:
    """Операции маршрута по порядку: какие элементы и припуски по осям снимает каждая."""
    route = payload(run_dir, "03_route.json") or {}
    geometry = payload(run_dir, "02_geometry.json") or {}
    machines = (read_json(run_dir / "00_kit.json", {}) or {}).get("machines") or {}
    linked = {link.get("element_id") for link in geometry.get("links") or []}
    datum = geometry.get("datum") or {}
    removed: set[str] = set()
    faced: set[str] = set()
    steps = []
    for op in route.get("ops") or []:
        blocked = op.get("status") == "blocked"
        machine = machines.get(op.get("machine_id") or "") or {}
        cutting = not blocked and machine.get("max_spindle_rpm") is not None
        features = list(op.get("features") or [])
        cut = [fid for fid in features if cutting and fid not in removed]
        axes = []
        if cutting:
            for rq in op.get("requirement_ids") or []:
                axis = requirement_axis(requirements.get(rq), linked, datum)
                if axis and axis not in faced and axis not in axes:
                    axes.append(axis)
        removed.update(cut)
        faced.update(axes)
        steps.append(
            {
                "seq": op.get("seq"),
                "op_code": op.get("op_code"),
                "name": op.get("name"),
                "machine_id": op.get("machine_id"),
                "status": op.get("status"),
                "features": features,
                "cut": cut,
                "axes": sorted(axes),
                "kind": step_kind(op, machine, cut, axes),
            }
        )
    return steps


def step_kind(op: dict, machine: dict, cut: list[str], axes: list[str]) -> str:
    """Вид шага для анимации по данным маршрута и A05_01 (см. описание модуля)."""
    if op.get("status") == "blocked":
        return "blocked"
    if cut or axes:
        return "cut"
    if op.get("features"):
        return "finish"
    if machine.get("max_spindle_rpm") is not None:
        return "edges"
    return "inspect" if op.get("requirement_ids") else "move"


def run_model(run_dir: Path) -> dict:
    """Модель прогона: STEP и заготовка из его входов, шаги — из маршрута A3."""
    files = run_files(run_dir)
    if "step" not in files:
        raise ValueError("В прогоне нет файла STEP")
    order = (read_json(run_dir / "00_kit.json", {}) or {}).get("order") or {}
    model = build_model(files["step"], order.get("blank"))
    requirements = {}
    if "A02" in files:
        _, rows = read_table(files["A02"])
        requirements = {row["requirement_id"]: row for row in rows if row.get("requirement_id")}
    return {**model, "steps": route_steps(run_dir, requirements)}

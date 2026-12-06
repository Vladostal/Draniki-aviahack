"""Загрузка своего комплекта через веб-интерфейс: проверка файлов, сборка папки, сквозной расчёт.

Файлы берутся из комплекта NP-03; задание переводится в CSV «Параметр,Значение». Изменённые справочники
(выключенный станок, чужая деталь в A02) — SYNTHETIC-модификации для проверки.
"""

import base64
import csv
import io
import json
from pathlib import Path
from urllib.parse import quote

import pytest
import test_web as tw

from cncplan.io.kit_loader import load_kit, order_cells, read_order
from cncplan.web.uploads import UploadError, classify, save_kit

DATA = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи"
KIT = DATA / "Команда_3"
COMMON = DATA / "00_Общие_материалы"


def order_csv(path: Path) -> bytes:
    """Задание из Word → CSV «Параметр,Значение» (U06: UTF-8 с BOM)."""
    stream = io.StringIO()
    csv.writer(stream).writerows(order_cells(path).items())
    return ("﻿" + stream.getvalue()).encode("utf-8")


def kit_files(**override: bytes) -> list[tuple[str, bytes]]:
    """Файлы комплекта NP-03 под произвольными именами (сервер определяет вид по содержимому)."""
    files = {
        "модель.stp": next(KIT.glob("*.step")).read_bytes(),
        "требования.csv": next(KIT.glob("*_Требования.csv")).read_bytes(),
        "задание.csv": order_csv(next(KIT.glob("*_Задание.docx"))),
    }
    files.update(override)
    return [(name, data) for name, data in files.items() if data]


def machines_without(machine: str) -> bytes:
    """SYNTHETIC: A05_01 с недоступным станком."""
    path = next(COMMON.rglob("*A05_01*.csv"))
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig")))
    for row in rows:
        if row["machine_id"] == machine:
            row["available"] = "no"
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return ("﻿" + stream.getvalue()).encode("utf-8")


def test_order_csv_reads_like_word():
    """Задание в CSV разбирается так же, как таблица Word."""
    word = next(KIT.glob("*_Задание.docx"))
    path = Path(__file__).parent / ".order.csv"
    try:
        path.write_bytes(order_csv(word))
        assert read_order(path) == read_order(word)
    finally:
        path.unlink(missing_ok=True)


def test_classify_by_content():
    """Вид файла — по содержимому: имя может быть любым."""
    files = dict(kit_files())
    assert classify("x.stp", files["модель.stp"]) == "step"
    assert classify("любое.csv", files["требования.csv"]) == "A02"
    assert classify("order.csv", files["задание.csv"]) == "order"
    assert classify("m.csv", machines_without("M02")) == "A05_01"
    with pytest.raises(UploadError, match="не STEP"):
        classify("fake.step", b"not a step")
    with pytest.raises(UploadError, match="не удалось понять"):
        classify("other.csv", "﻿a,b,c\n1,2,3\n".encode())


def test_save_kit_builds_folder_with_shop_override(tmp_path):
    """Комплект собирается под каноническими именами; присланный A05_01 заменяет стандартный."""
    folder = save_kit(tmp_path / "uploads", DATA, kit_files(**{"станки.csv": machines_without("M02")}))
    kit = load_kit(folder)
    assert kit.order.part_id == "NP-03"
    assert kit.machines["M02"].available == "no"
    assert Path(kit.files["step"].file).name == "NP-03.step"
    assert Path(kit.files["order"].file).suffix == ".csv"


@pytest.mark.parametrize(
    "files, message",
    [
        (lambda: kit_files(**{"задание.csv": b""}), "Не хватает: Производственное задание"),
        (lambda: [*kit_files(), ("ещё.stp", next(KIT.glob("*.step")).read_bytes())], "Два файла одного вида"),
        (
            lambda: kit_files(
                **{"требования.csv": next(KIT.glob("*_Требования.csv")).read_bytes().replace(b"NP-03", b"NP-99")}
            ),
            "разным деталям",
        ),
    ],
)
def test_save_kit_rejects_with_reason(tmp_path, files, message):
    """Неполный или противоречивый комплект не принимается; папка не остаётся."""
    with pytest.raises(UploadError, match=message):
        save_kit(tmp_path / "uploads", DATA, files())
    uploads = tmp_path / "uploads"
    assert not uploads.exists() or not any(uploads.iterdir())


def post_json(server, path: str, body: dict):
    """POST с JSON: (код, разобранный ответ)."""
    status, _, payload = tw.request(server, "POST", path, body)
    return status, json.loads(payload.decode("utf-8"))


def post_kit(server, files: list[tuple[str, bytes]]):
    """POST /api/kits с файлами в base64."""
    body = {"files": [{"name": name, "content": base64.b64encode(data).decode()} for name, data in files]}
    return post_json(server, "/api/kits", body)


def test_upload_and_run_through_api(tmp_path):
    """Загруженный комплект появляется в списке и считается всеми агентами, как выданный."""
    server = tw.serve(tmp_path / "runs", DATA)
    try:
        status, kit = post_kit(server, kit_files(**{"станки.csv": machines_without("M02")}))
        assert status == 201 and kit["uploaded"] and kit["part"] == "NP-03"
        _, kits = tw.get_json(server, "/api/kits")
        assert kit["id"] in [item["id"] for item in kits]
        status, started = post_json(server, "/api/run", {"kit": kit["id"]})
        assert status == 202
        job = tw.wait_job(server, started["job_id"])
        assert job["state"] == "done", job.get("stderr_tail")
        _, run = tw.get_json(server, f"/api/runs/{job['run_id']}")
        assert run["status"] == "complete"
        # Свой справочник цеха учтён: M02 выключен — ни одна операция на нём не стоит
        assert all(op["machine_id"] != "M02" for op in run["route"]["ops"])
        status, error = post_kit(server, kit_files(**{"задание.csv": b""}))
        assert status == 400 and "Не хватает" in error["error"]
    finally:
        server.shutdown()
        server.server_close()


def test_templates_list_and_download(tmp_path):
    """Шаблоны: пример требований и задания и стандартные справочники цеха — CSV для скачивания."""
    server = tw.serve(tmp_path / "runs", DATA)
    try:
        _, listing = tw.get_json(server, "/api/templates")
        kinds = {item["kind"] for item in listing}
        assert {"A02", "order", "A05_01", "A06_01", "A08"} <= kinds
        order = next(item for item in listing if item["kind"] == "order")
        assert order["required"] is True
        status, headers, body = tw.request(server, "GET", f"/api/templates/{quote(order['name'])}")
        assert status == 200 and "attachment" in headers["Content-Disposition"]
        assert body.decode("utf-8-sig").startswith("Параметр,Значение")
    finally:
        server.shutdown()
        server.server_close()


def test_rerun_changes_batch_in_csv_order(tmp_path):
    """Перезапуск с другой партией у задания в CSV: копия задания переписана, партия в прогоне новая."""
    folder = save_kit(tmp_path / "uploads", DATA, kit_files())
    base = Path(tw.cli("run", "--kit", folder, "--llm", "none", "--output", tmp_path / "runs")["run_dir"])
    rerun = Path(tw.cli("rerun", "--base", base, "--set", "order.batch_size=50", "--llm", "none")["run_dir"])
    order = json.loads((rerun / "00_kit.json").read_text(encoding="utf-8"))["order"]
    assert order["batch_size"] == 50
    copies = list((rerun / "inputs").rglob("*_Задание.csv"))
    assert copies and read_order(copies[0]).batch_size == 50


def test_delete_uploaded_kit(tmp_path):
    """Свой загруженный комплект удаляется: папка пропадает из списка; повтор — 404."""
    server = tw.serve(tmp_path / "runs", DATA)
    try:
        status, kit = post_kit(server, kit_files())
        assert status == 201 and Path(kit["path"]).is_dir()
        status, result = post_json(server, f"/api/kits/{quote(kit['id'])}/delete", {})
        assert status == 200 and result == {"id": kit["id"], "deleted": True}
        assert not Path(kit["path"]).exists()
        _, kits = tw.get_json(server, "/api/kits")
        assert kit["id"] not in [item["id"] for item in kits]
        assert post_json(server, f"/api/kits/{quote(kit['id'])}/delete", {})[0] == 404
    finally:
        server.shutdown()
        server.server_close()

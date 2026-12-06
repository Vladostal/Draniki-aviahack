"""Заказ цеха: архив с несколькими деталями → комплекты → очередь расчётов.

Детали берутся из выданных комплектов NP-01 и NP-03. Расчёты в тестах очереди подменены (FakeJobs): проверяется
разбор архива, сборка комплектов, порядок очереди, остановка и сохранение заказа — сам расчёт покрыт test_web_upload.
Архивы с вымышленными именами файлов и содержимым-заглушкой — SYNTHETIC.
"""

import base64
import io
import json
import threading
import time
import zipfile
from pathlib import Path

import pytest
import test_web as tw

from cncplan.web.orders import OrderError, OrderManager, split_archive

DATA = Path(__file__).resolve().parents[1] / "data" / "03_Новые_детали_и_чертежи"
COMMON = DATA / "00_Общие_материалы"

# SYNTHETIC: содержимое-заглушки — их хватает, чтобы вид файла определился по содержимому.
STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\n"
A02 = "﻿requirement_id,element_id,parameter\nRQ-01,A,datum\n".encode()
ORDER = "﻿Параметр,Значение\nДеталь,NP-X\n".encode()


def archive(entries: dict[str, bytes]) -> bytes:
    """ZIP в памяти: имя в архиве → содержимое."""
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as target:
        for name, data in entries.items():
            target.writestr(name, data)
    return stream.getvalue()


def team(number: int, folder: str) -> dict[str, bytes]:
    """Файлы выданного комплекта команды в папке архива (как есть: STEP, требования, задание Word, чертёж PDF)."""
    return {
        f"{folder}/{path.name}": path.read_bytes() for path in (DATA / f"Команда_{number}").iterdir() if path.is_file()
    }


def shop(code: str) -> bytes:
    """Стандартный справочник цеха по коду."""
    return next(COMMON.rglob(f"*{code}*.csv")).read_bytes()


class FakeJob:
    """Задача расчёта без процесса: состояние меняет тест."""

    def __init__(self, job_id: str, run_id: str | None, state: str) -> None:
        """Задача с заданным состоянием; у упавшей — текст ошибки."""
        self.job_id, self.run_id, self.state, self.error = (
            job_id,
            run_id,
            state,
            None if state != "failed" else "Traceback…\nValueError: сбой",
        )

    def elapsed(self) -> float:
        """Время расчёта в секундах (постоянное)."""
        return 0.5


class FakeJobs:
    """Подмена JobManager: запоминает запуски; hold — расчёты висят, пока тест их не отпустит; fail — падают."""

    def __init__(self, hold: bool = False, fail: set[str] | None = None) -> None:
        """Пустой журнал запусков; hold и fail — как в описании класса."""
        self.started: list[str] = []
        self.jobs: list[FakeJob] = []
        self.hold = hold
        self.fail = fail or set()

    def kit_busy(self, folder: Path) -> bool:
        """Подмена JobManager.kit_busy: считается ли сейчас папка комплекта."""
        return any(job.state == "running" for job in self.jobs) and folder.name in self.started

    def start_run(self, kit: Path, as_of: str | None) -> FakeJob:
        """Подмена JobManager.start_run: запоминает комплект и сразу задаёт итог расчёта."""
        self.started.append(kit.name)
        failed = any(name in kit.name for name in self.fail)
        state = "running" if self.hold else "failed" if failed else "done"
        job = FakeJob(f"job{len(self.jobs)}", None if failed else f"run{len(self.jobs)}", state)
        self.jobs.append(job)
        return job


def wait_order(manager: OrderManager, order_id: str, done=lambda order: order["state"] != "running") -> dict:
    """Ждёт, пока заказ дойдёт до нужного состояния (по умолчанию — очередь закончилась)."""
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        order = manager.get(order_id)
        if done(order):
            return order
        time.sleep(0.05)
    raise AssertionError(f"Заказ не дошёл до состояния: {manager.get(order_id)}")


def test_split_by_folders_with_shared_shop():
    """Детали по папкам; справочник цеха — один на заказ; чертежи, служебные файлы macOS и формы Word не мешают."""
    entries = team(1, "Заказ/NP-01") | team(3, "Заказ/NP-03")
    entries["Заказ/Цех/станки.csv"] = shop("A05_01")
    entries["Заказ/Цех/A07_01_Форма.docx"] = b"PK-form"
    entries["__MACOSX/Заказ/._NP-01.step"] = b"junk"
    entries["Заказ/.DS_Store"] = b"junk"
    parts, shared, skipped = split_archive(archive(entries))
    assert [part.label for part in parts] == ["NP-01", "NP-03"]
    assert all(len(part.files) == 3 and not part.missing for part in parts)
    assert [name for name, _ in shared] == ["Заказ/Цех/станки.csv"]
    assert skipped == []


def test_split_flat_archive_by_name_prefix():
    """Детали в одной папке различаются началом имени; NP-1 не забирает файлы NP-10."""
    entries = {
        "NP-1.step": STEP,
        "NP-1_Требования.csv": A02,
        "NP-1_Задание.csv": ORDER,
        "NP-10.step": STEP,
        "NP-10_Требования.csv": A02 + b"RQ-02,B,datum\n",
        "NP-10_Задание.csv": ORDER,
        "NP-2.stp": STEP,
        "NP-2_Требования.csv": A02,
        "лишнее.csv": "﻿какие-то,столбцы\n".encode(),
    }
    parts, shared, skipped = split_archive(archive(entries))
    by_label = {part.label: part for part in parts}
    assert set(by_label) == {"NP-1", "NP-10", "NP-2"}
    assert [name for name, _ in by_label["NP-1"].files] == ["NP-1.step", "NP-1_Требования.csv", "NP-1_Задание.csv"]
    assert by_label["NP-10"].files[1][1].endswith(b"RQ-02,B,datum\n")
    # Неполная деталь сохраняет найденные файлы: недостающее оператор догрузит в неё же
    assert by_label["NP-2"].missing == ["Производственное задание"]
    assert [name for name, _ in by_label["NP-2"].files] == ["NP-2.stp", "NP-2_Требования.csv"]
    assert shared == []
    # Нераспознанная таблица названа оператору
    assert len(skipped) == 1 and "лишнее.csv" in skipped[0]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"not a zip", "не архив"),
        (archive({"readme.txt": b"x", "NP-01_Требования.csv": A02}), "нет 3D-моделей STEP"),
        (
            archive({"a/NP-1.step": STEP, "x/A05_01.csv": shop("A05_01"), "y/A05_01.csv": shop("A05_01")}),
            "одни на весь заказ",
        ),
    ],
)
def test_split_rejects_with_reason(data, message):
    """Непригодный архив отклоняется понятным текстом."""
    with pytest.raises(OrderError, match=message):
        split_archive(data)


def test_order_builds_kits_and_runs_them_in_turn(tmp_path):
    """Каждая деталь архива становится комплектом и считается; непригодная деталь остальным не мешает."""
    entries = team(1, "NP-01") | team(3, "NP-03")
    entries["Брак/NP-99.step"] = STEP
    entries["Брак/NP-99_Требования.csv"] = A02
    entries["Брак/NP-99_Задание.csv"] = ORDER
    entries["Без задания/NP-98.step"] = STEP
    entries["Без задания/NP-98_Требования.csv"] = A02
    jobs = FakeJobs()
    manager = OrderManager(tmp_path / "uploads", DATA, jobs)
    created = manager.create("Заказ декабрь.zip", archive(entries))
    assert created["name"] == "Заказ декабрь" and created["state"] == "running"
    order = wait_order(manager, created["id"])
    states = {part["part"]: part["state"] for part in order["parts"]}
    assert states == {"NP-01": "done", "NP-03": "done", "NP-99": "rejected", "NP-98": "rejected"}
    assert order["state"] == "done"
    done = [part for part in order["parts"] if part["state"] == "done"]
    assert [part["run_id"] for part in done] == ["run0", "run1"] and all(part["kit"] in jobs.started for part in done)
    # Комплекты лежат в uploads рядом со «своими», справочники цеха — стандартные
    for part in done:
        folder = Path(part["path"])
        assert folder.parent == (tmp_path / "uploads").resolve() and (folder / f"{part['part']}.step").is_file()
    by_label = {part["part"]: part for part in order["parts"]}
    assert "Не хватает: Производственное задание" in by_label["NP-98"]["error"]
    assert by_label["NP-99"]["error"]
    # Заказ пережил перезапуск сервера
    again = OrderManager(tmp_path / "uploads", DATA, FakeJobs())
    assert [o["id"] for o in again.listing()] == [order["id"]]
    assert again.get(order["id"])["parts"] == order["parts"]


def test_stop_and_resume(tmp_path):
    """Остановка: идущий расчёт досчитывается, остальные не запускаются; resume досчитывает остановленное и упавшее."""
    kits = []
    for name in ("K1", "K2", "K3"):
        folder = tmp_path / "kits" / name
        folder.mkdir(parents=True)
        kits.append({"id": name, "label": name, "part": name, "path": str(folder)})
    jobs = FakeJobs(hold=True)
    manager = OrderManager(tmp_path / "uploads", DATA, jobs)
    order = manager.create_from_kits("Три детали", kits)
    wait_order(manager, order["id"], lambda o: o["parts"][0]["state"] == "running")
    stopped = manager.stop(order["id"])
    assert [part["state"] for part in stopped["parts"]] == ["running", "stopped", "stopped"]
    jobs.jobs[0].state = "done"
    order = wait_order(manager, order["id"])
    assert order["state"] == "stopped" and [part["state"] for part in order["parts"]] == ["done", "stopped", "stopped"]
    assert jobs.started == ["K1"]
    # Досчитать: вторая падает, третья считается
    jobs.hold = False
    jobs.fail = {"K2"}
    manager.resume(order["id"])
    order = wait_order(manager, order["id"])
    assert [part["state"] for part in order["parts"]] == ["done", "failed", "done"] and order["state"] == "done"
    assert order["parts"][1]["error"] == "ValueError: сбой"
    assert jobs.started == ["K1", "K2", "K3"]


def test_orders_api(tmp_path):
    """HTTP: список заказов, отказ с причиной, заказ из комплектов сервера, остановка, неизвестный заказ."""
    server = tw.serve(tmp_path / "runs", DATA)
    hold = threading.Event()

    class Slow(FakeJobs):
        """Расчёт идёт, пока тест не отпустит событие hold."""

        def start_run(self, kit, as_of):
            job = super().start_run(kit, as_of)
            job.state = "running"
            threading.Thread(target=lambda: (hold.wait(30), setattr(job, "state", "done")), daemon=True).start()
            return job

    server.orders.jobs = Slow()
    try:
        assert tw.get_json(server, "/api/orders") == (200, [])
        status, _, payload = tw.request(
            server, "POST", "/api/orders", {"name": "x.zip", "content": base64.b64encode(b"not a zip").decode()}
        )
        assert status == 400 and "не архив" in json.loads(payload)["error"]
        status, _, payload = tw.request(
            server, "POST", "/api/orders", {"name": "Две детали", "kits": ["Команда_1", "Команда_3"]}
        )
        order = json.loads(payload)
        assert status == 201 and [part["part"] for part in order["parts"]] == ["NP-01", "NP-03"]
        status, _, payload = tw.request(server, "POST", f"/api/orders/{order['id']}/stop", {})
        assert status == 200 and json.loads(payload)["parts"][1]["state"] == "stopped"
        hold.set()
        final = wait_order(server.orders, order["id"])
        assert final["state"] == "stopped" and final["parts"][0]["state"] == "done"
        assert tw.get_json(server, f"/api/orders/{order['id']}")[1]["id"] == order["id"]
        assert tw.get_json(server, "/api/orders/000000000000")[0] == 404
        assert tw.request(server, "POST", "/api/orders/nope/stop", {})[0] == 404
        assert tw.request(server, "POST", "/api/orders", {"name": "x", "kits": ["нет такого"]})[0] == 400
    finally:
        hold.set()
        server.shutdown()
        server.server_close()


def test_delete_order_part_and_uploaded_kit(tmp_path):
    """Удаление: деталь из заказа и заказ целиком (с папками деталей из архива), свой комплект; выданный — нельзя."""
    server = tw.serve(tmp_path / "runs", DATA)
    server.orders.jobs = FakeJobs()
    try:
        entries = team(1, "NP-01") | team(3, "NP-03") | {"NP-99/NP-99.step": STEP}
        status, _, payload = tw.request(
            server, "POST", "/api/orders", {"name": "Заказ.zip", "content": base64.b64encode(archive(entries)).decode()}
        )
        assert status == 201
        order = wait_order(server.orders, json.loads(payload)["id"])
        labels = [part["part"] for part in order["parts"]]
        rejected = labels.index("NP-99")
        assert order["parts"][rejected]["state"] == "rejected"
        # Непринятая деталь убирается из заказа
        status, _, payload = tw.request(server, "POST", f"/api/orders/{order['id']}/parts/{rejected}/delete", {})
        assert status == 200 and "NP-99" not in [part["part"] for part in json.loads(payload)["parts"]]
        folders = [Path(part["path"]) for part in server.orders.get(order["id"])["parts"]]
        assert folders and all(folder.is_dir() for folder in folders)
        # Заказ целиком: запись и папки деталей из архива удаляются, выданные комплекты на месте
        status, _, _ = tw.request(server, "POST", f"/api/orders/{order['id']}/delete", {})
        assert status == 200 and server.orders.get(order["id"]) is None
        assert not any(folder.exists() for folder in folders)
        assert (DATA / "Команда_1").is_dir()
        assert tw.request(server, "POST", f"/api/orders/{order['id']}/delete", {})[0] == 404
        # Выданный комплект не удаляется
        status, _, payload = tw.request(
            server,
            "POST",
            "/api/kits/Команда_1/delete".replace("Команда_1", "%D0%9A%D0%BE%D0%BC%D0%B0%D0%BD%D0%B4%D0%B0_1"),
            {},
        )
        assert status == 400 and "Выданный" in json.loads(payload)["error"]
    finally:
        server.shutdown()
        server.server_close()


def test_running_order_is_not_deleted(tmp_path):
    """Идущий заказ удалить нельзя: сначала остановить."""
    manager = OrderManager(tmp_path / "uploads", DATA, FakeJobs(hold=True))
    kits = [{"id": "Команда_1", "label": "Команда_1", "part": "NP-01", "path": str(DATA / "Команда_1")}]
    order = manager.create_from_kits("Заказ", kits)
    with pytest.raises(OrderError, match="остановите"):
        manager.delete(order["id"])
    with pytest.raises(OrderError, match=r"очереди|остановите"):
        manager.delete_part(order["id"], 0)


def test_rejected_part_completed_with_missing_file(tmp_path):
    """Деталь без требований: видно, что STEP и задание уже есть; догруженные требования — и деталь считается."""
    server = tw.serve(tmp_path / "runs", DATA)
    server.orders.jobs = FakeJobs()
    try:
        entries = team(3, "NP-03")
        requirements = next(name for name in entries if name.endswith("_Требования.csv"))
        data = entries.pop(requirements)
        status, _, payload = tw.request(
            server,
            "POST",
            "/api/orders",
            {"name": "Неполный.zip", "content": base64.b64encode(archive(entries)).decode()},
        )
        assert status == 201
        order = wait_order(server.orders, json.loads(payload)["id"])
        part = order["parts"][0]
        assert part["state"] == "rejected" and part["missing"] == ["Требования A02"]
        assert {item["kind"] for item in part["files"]} == {"step", "order"}
        # Не тот файл: справочник цеха в деталь не кладётся
        body = {"files": [{"name": "станки.csv", "content": base64.b64encode(shop("A05_01")).decode()}]}
        status, _, payload = tw.request(server, "POST", f"/api/orders/{order['id']}/parts/0/files", body)
        assert status == 400 and "справочники цеха" in json.loads(payload)["error"]
        body = {"files": [{"name": "требования.csv", "content": base64.b64encode(data).decode()}]}
        status, _, payload = tw.request(server, "POST", f"/api/orders/{order['id']}/parts/0/files", body)
        assert status == 200, payload
        final = wait_order(server.orders, order["id"], lambda o: o["parts"][0]["state"] == "done")
        assert final["parts"][0]["kit"] and final["parts"][0]["run_id"]
        assert not (server.orders.store / order["id"] / part["pid"]).exists()
        # Деталь уже принята: дополнять больше нечего
        assert tw.request(server, "POST", f"/api/orders/{order['id']}/parts/0/files", body)[0] == 400
    finally:
        server.shutdown()
        server.server_close()


def test_run_all_recalculates_every_accepted_part(tmp_path):
    """«Рассчитать все»: посчитанные детали считаются заново, непринятая остаётся как есть.

    Идущий заказ не трогается.
    """
    server = tw.serve(tmp_path / "runs", DATA)
    jobs = FakeJobs()
    server.orders.jobs = jobs
    try:
        status, _, payload = tw.request(
            server, "POST", "/api/orders", {"name": "Две детали", "kits": ["Команда_1", "Команда_3"]}
        )
        order = wait_order(server.orders, json.loads(payload)["id"])
        assert [part["state"] for part in order["parts"]] == ["done", "done"] and len(jobs.started) == 2
        status, _, payload = tw.request(server, "POST", f"/api/orders/{order['id']}/run", {})
        assert status == 200
        final = wait_order(server.orders, order["id"])
        assert [part["state"] for part in final["parts"]] == ["done", "done"] and len(jobs.started) == 4
        assert tw.request(server, "POST", "/api/orders/000000000000/run", {})[0] == 404
    finally:
        server.shutdown()
        server.server_close()

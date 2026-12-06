.DEFAULT_GOAL := help

UV ?= uv
UVX ?= uvx
PY_SOURCES := src tests scripts vibro
BENCH_REPEAT ?= 1
GEOMETRY_REPEAT ?= 7
BENCH_OUT_ROOT ?= runs
BENCH_PARTS ?= SYN-01 SYN-02 SYN-03 SYN-04
ROUTE_MAX_API_CALLS ?=
A6_MAX_API_CALLS ?=
REFRESH_A6 ?= 0
REPLAN_LIMITS ?= 1 2 3 4 5 8

KITS_ROOT := data/03_Новые_детали_и_чертежи
KIT := $(KITS_ROOT)/Команда_3
COMMON := $(KITS_ROOT)/00_Общие_материалы
ROUTE_DATA ?= runs/synthetic-route-suite
A6_DATA ?= runs/synthetic-a6

route_limit = $(if $(ROUTE_MAX_API_CALLS),--max-api-calls "$(ROUTE_MAX_API_CALLS)")
a6_limit = $(if $(A6_MAX_API_CALLS),--max-api-calls "$(A6_MAX_API_CALLS)")
refresh_flag = $(if $(filter 1,$(REFRESH_A6)),--refresh-forecast-explanation)
route_targets := bench bench-route bench-full bench-replan
a6_targets := bench-a6 bench-full
participant_kits = $(foreach team,1 2 3 4,--kit "$(KITS_ROOT)/Команда_$(team)")
synthetic_kits = $(foreach part,$(BENCH_PARTS),--kit "$$route_data/$(part)")

.PHONY: help lint test check $(sort $(route_targets) $(a6_targets)) bench-geometry

# Справка по целям (цель по умолчанию)
help:
	@printf '%s\n' \
	  'make lint         — ruff: замечания линтера и проверка форматирования Python' \
	  'make test         — pytest и тесты фронтенда (проверка типов TypeScript и vitest)' \
	  'make check        — make lint и make test, запускать перед PR' \
	  'make bench        — восемь маршрутов с Qwen, включая пересчёт каждого' \
	  'make bench-route  — то же, что make bench' \
	  'make bench-full   — восемь маршрутов и два набора телеметрии A6 с Qwen' \
	  'make bench-a6     — малый и большой наборы телеметрии A6 с Qwen' \
	  'make bench-replan — сравнить лимиты цикла A3 и A4 офлайн' \
	  'make bench-geometry — замерить время на разной геометрии и сохранить отчёт с PNG'

# Замечания ruff и проверка форматирования; настройки — в pyproject.toml
lint:
	$(UVX) ruff check $(PY_SOURCES)
	$(UVX) ruff format --check $(PY_SOURCES)

# Все тесты: Python (pytest) и фронтенд (tsc без сборки и vitest)
test:
	$(UV) run --locked pytest -q
	cd frontend && npx tsc --noEmit -p . && npx vitest run

# Линтер и все тесты одной командой
check: lint test

# Бенчмарки с общим рецептом ниже: bench и bench-route — маршруты, bench-a6 — телеметрия A6,
# bench-full — оба набора, bench-replan — лимиты цикла A3 ↔ A4, bench-geometry — время на разной геометрии
$(route_targets): run_route = yes
$(a6_targets): run_a6 = yes

$(sort $(route_targets) $(a6_targets)) bench-geometry:
	@set -eu; \
	if command -v "$(UV)" >/dev/null 2>&1; then \
	  run_python() { "$(UV)" run --locked $(if $(filter bench-geometry,$@),--group benchmark) python "$$@"; }; \
	else \
	  export PYTHONPATH="$(CURDIR)/src$${PYTHONPATH:+:$$PYTHONPATH}"; \
	  python=''; \
	  for candidate in "$${VIRTUAL_ENV:-.venv}/bin/python" .venv/bin/python runs/.venv-bench/bin/python; do \
	    if [ -x "$$candidate" ] && "$$candidate" -c 'import sys; sys.exit(sys.version_info[:2] not in {(3, 11), (3, 12)})' \
	        && "$$candidate" -c 'import cncplan, anthropic, docx, httpx, OCP, sklearn' >/dev/null 2>&1; then \
	      python="$$candidate"; break; \
	    fi; \
	  done; \
	  if [ -z "$$python" ]; then \
	    printf '%s\n' 'Нужен uv или готовое окружение проекта с Python 3.12. См. раздел «Установка» в README.md.' >&2; \
	    exit 1; \
	  fi; \
	  run_python() { "$$python" "$$@"; }; \
	fi; \
	mkdir -p "$(BENCH_OUT_ROOT)"; \
	out=$$(mktemp -d "$(BENCH_OUT_ROOT)/make-benchmark-XXXXXX"); \
	printf 'Папка отчётов — %s\n' "$$out"; \
	if [ "$@" = bench-geometry ]; then \
	  run_python scripts/benchmark_geometry.py --kit "$(KIT)" --repeat "$(GEOMETRY_REPEAT)" --out "$$out"; \
	  exit 0; \
	fi; \
	finish() { \
	  status=$$?; trap - EXIT; \
	  run_python scripts/benchmark_summary.py "$$out" --exit-code "$$status" --latest || { \
	    if [ "$$status" = 0 ]; then status=1; fi; \
	  }; \
	  exit "$$status"; \
	}; \
	if [ "$@" != bench-replan ]; then trap finish EXIT; fi; \
	if [ "$(run_route)" = yes ]; then \
	  route_data="$(ROUTE_DATA)"; ready=yes; \
	  for part in $(BENCH_PARTS); do \
	    for file in "$$part.step" "$${part}_Требования.csv" "$${part}_Задание.docx"; do \
	      if [ ! -r "$$route_data/$$part/$$file" ]; then ready=no; fi; \
	    done; \
	  done; \
	  if [ "$$ready" = no ] || [ ! -r "$$route_data/reference.json" ]; then \
	    route_data="$$out/synthetic-route"; \
	    run_python scripts/generate_route_benchmark_data.py --kit "$(KIT)" --out "$$route_data"; \
	  fi; \
	  if [ "$@" = bench-replan ]; then \
	    run_python scripts/benchmark_replan.py --common "$(COMMON)" $(participant_kits) $(synthetic_kits) \
	      --stress-kit "$(KIT)" --repeat "$(BENCH_REPEAT)" $(foreach limit,$(REPLAN_LIMITS),--cap "$(limit)") \
	      --out "$$out/replan"; \
	    exit 0; \
	  fi; \
	  run_python scripts/benchmark.py --common "$(COMMON)" \
	    $(participant_kits) \
	    $(synthetic_kits) \
	    --reference "$$route_data/reference.json" --rerun-set A05_01.M02.available=no \
	    --profile qwen --repeat "$(BENCH_REPEAT)" $(route_limit) \
	    $(refresh_flag) --out "$$out/route"; \
	fi; \
	if [ "$(run_a6)" = yes ]; then \
	  a6_data="$(A6_DATA)"; \
	  if [ ! -r "$$a6_data/datasets.json" ] || [ ! -r "$$a6_data/A08_SYNTHETIC_small.csv" ] \
	      || [ ! -r "$$a6_data/A08_SYNTHETIC_large.csv" ]; then \
	    a6_data="$$out/synthetic-a6"; \
	    run_python scripts/generate_a6_benchmark_data.py --kit "$(KIT)" --out "$$a6_data"; \
	  fi; \
	  for size in small large; do \
	    as_of=$$(run_python -c 'import json, sys; from pathlib import Path; data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")); print(data["scenarios"][sys.argv[2]]["as_of"])' "$$a6_data/datasets.json" "$$size"); \
	    run_python scripts/benchmark.py --kit "$(KIT)" \
	      --rerun-change "$$a6_data/A08_SYNTHETIC_$$size.csv" --rerun-set "order.as_of=$$as_of" \
	      --profile qwen-a6 --repeat "$(BENCH_REPEAT)" $(a6_limit) \
	      $(refresh_flag) --out "$$out/a6-$$size"; \
	  done; \
	fi

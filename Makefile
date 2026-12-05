.DEFAULT_GOAL := help

UV ?= uv
BENCH_REPEAT ?= 1
BENCH_OUT_ROOT ?= runs
BENCH_PARTS ?= SYN-01 SYN-02 SYN-03 SYN-04
BENCH_PRICING ?=
ROUTE_PROFILE ?= qwen
A6_PROFILE ?= qwen-a6
ROUTE_MAX_API_CALLS ?=
A6_MAX_API_CALLS ?=
REFRESH_A6 ?= 0
REPLAN_LIMITS ?= 1 2 3 4 5 8

KITS_ROOT := data/03_Новые_детали_и_чертежи
KIT := $(KITS_ROOT)/Команда_3
COMMON := $(KITS_ROOT)/00_Общие_материалы
ROUTE_DATA ?= runs/synthetic-route-suite
A6_DATA ?= runs/synthetic-a6

# Режим выбирается по цели make. Офлайн-цели всегда передают нулевой лимит API.
paid = $(filter %-paid,$@)
route_profile = $(if $(paid),$(ROUTE_PROFILE),offline)
a6_profile = $(if $(paid),$(A6_PROFILE),offline)
route_limit = $(if $(paid),$(if $(ROUTE_MAX_API_CALLS),--max-api-calls "$(ROUTE_MAX_API_CALLS)"),--max-api-calls 0)
a6_limit = $(if $(paid),$(if $(A6_MAX_API_CALLS),--max-api-calls "$(A6_MAX_API_CALLS)"),--max-api-calls 0)
refresh_flag = $(if $(filter 1,$(REFRESH_A6)),--refresh-forecast-explanation)
pricing_flag = $(if $(BENCH_PRICING),--pricing "$(BENCH_PRICING)")
full_targets := bench-full bench-full-paid
participant_kits = $(if $(filter $(full_targets) bench-replan,$@),$(foreach team,1 2 3 4,--kit "$(KITS_ROOT)/Команда_$(team)"))
synthetic_kits = $(foreach part,$(BENCH_PARTS),--kit "$$route_data/$(part)")

.PHONY: help bench bench-route bench-a6 bench-paid bench-route-paid bench-a6-paid bench-replan $(full_targets)

help:
	@printf '%s\n' \
	  'make bench             — синтетические маршруты и A6 офлайн' \
	  'make bench-full        — детали организаторов, синтетические маршруты и A6 офлайн' \
	  'make bench-full-paid   — полный набор с Qwen' \
	  'make bench-route       — только маршруты офлайн' \
	  'make bench-replan      — сравнить лимиты цикла A3 и A4 офлайн' \
	  'make bench-a6          — только малый и большой наборы A6 офлайн' \
	  'make bench-paid        — синтетические маршруты и A6 с Qwen' \
	  'make bench-route-paid  — только синтетические маршруты с Qwen' \
	  'make bench-a6-paid     — только малый и большой наборы A6 с Qwen'

bench bench-paid bench-route bench-route-paid bench-replan $(full_targets): run_route = yes
bench bench-paid bench-a6 bench-a6-paid $(full_targets): run_a6 = yes

bench bench-route bench-a6 bench-paid bench-route-paid bench-a6-paid bench-replan $(full_targets):
	@set -eu; \
	if command -v "$(UV)" >/dev/null 2>&1; then \
	  run_python() { "$(UV)" run --locked python "$$@"; }; \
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
	    --profile "$(route_profile)" --repeat "$(BENCH_REPEAT)" $(route_limit) \
	    $(refresh_flag) $(pricing_flag) --out "$$out/route"; \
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
	      --profile "$(a6_profile)" --repeat "$(BENCH_REPEAT)" $(a6_limit) \
	      $(refresh_flag) $(pricing_flag) --out "$$out/a6-$$size"; \
	  done; \
	fi

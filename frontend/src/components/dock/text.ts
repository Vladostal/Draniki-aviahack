// Тексты вкладок дока «Изменения», «Вопросы», «Журнал»: изменение условия коротко по-русски,
// названия проверок прогона и событий журнала, время события. Только чистые функции, без DOM.

import { moment, num, ruText, type StatusTone } from '../../format';

const YES = new Set(['yes', 'да', 'true', '1']);

/**
 * Изменение условия коротко по-русски: «A05_01 M02.available: «yes» → «no»» → «M02 выключен»,
 * «Задание.batch_size: «24 шт.» → «50 шт.»» → «партия 50 шт», «A06_01: строка T05 удалена» → «оснастка T05 удалена».
 * Незнакомая запись — как есть (ruText).
 */
export function changeRu(text: string): string {
  const machine = /^A05_01 (\S+)\.available: «([^»]*)» → «([^»]*)»$/.exec(text);
  if (machine) return `${machine[1]} ${YES.has(machine[3].toLowerCase()) ? 'включён' : 'выключен'}`;
  const order = /^Задание\.(\w+): «[^»]*» → «([^»]*)»$/.exec(text);
  if (order) {
    const [, field, value] = order;
    // Бэкенд пишет партию как «50 шт.»: число без точки сокращения
    const n = /^(\d+)\s*(?:шт\.?)?$/.exec(value)?.[1];
    if (field === 'batch_size') return `партия ${n ? `${num(Number(n), 0)} шт` : value}`;
    if (field === 'as_of') return `прогноз на ${/^\d{4}-/.test(value) ? moment(value) : value}`;
    return `${field} ${ruText(value)}`;
  }
  const dropped = /^(\S+): строка (\S+) удалена$/.exec(text);
  if (dropped) {
    const [, table, row] = dropped;
    if (table === 'A05_01') return `станок ${row} удалён`;
    if (table === 'A06_01') return `оснастка ${row} удалена`;
    return `удалена строка ${table}.${row}`;
  }
  return ruText(text);
}

/** Класс цвета слова-статуса (styles/app.css: .ok, .warn, .bad); нейтральный оттенок — без класса. */
export function toneWord(tone: StatusTone): string | undefined {
  return tone === 'ok' || tone === 'bad' || tone === 'warn' ? tone : undefined;
}

/** Проверки готового прогона (orchestrator/checks.py) по-русски. */
const INVARIANT_RU: Record<string, string> = {
  machine_eligible: 'Станок допустим для операции',
  sequence_and_control: 'Порядок операций и контроль',
  process_matches_route: 'Карты соответствуют маршруту',
  mode_within_machine_limits: 'Режимы в пределах станка',
  inspection_covers_requirements: 'Контроль покрывает требования',
  documents_verified: 'Документы проверены',
};

/** Проверка прогона по-русски; незнакомая — код без подчёркиваний. */
export const invariantRu = (id: string | null | undefined): string => (id && INVARIANT_RU[id]) || (id ?? '').replace(/_/g, ' ');

/** Вид события журнала прогона (runner.event) по-русски. */
const EVENT_RU: Record<string, string> = {
  started: 'начал расчёт', output: 'результат готов', recomputed: 'пересчитан', cache_hit: 'взят из базового прогона',
  external: 'внешний результат', replan: 'возврат в маршрут', replan_limit: 'возвраты исчерпаны', failed: 'ошибка',
  llm: 'пояснение LLM', llm_cache_hit: 'пояснение LLM из кэша',
};

/** Вид события журнала по-русски; незнакомый — как есть. */
export const eventRu = (kind: string | null | undefined): string => (kind && EVENT_RU[kind]) || kind || '';

const CLOCK = new Intl.DateTimeFormat('ru-RU', {
  hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone: 'Europe/Moscow',
});

/** Время события по Москве «08:54:20»; неразборчивая метка — пусто. */
export function clock(iso: string | null | undefined): string {
  const t = iso ? Date.parse(iso) : NaN;
  return Number.isNaN(t) ? '' : CLOCK.format(t);
}

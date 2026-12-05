// Форматтеры и вспомогательные функции интерфейса: десятичная запятая, русские формы,
// состояния агентов, дорожки маршрута, черновик изменений. Только чистые функции, без DOM.
// Перенесено из варианта clay (static/v/clay/app.js).

import type {
  AgentId, Candidate, Diff, DocItem, JobEvent, Kit, OpStatus, RiskLevel, RouteOp, RouteSummary, RunListItem, RunStatus,
  RunSummary, Severity, Verdict,
} from './types';

/** Пустое значение и замена длинного тире: короткое тире «–». */
export const DASH = '–';

/* ---------- Справочники интерфейса ---------- */

/** Оттенок пилюли .pill-s: '' — обычная, иначе класс p-<оттенок>. */
export type PillTone = '' | 'sage' | 'clay' | 'ok' | 'bad' | 'warn' | 'synth' | 'plain' | 'mono';

/** Подпись и оттенок пилюли. */
export type Labeled = readonly [text: string, tone: PillTone];

/** Агент на орбите: угол в градусах (0 — справа, по часовой), сторона подписи. */
export interface AgentInfo {
  id: AgentId;
  name: string;
  angle: number;
  side: 'top' | 'bottom';
}

export const AGENTS: readonly AgentInfo[] = [
  { id: 'A1', name: 'Нормативы', angle: -150, side: 'top' },
  { id: 'A2', name: 'Геометрия', angle: -90, side: 'top' },
  { id: 'A6', name: 'Риск ML', angle: -30, side: 'top' },
  { id: 'A3', name: 'Маршрут', angle: 150, side: 'bottom' },
  { id: 'A4', name: 'Переходы', angle: 90, side: 'bottom' },
  { id: 'A5', name: 'Документы', angle: 30, side: 'bottom' },
];

/** Радиус орбиты агентов в единицах viewBox 600. */
export const ORBIT_R = 216;

export const LEVEL_RU: Record<RiskLevel, string> = {
  low: 'низкий', medium: 'средний', high: 'высокий', unknown: 'нет оценки',
};

export const STATUS_RU: Record<RunStatus, Labeled> = {
  complete: ['готово', 'ok'], partial: ['частично', 'warn'], blocked: ['есть блокировки', 'bad'],
  failed: ['ошибка', 'bad'], running: ['идёт расчёт', 'sage'],
};

export const OP_STATUS_RU: Record<OpStatus, Labeled> = {
  planned: ['назначена', 'ok'], conditional: ['условно', 'warn'], blocked: ['заблокирована', 'bad'],
};

export const VERDICT_RU: Record<Verdict, string> = { chosen: 'выбран', feasible: 'допустим', rejected: 'исключён' };

/** Важность вопроса технологу; кроме значений контракта — старые варианты из clay. */
export const SEVERITY_RU: Record<Severity | 'warning' | 'error' | 'critical', Labeled> = {
  info: ['справка', 'sage'], warning: ['внимание', 'warn'], warn: ['внимание', 'warn'],
  error: ['важно', 'bad'], critical: ['важно', 'bad'], blocker: ['блокирует', 'bad'],
};

/** Названия полей операции в diff. */
export const FIELD_RU: Record<string, string> = {
  t_batch: 'мин на партию', status: 'статус', reason_code: 'причина', requirement_ids: 'требования',
};

/**
 * Причины блокировки и исключения станка (reason_code A3/A4) коротко для оператора.
 * Формулировки — по словарю A5 (agents/a5_docs/content.py), без кодов и имён полей.
 */
export const REASON_RU: Record<string, string> = {
  NOT_AVAILABLE: 'станок выключен',
  MACHINE_UNAVAILABLE: 'все подходящие станки выключены',
  ACTIVE_FAILURE: 'станок в отказе',
  NOT_ALLOWED_A05: 'не предусмотрен справочником A05',
  NOT_IN_A05_01: 'станка нет в A05_01',
  RESOURCE_MISSING: 'нет строки справочника',
  NO_APPLICABLE_MACHINE: 'нет подходящего станка',
  NO_MACHINE: 'нет подходящего станка',
  NO_COMMON_MACHINE: 'нет общего станка для одного установа',
  UNSUPPORTED_FEATURE: 'технология для элемента не подобрана',
  UNLINKED_REQUIREMENT: 'требования не связаны с элементом модели',
  PREDECESSOR_BLOCKED: 'заблокирована предыдущая операция',
  HIGH_RISK: 'высокий риск отказа станка',
  RISK_UNCONFIRMED: 'риск отказа не оценён',
  BANNED_BY_A4: 'отклонён при проверке переходов',
  REJECTED_BY_A4: 'отклонён при проверке переходов',
  REJECTED_BY_A3: 'отклонён при выборе маршрута',
  REPLAN_LIMIT: 'станок не согласован за отведённые итерации',
  BLOCKED: 'операция заблокирована',
  TOOL_NOT_SUPPORTED: 'инструмент не предусмотрен для станка',
  FIXTURE_NOT_SUPPORTED: 'оснастка не предусмотрена для станка',
  MACHINE_MISSING: 'станка нет в A05_01',
  ENVELOPE: 'заготовка не входит в рабочую зону',
  METHOD_LIMIT: 'метод обработки недоступен на станке',
  TRANSITION_MISSING: 'нет перехода в справочнике',
  TOOL_MISSING: 'нет инструмента в справочнике',
  MODE_MISSING: 'нет режима резания в справочнике',
  TOOL_NOT_FOR_MACHINE: 'инструмент не предусмотрен для станка',
  HOLDER_NOT_FOR_MACHINE: 'оправка не предусмотрена для станка',
  FIXTURE_NOT_FOR_MACHINE: 'приспособление не предусмотрено для станка',
  NO_MODE_FOR_MATERIAL: 'нет режима для материала',
  NO_MODE_ROW: 'нет режима резания для станка и материала',
  RPM_RANGE_EMPTY: 'обороты режима вне предела станка',
  FEED_RANGE_EMPTY: 'подача режима выше предела станка',
  MODE_RANGE_EMPTY: 'пустой диапазон режима',
  RPM_LIMIT_MISSING: 'у станка не задан предел оборотов',
  FEED_LIMIT_MISSING: 'у станка не задан предел подачи',
  FEED_GT_MACHINE: 'подача режима вне предела станка',
  TOOL_REACH: 'не хватает вылета инструмента',
  TOOL_DIA_GT_WIDTH: 'инструмент шире элемента',
  TOOL_R_GT_CORNER_R: 'радиус инструмента больше радиуса угла',
  CBORE_DIA_LT_TOOL: 'цековка меньше инструмента',
  NO_TOOL_FOR_DIA: 'нет инструмента нужного диаметра',
  NO_REAM_ALLOWANCE: 'нет припуска под окончательную обработку',
  POSITIONING_LIMIT: 'точность станка хуже допуска',
};

/** Причина по-русски; неизвестный или пустой код — null (сырой код оператору не показываем). */
export function reasonRu(code: string | null | undefined): string | null {
  if (!code) return null;
  if (REASON_RU[code]) return REASON_RU[code];
  // NOT_ALLOWED_A05_02 и подобные варианты — по общему началу
  const prefix = Object.keys(REASON_RU).find((k) => code.startsWith(`${k}_`));
  return prefix ? REASON_RU[prefix] : null;
}

/** Имя агента по коду («A3» → «Маршрут»); неизвестный код — как есть. */
export function agentName(id: string | null | undefined): string {
  return AGENTS.find((a) => a.id === id)?.name ?? id ?? '';
}

/** Подпись и оттенок по словарю; неизвестное значение — как есть с оттенком fallback. */
export function labeled<K extends string>(
  dict: Partial<Record<K, Labeled>>, key: string | null | undefined, fallback: PillTone = 'warn',
): Labeled {
  return dict[key as K] ?? [key ?? DASH, fallback];
}

/** Уровень риска по-русски. */
export function levelRu(level: string | null | undefined): string {
  return LEVEL_RU[level as RiskLevel] ?? level ?? '';
}

/* ---------- Числа: десятичная запятая ---------- */

/**
 * Число по-русски через toLocaleString('ru-RU') с одинаковыми знаками во всём интерфейсе:
 * разделитель тысяч — обычный неразрывный пробел U+00A0 (в Onest он шириной с пробел; узкого U+202F
 * в шрифте нет, браузер подставил бы его из другого шрифта), минус — «−» (U+2212), а не дефис.
 */
function ruNumber(value: number, options: Intl.NumberFormatOptions): string {
  return value.toLocaleString('ru-RU', options).replace(/[\u202f\u2009\u2007\u0020]/g, '\u00a0').replace(/^-/, '−');
}

/** Число по-русски с не более чем digits знаками после запятой; пустое — «—». */
/**
 * Время на готовую партию, мин, или null: при заблокированной операции партия не будет изготовлена,
 * и сумма назначенных операций — не время партии (как RoutePlan.full_batch_minutes на сервере).
 */
export function batchMinutes(route: Pick<RouteSummary, 'ops' | 'total_planned_minutes'> | null | undefined): number | null {
  if (!route || route.ops.some((o) => o.status === 'blocked')) return null;
  return route.total_planned_minutes ?? null;
}

export function num(value: number | string | null | undefined, digits = 1): string {
  if (value === null || value === undefined || value === '' || Number.isNaN(Number(value))) return DASH;
  return ruNumber(Number(value), { maximumFractionDigits: digits });
}

/** Ровно digits знаков после запятой («1,00»). */
export function fixed(value: number, digits: number): string {
  return ruNumber(Number(value), { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

/** Секунды: два знака до 10 с, один — дальше; меньше 0,01 — «<0,01». */
export function seconds(value: number | null | undefined): string {
  if (value === null || value === undefined) return DASH;
  if (value > 0 && value < 0.01) return '<0,01';
  const digits = value < 10 ? 2 : 1;
  return ruNumber(Number(value), { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

const SUP: Record<string, string> = {
  '-': '⁻', 0: '⁰', 1: '¹', 2: '²', 3: '³', 4: '⁴', 5: '⁵', 6: '⁶', 7: '⁷', 8: '⁸', 9: '⁹',
};

/** Риск по частям для разметки с <sup>: exponent null — запись без степени (mantissa — весь текст). */
export interface RiskParts {
  mantissa: string;
  /** Показатель степени с типографским минусом («−7») или null. */
  exponent: string | null;
}

/** Риск по частям: меньше 0,001 — мантисса и степень («3,0» и «−7»), иначе обычное число. */
export function riskParts(value: number | null | undefined): RiskParts {
  if (value === null || value === undefined) return { mantissa: DASH, exponent: null };
  if (value === 0) return { mantissa: '0', exponent: null };
  if (Math.abs(value) < 0.001) {
    const [mant, exp] = Number(value).toExponential(1).split('e');
    return { mantissa: mant.replace('.', ','), exponent: String(Number(exp)).replace('-', '−') };
  }
  return { mantissa: num(value, 3), exponent: null };
}

/** Риск строкой: экспоненциальная запись, если меньше 0,001 («3,0 × 10⁻⁷»). */
export function risk(value: number | null | undefined): string {
  const { mantissa, exponent } = riskParts(value);
  if (exponent === null) return mantissa;
  const sup = [...exponent.replace('−', '-')].map((c) => SUP[c] ?? c).join('');
  return `${mantissa} × 10${sup}`;
}

/** Единица признака прогноза по его ключу (features.py: vib_*, load_*, share_*…); '' — без единицы. */
function factorUnit(feature: string): string {
  if (/^(vib|temp)_slope/.test(feature)) return feature.startsWith('vib') ? 'мм/с за ч' : '°C за ч';
  if (/^vib_ratio/.test(feature)) return '';
  if (/^vib(_|$)/.test(feature)) return 'мм/с';
  if (/^temp(_|$)/.test(feature)) return '°C';
  if (/^load(_|$)/.test(feature)) return '%';
  if (/^(hours_|d_hours)/.test(feature)) return 'ч';
  return '';
}

/**
 * Значение признака прогноза: точность зависит от величины. С ключом признака (feature) —
 * с единицей A08: доли share_* в процентах, вибрация в мм/с, нагрузка в %, часы в ч.
 */
export function factorValue(value: number | string | null | undefined, feature?: string | null): string {
  if (typeof value !== 'number') return value ?? DASH;
  if (feature && feature.startsWith('share_')) return `${num(value * 100, 0)} %`;
  const a = Math.abs(value);
  const text = num(value, a < 10 ? (feature ? 2 : 3) : a < 100 ? 1 : 0);
  const unit = feature ? factorUnit(feature) : '';
  return unit ? `${text} ${unit}` : text;
}

/* ---------- Текст бэкенда ---------- */

/**
 * Строка бэкенда для показа: e-нотация → «1,3 × 10⁻⁷», десятичная точка → запятая,
 * уровни low/medium/high/unknown → по-русски, длинное тире → короткое. Даты «28.11.2026» и ключи «A05_01.M02» не трогает.
 */
export function ruText(text: string | null | undefined): string {
  if (text === null || text === undefined) return '';
  return String(text)
    // «недоступен (A05_01.available = no)» → «выключен в A05_01»: без имени поля и английского «no»
    .replace(/(?:недоступен\s*)?\(?A05_01\.available\s*=\s*no\)?/g, 'выключен в A05_01')
    .replace(/\(?A05_01\.available\s*=\s*yes\)?/g, 'включён в A05_01')
    .replace(/(?<![\w.])(\d+(?:\.\d+)?)e([+-]?\d+)(?!\w|\.\d)/gi, (m) => risk(Number(m)))
    // Число и в конце фразы («Ra 1.6.»): после него не цифра и не «.цифра» — даты «28.11.2026» не задеты
    .replace(/(?<![\d.])(\d+)\.(\d+)(?!\d|\.\d)/g, '$1,$2')
    .replace(/\b(low|medium|high|unknown)\b/g, (m) => LEVEL_RU[m as RiskLevel])
    // Длинное тире бэкенда («M02 — недоступен», «n — 2/3») — коротким: на экране длинных тире нет
    .replace(/—/g, DASH);
}

/** Подпись «было → стало», разбитая по стрелкам: между частями рисуется иконка arrow. */
export function arrowParts(text: string | null | undefined): string[] {
  return ruText(text).split(/\s*→\s*/);
}

/** Значение поля из diff: число с запятой, список через пробел, статус по-русски. */
export function fieldValue(field: string, value: unknown): string {
  if (value === null || value === undefined || value === '') return DASH;
  if (Array.isArray(value)) return value.length ? value.map((x) => ruText(String(x))).join(' ') : DASH;
  if (typeof value === 'number') return num(value, 2);
  if (field === 'status') return labeled(OP_STATUS_RU, String(value))[0];
  if (field === 'reason_code') return reasonRu(String(value)) ?? DASH;
  return ruText(String(value));
}

/** Вопрос технологу для показа: уровень из префикса «[blocker] …», первая фраза и остальное. */
export interface QuestionParts {
  /** Уровень из префикса текста ([blocker], [info]…); null — префикса нет. */
  severity: string | null;
  /** Суть: первая фраза (до « Причина:» или первой точки с пробелом). */
  head: string;
  /** Остальной текст (подробности); '' — нет. */
  rest: string;
}

/** Текст вопроса без префикса уровня, с десятичной запятой; разделён на суть и подробности. */
export function questionParts(text: string | null | undefined): QuestionParts {
  const raw = String(text ?? '').trim();
  const pre = /^\[(\w+)\]\s*/.exec(raw);
  const body = ruText(pre ? raw.slice(pre[0].length) : raw);
  // Точка после цифры («Ø10.») или сокращения не режет фразу: ищем «. » перед заглавной буквой
  const cut = /\s+Причина:|\.\s+(?=[А-ЯЁA-Z])/.exec(body);
  const head = cut ? body.slice(0, cut.index).replace(/[.;:,\s]+$/, '') : body.replace(/\.$/, '');
  const rest = cut ? body.slice(cut.index).replace(/^[.\s]+/, '').trim() : '';
  return { severity: pre ? pre[1].toLowerCase() : null, head, rest };
}

/** Первая буква заглавной: отдельный элемент строки читается как самостоятельная фраза. */
export function cap(text: string): string {
  return text ? `${text.charAt(0).toUpperCase()}${text.slice(1)}` : text;
}

/** Пары скобок и кавычек: внутри них «; » и «: » текст не режут («[10; 10,015]», «(U04: …)»). */
const OPEN = '([{«“';
const CLOSE = ')]}»”';

/** Длина разделителя в позиции i (0 — разделителя нет). */
type SepAt = (text: string, i: number) => number;

/** Разделитель-строка: «; » или «: ». */
const sepStr = (sep: string): SepAt => (text, i) => (text.startsWith(sep, i) ? sep.length : 0);

/** Конец фразы: «. » перед заглавной буквой (точка после «Ø10» или в дате «28.11.2026» фразу не режет). */
const sentenceEnd: SepAt = (text, i) => (text[i] === '.' && /^\s+[А-ЯЁA-Z]/.test(text.slice(i + 1, i + 3)) ? 2 : 0);

/** Режет текст по разделителю только на верхнем уровне (вне скобок и кавычек); limit — наибольшее число частей. */
function splitTop(text: string, sepAt: SepAt, limit = Infinity): string[] {
  const out: string[] = [];
  let depth = 0;
  let from = 0;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (OPEN.includes(c)) depth += 1;
    else if (CLOSE.includes(c)) depth = Math.max(0, depth - 1);
    else if (depth === 0 && out.length < limit - 1) {
      const len = sepAt(text, i);
      if (len) {
        out.push(text.slice(from, i));
        from = i + len;
        i += len - 1;
      }
    }
  }
  out.push(text.slice(from));
  return out;
}

/**
 * Текст бэкенда отдельными короткими строками вместо склейки знаками: фразы и части через «; » — отдельные строки,
 * в каждой части «заголовок: пояснение» — две строки. Внутри скобок и кавычек не режем («[10; 10,015]»).
 * Смысл не меняется: только ruText, обрезка знака в конце и заглавная буква.
 * «Элемент H04: нет строки справочника» → [«Элемент H04», «Нет строки справочника»].
 */
export function textLines(text: string | null | undefined): string[] {
  const body = ruText(text).trim();
  if (!body) return [];
  return splitTop(body, sentenceEnd)
    .flatMap((sentence) => splitTop(sentence, sepStr('; ')))
    .flatMap((part) => splitTop(part, sepStr(': '), 2))
    .map((line) => cap(line.trim().replace(/[.;:,]+$/, '')))
    .filter(Boolean);
}

/** Русская форма слова по числу: forms — [1, 2–4, 5+] («операция», «операции», «операций»). */
export function plural(n: number, forms: readonly [string, string, string]): string {
  const m10 = n % 10;
  const m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return forms[0];
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return forms[1];
  return forms[2];
}

/** Момент «2026-11-28T09:00:00+03:00» → «28.11.2026 09:00» (время как записано, мск). */
export function moment(iso: string | null | undefined): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(iso || '');
  return m ? `${m[3]}.${m[2]}.${m[1]} ${m[4]}:${m[5]}` : (iso || DASH);
}

/** Время прогона для истории по Москве: created (ISO) или из id «20261205T051539-…» (UTC). */
export function runTime(run: Pick<RunListItem, 'id' | 'created'>): string {
  let t = run.created ? Date.parse(run.created) : NaN;
  if (Number.isNaN(t)) {
    const m = /^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})/.exec(run.id || '');
    if (m) t = Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]);
  }
  if (Number.isNaN(t)) return run.id;
  return new Intl.DateTimeFormat('ru-RU', {
    day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone: 'Europe/Moscow',
  }).format(t).replace(',', '');
}

/** Короткий тип оборудования из A05_01 («фрезерный центр», «контроль»…). */
export function shortType(type: string | null | undefined): string {
  const t = (type || '').toLowerCase();
  if (t.includes('фрезер')) return 'фрезерный центр';
  if (t.includes('сверл')) return 'сверлильный';
  if (t.includes('контрол')) return 'контроль';
  if (t.includes('перемещ')) return 'перемещение';
  return t.split(/[ ,]+/).slice(0, 2).join(' ');
}

/* ---------- Операции, кандидаты, документы ---------- */

type OpRef = Pick<RouteOp, 'op_code' | 'seq'>;

/** Ключ операции: код OP или номер позиции (у заблокированной операции кода может не быть). */
export const opKey = (o: OpRef): string => o.op_code || `seq-${o.seq}`;
/** Подпись операции: «OP10» или «поз. 060». */
export const opLabel = (o: OpRef): string => o.op_code || `поз. ${o.seq}`;
/** Короткая подпись в узле маршрута: «10» или номер позиции. */
export const opShort = (o: OpRef): string => (o.op_code ? o.op_code.replace(/^OP/, '') : String(o.seq ?? DASH));

/** Кандидат, которого справочник A05 вообще не допускает к операции. */
export const notAllowed = (c: Candidate): boolean => c.verdict === 'rejected' && /^NOT_ALLOWED/.test(c.reason_code || '');

const VERDICT_ORDER: Record<Verdict, number> = { chosen: 0, feasible: 1, rejected: 2 };

/** Кандидаты по порядку: выбран, допустимы, исключены (выключенные станки — первыми среди исключённых). */
export function sortCandidates(candidates: readonly Candidate[]): Candidate[] {
  const off = (c: Candidate) => (c.reason_code === 'NOT_AVAILABLE' ? -1 : 0);
  return [...candidates].sort((a, b) => (VERDICT_ORDER[a.verdict] ?? 3) - (VERDICT_ORDER[b.verdict] ?? 3) || off(a) - off(b));
}

/** Документы без повторов по адресу. */
export function uniqueDocs(run: Pick<RunSummary, 'docs'>): DocItem[] {
  const seen = new Set<string>();
  return (run.docs || []).filter((d) => (seen.has(d.url) ? false : (seen.add(d.url), true)));
}

/** Карта-заглушка заблокированной операции (docs_summary: kind «ОК-заглушка», файл «…_ЗАБЛОКИРОВАНО»). */
export const isBlockedDoc = (d: Pick<DocItem, 'kind' | 'name'>): boolean =>
  d.kind === 'ОК-заглушка' || /ЗАБЛОКИРОВАН/i.test(d.name || '');

/** Подпись документа: номер карты («ОК-060 заблокирована» у заглушки), «Прогноз A07_02» или вид. */
export function docLabel(d: DocItem): string {
  // Карта эскизов (КЭ) ссылается на свою ОК через card_id: подписываем её как «КЭ к ОК-070», а не дублем ОК
  if (d.kind === 'КЭ') return d.card_id ? `КЭ к ${d.card_id}` : 'Карта эскизов';
  if (d.card_id) return isBlockedDoc(d) ? `${d.card_id} заблокирована` : d.card_id;
  if (d.kind === 'A07_02') return 'Прогноз A07_02';
  return d.kind || d.name;
}

/** Класс оттенка документа: ОК ТК выделена, заглушка блокировки — k-blocked, остальные без выделения. */
export function docKindClass(d: DocItem): '' | 'k-ok-tk' | 'k-blocked' {
  if (isBlockedDoc(d)) return 'k-blocked';
  return d.kind === 'ОК ТК' ? 'k-ok-tk' : '';
}

/** Имя файла документа для текста: без расширения, «_» → пробел (кроме кодов форм «A07_02»), «ЗАБЛОКИРОВАНО» строчными. */
export function docFileLabel(name: string): string {
  return name.replace(/\.[a-z0-9]+$/i, '').replace(/_(?!\d)|(?<!\d)_/g, ' ').replace(/ЗАБЛОКИРОВАНО/g, 'заблокирована');
}

/** Порядок карт: МК, затем ОК и ОК ТК по номеру карты; документы без номера — на своих местах в начале. */
export function sortDocs(docs: readonly DocItem[]): DocItem[] {
  const numbered = docs.filter((d) => d.card_id);
  const sorted = [...numbered].sort((a, b) => cardNo(a.card_id!) - cardNo(b.card_id!) || a.card_id!.localeCompare(b.card_id!, 'ru'));
  let i = 0;
  return docs.map((d) => (d.card_id ? sorted[i++] : d));
}

/** Номер карты из «ОК-060», «ОК-ТК-090», «МК-1»; без номера — в конец. */
function cardNo(cardId: string): number {
  const m = /(\d+)\D*$/.exec(cardId);
  if (/^МК/.test(cardId)) return -1;
  return m ? Number(m[1]) : 1e9;
}

/** Комплект, из которого сделан прогон (по пути, id или окончанию пути). */
export function kitOfRun(run: Pick<RunSummary, 'kit'> | null | undefined, kits: readonly Kit[]): Kit | null {
  if (!run) return null;
  const kit = run.kit || '';
  return kits.find((k) => k.path === kit || k.id === kit || kit.endsWith(`/${k.id}`)) || null;
}

/* ---------- Маршрут: дорожки станков ---------- */

/** Перенос операции между станками из собственного diff перезапуска. */
export interface GhostMove {
  /** Код операции (или ключ diff). */
  key: string;
  before: string | null;
  after: string | null;
}

/** Переносы операций между станками из diff прогона. */
export function ghostMoves(run: { diff: Diff | null }): GhostMove[] {
  const diff = run.diff;
  if (!diff || !Array.isArray(diff.changed)) return [];
  return diff.changed
    .filter((c) => c.changes?.machine_id && c.changes.machine_id.before !== c.changes.machine_id.after)
    .map((c) => ({ key: c.op_code || c.key, before: c.changes.machine_id!.before, after: c.changes.machine_id!.after }));
}

/**
 * Дорожки маршрута: станки, на которых стоят операции, допустимые кандидаты, выключенные станки
 * и прежние станки перенесённых операций — в порядке A05_01; null в конце — дорожка «нет станка».
 */
export function routeLanes(run: Pick<RunSummary, 'route' | 'machines' | 'diff'>): (string | null)[] {
  const ops = run.route?.ops || [];
  const machines = run.machines || [];
  const used = new Set<string>();
  for (const op of ops) {
    if (op.machine_id) used.add(op.machine_id);
    for (const c of op.candidates || []) {
      if (c.verdict !== 'rejected' || c.reason_code === 'NOT_AVAILABLE') used.add(c.machine);
    }
  }
  for (const ch of ghostMoves(run)) if (ch.before) used.add(ch.before);
  const order = machines.map((m) => m.id);
  const lanes: (string | null)[] = [...used].sort((a, b) => {
    const ia = order.indexOf(a);
    const ib = order.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
  });
  if (ops.some((op) => !op.machine_id)) lanes.push(null);
  return lanes;
}

/* ---------- Агенты: состояния по событиям ---------- */

/** Состояние агента на орбите. */
export type AgentStatus = 'idle' | 'running' | 'done' | 'cached' | 'failed' | 'replan' | 'stopped';

export interface AgentState {
  st: AgentStatus;
  /** Наибольшая итерация A3/A4 (0 — не было). */
  iter: number;
  /** Время старта и завершения по событиям, мс эпохи. */
  t0?: number | null;
  t1?: number | null;
  /** Вид завершающего события (output, recomputed, external). */
  kind?: string;
  /** Длительность из карточки прогона, с. */
  sec?: number | null;
  /** Агент пересчитан без замера времени. */
  recomputed?: boolean;
}

/** Состояния шести агентов и петля A3 ⇄ A4 (была ли переработка маршрута). */
export interface AgentStates {
  st: Record<AgentId, AgentState>;
  loop: boolean;
}

/** Итерации A3/A4, запомненные по живому прогону. */
export type Iterations = Partial<Record<'A3' | 'A4', number>>;

const FINISHED = new Set(['output', 'recomputed', 'external']);

/** Состояния агентов по событиям events.jsonl (живой прогресс /api/jobs). */
export function statesFromEvents(events: readonly JobEvent[] | null | undefined): AgentStates {
  const st = Object.fromEntries(
    AGENTS.map((a) => [a.id, { st: 'idle', iter: 0, t0: null, t1: null } satisfies AgentState]),
  ) as Record<AgentId, AgentState>;
  let loop = false;
  for (const e of events || []) {
    const s = st[e.agent as AgentId];
    if (!s) continue;
    const ts = Date.parse(e.ts);
    if (e.iteration) s.iter = Math.max(s.iter, e.iteration);
    if (e.kind === 'started') { s.st = 'running'; s.t0 = ts; s.t1 = null; }
    else if (FINISHED.has(e.kind)) { s.st = 'done'; s.t1 = ts; s.kind = e.kind; }
    else if (e.kind === 'cache_hit') { s.st = 'cached'; s.t1 = ts; }
    else if (e.kind === 'failed') { s.st = 'failed'; s.t1 = ts; }
    else if (e.kind === 'replan') { s.st = 'replan'; loop = true; }
  }
  if (st.A3.iter > 1 || st.A4.iter > 1) loop = true;
  return { st, loop };
}

/** Состояния агентов готового прогона (из run.agents); iterations — из живого прогона, если был. */
export function statesFromRun(run: Pick<RunSummary, 'agents'>, iterations: Iterations = {}): AgentStates {
  const st = {} as Record<AgentId, AgentState>;
  for (const a of AGENTS) {
    const row = (run.agents || []).find((x) => x.agent === a.id);
    if (!row) { st[a.id] = { st: 'idle', iter: 0 }; continue; }
    const cached = (row.mode || '').startsWith('из базового');
    st[a.id] = {
      st: cached ? 'cached' : 'done', iter: iterations[a.id as 'A3' | 'A4'] || 0, sec: row.seconds,
      recomputed: row.mode === 'пересчёт' && row.seconds == null,
    };
  }
  return { st, loop: (iterations.A3 || 0) > 1 || (iterations.A4 || 0) > 1 };
}

/** Короткое состояние агента для экранного диктора; null — не объявлять. */
export function agentWord(s: AgentState): string | null {
  if (s.st === 'running') return s.iter > 1 ? `итерация ${s.iter}` : 'считает';
  const words: Partial<Record<AgentStatus, string>> = {
    done: 'готово', cached: 'из кэша', failed: 'ошибка', replan: 'вернул в A3', stopped: 'остановлен',
  };
  return words[s.st] ?? null;
}

/** Подпись под именем агента на орбите: «ожидает», «считает», «0,21 с»… */
export function agentSub(s: AgentState): string {
  switch (s.st) {
    case 'running': return s.iter > 1 ? `итерация ${s.iter}` : 'считает';
    case 'stopped': return 'остановлен';
    case 'cached': return 'из кэша';
    case 'failed': return 'ошибка';
    case 'replan': return 'вернул в A3';
    case 'done': {
      const sec = s.sec ?? (s.t0 && s.t1 ? (s.t1 - s.t0) / 1000 : null);
      if (s.recomputed) return 'пересчитан';
      return sec == null ? 'готово' : `${seconds(sec)} с`;
    }
    default: return 'ожидает';
  }
}

/** Последние объявленные слова агентов (для aria-live). */
export type AnnouncedWords = Partial<Record<AgentId, string | null>>;

/**
 * Что объявить диктору: агенты, чьё слово изменилось с прошлого раза.
 * Возвращает текст (или null) и новые запомненные слова.
 */
export function announceAgents(states: AgentStates, previous: AnnouncedWords): { text: string | null; words: AnnouncedWords } {
  const said: string[] = [];
  const words: AnnouncedWords = {};
  for (const a of AGENTS) {
    const word = agentWord(states.st[a.id]);
    if (word && previous[a.id] !== word) said.push(`${a.id} ${a.name}: ${word}`);
    words[a.id] = word;
  }
  return { text: said.length ? said.join('. ') : null, words };
}

/* ---------- Сцена: фреза и орбита ---------- */

/** Состояние сцены (атрибут data-state секции .stage). */
export type StageState = 'loading' | 'empty' | 'running' | 'done' | 'failed';

/** Подпись под таймером в центре фрезы. */
export function hubLabel(stage: StageState, isRerun: boolean): string {
  if (stage === 'running') return 'идёт расчёт';
  if (stage === 'failed') return 'ошибка';
  if (stage === 'done' && isRerun) return 'перезапуск';
  return 'прогон';
}

/** Точка на окружности радиуса r под углом deg (0 — справа, по часовой) вокруг (cx, cy). */
export function polar(r: number, deg: number, cx = 300, cy = 300): [number, number] {
  const a = (deg * Math.PI) / 180;
  return [cx + r * Math.cos(a), cy + r * Math.sin(a)];
}

/** Положение агента на орбите в процентах стороны квадрата 600×600 (для CSS --x/--y). */
export function agentPosition(angle: number): { x: string; y: string } {
  const [x, y] = polar(ORBIT_R, angle);
  return { x: `${((x / 600) * 100).toFixed(2)}%`, y: `${((y / 600) * 100).toFixed(2)}%` };
}

/* ---------- Условия перезапуска: черновик изменений ---------- */

/** Черновик изменений условий (поля формы и тумблеры станков). */
export interface PendingChanges {
  /** Станок → новое состояние «в работе»; только отличающиеся от прогона. */
  machines: Record<string, boolean>;
  /** Партия, шт, как введено. */
  batch: string;
  /** Момент прогноза «ДД.ММ.ГГГГ ЧЧ:ММ», как введено. */
  asOf: string;
  /** Строки справочников к удалению через пробел, запятую или точку с запятой. */
  drop: string;
}

/** Черновик по умолчанию: значения прогона, без изменений. */
export function pendingFromRun(run: Pick<RunSummary, 'route' | 'as_of'>): PendingChanges {
  return {
    machines: {},
    batch: run.route?.batch_size != null ? String(run.route.batch_size) : '',
    asOf: run.as_of ? moment(run.as_of) : '',
    drop: '',
  };
}

/** Станок «в работе» с учётом черновика. */
export function machineOn(machine: { id: string; available: boolean }, pending: PendingChanges): boolean {
  return pending.machines[machine.id] ?? machine.available !== false;
}

/** Черновик после переключения станка: совпадение с прогоном снимает изменение. */
export function toggleMachine(
  machine: { id: string; available: boolean }, pending: PendingChanges,
): PendingChanges {
  const next = !machineOn(machine, pending);
  const machines = { ...pending.machines };
  if (next === (machine.available !== false)) delete machines[machine.id];
  else machines[machine.id] = next;
  return { ...pending, machines };
}

/** Строка справочника к удалению: ТАБЛИЦА.КЛЮЧ. */
export const DROP_RE = /^[\p{L}\p{N}_]+\.[\p{L}\p{N}_.-]+$/u;

/** Изменения из черновика: тело перезапуска, подписи пилюль, ошибки и неверные поля. */
export interface CollectedChanges {
  set: string[];
  drop: string[];
  asOf: string | null;
  labels: string[];
  errors: string[];
  invalid: { batch: boolean; asOf: boolean; drop: boolean };
}

/** Список изменений из черновика: set, drop, as_of и подписи для пилюль. */
export function collectChanges(run: Pick<RunSummary, 'route' | 'as_of'>, pending: PendingChanges): CollectedChanges {
  const set: string[] = [];
  const drop: string[] = [];
  const labels: string[] = [];
  const errors: string[] = [];
  let asOf: string | null = null;
  for (const [id, on] of Object.entries(pending.machines)) {
    set.push(`A05_01.${id}.available=${on ? 'yes' : 'no'}`);
    labels.push(`${id} ${on ? 'включён' : 'выключен'}`);
  }
  const batchRaw = pending.batch.trim();
  const batchOk = batchRaw === '' || /^[1-9]\d{0,5}$/.test(batchRaw);
  if (!batchOk) errors.push('Партия должна быть целым числом от 1');
  else if (batchRaw && Number(batchRaw) !== run.route?.batch_size) {
    set.push(`order.batch_size=${Number(batchRaw)}`);
    labels.push(`партия ${num(Number(batchRaw), 0)} шт`);
  }
  const asRaw = pending.asOf.trim().replace(/\s+/g, ' ');
  const asMatch = /^(\d{2})\.(\d{2})\.(\d{4}) (\d{1,2}):(\d{2})$/.exec(asRaw);
  const asShape = asRaw === '' || Boolean(asMatch);
  const asReal = !asMatch || realMoment(asMatch);
  const asOk = asShape && asReal;
  if (!asShape) errors.push('Момент прогноза записывается как ДД.ММ.ГГГГ ЧЧ:ММ');
  else if (!asReal) errors.push('Такой даты или времени нет');
  else if (asMatch) {
    const [, dd, mm, yyyy, hh, mi] = asMatch;
    const hh2 = hh.padStart(2, '0');
    // Сравниваем нормализованный момент: «9:00» и «09:00» — одно и то же, не изменение
    if (`${dd}.${mm}.${yyyy} ${hh2}:${mi}` !== moment(run.as_of)) {
      asOf = `${yyyy}-${mm}-${dd}T${hh2}:${mi}:00+03:00`;
      labels.push(`прогноз ${dd}.${mm}.${yyyy} ${hh2}:${mi}`);
    }
  }
  const items = pending.drop.trim().split(/[\s,;]+/).filter(Boolean);
  const dropOk = items.every((x) => DROP_RE.test(x));
  if (!dropOk) errors.push('Строка справочника записывается как ТАБЛИЦА.КЛЮЧ');
  else for (const x of items) { drop.push(x); labels.push(`удалить ${x}`); }
  return { set, drop, asOf, labels, errors, invalid: { batch: !batchOk, asOf: !asOk, drop: !dropOk } };
}

/** Дата и время существуют: месяц 1–12, день в пределах месяца, час 0–23, минуты 0–59. */
function realMoment([, dd, mm, yyyy, hh, mi]: RegExpExecArray): boolean {
  const d = Number(dd);
  const m = Number(mm);
  const y = Number(yyyy);
  if (m < 1 || m > 12 || d < 1 || Number(hh) > 23 || Number(mi) > 59) return false;
  return new Date(Date.UTC(y, m - 1, d)).getUTCDate() === d;
}

/* ---------- Номер показа ---------- */

const shownIds = new WeakMap<object, number>();
let shownSeq = 0;

/**
 * Номер показа объекта данных: новый объект (новый прогноз, diff) — новый номер.
 * Им ключуется разметка, чтобы анимация появления проигрывалась заново, как после innerHTML в clay.
 */
export function showKey(obj: object): number {
  let id = shownIds.get(obj);
  if (id === undefined) {
    shownSeq += 1;
    id = shownSeq;
    shownIds.set(obj, id);
  }
  return id;
}

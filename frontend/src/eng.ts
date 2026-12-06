// Помощники для инженерных данных прогона (types.Engineering): подписи элементов и проверок,
// запись размеров и допусков в привычном технологу виде, строка источника числа, список для поиска по кодам.
// Только чистые функции, без DOM.

import { DASH, num } from './format';
import type { Sel } from './selection';
import type {
  DocItem, EngFeature, EngRequirement, Engineering, ForecastMachine, Quantity, RunSummary, SourceRef,
} from './types';

/** Вид элемента STEP по-русски (contracts/geometry.py Feature.kind). */
const KIND_RU: Record<string, string> = {
  base_plane: 'Базовая плоскость', outer_contour: 'Наружный контур', through_hole: 'Сквозное отверстие',
  blind_hole: 'Глухое отверстие', counterbore: 'Цековка', pocket: 'Карман', step: 'Уступ',
  bottom_step: 'Ступень снизу', chamfer: 'Фаска', slot: 'Паз', boss: 'Бобышка', unknown: 'Не распознан',
};

/** Вид элемента по-русски; незнакомый — как есть. */
export const kindRu = (kind: string | null | undefined): string => (kind && KIND_RU[kind]) || kind || DASH;

/** Название размера элемента. */
export const DIM_RU: Record<string, string> = {
  dia: 'Диаметр', depth: 'Глубина', width_x: 'Размер по X', length_y: 'Размер по Y', width: 'Ширина',
  corner_radius: 'Радиус углов', length: 'Длина', height: 'Высота', angle: 'Угол',
};

/** Размеры элемента одной строкой: «⌀6,6 × 20» у отверстия, «60 × 50 × 8 R6» у кармана. */
export function dimsText(f: Pick<EngFeature, 'dims'>): string {
  const d = f.dims || {};
  if (d.dia != null) return `⌀${num(d.dia, 3)}${d.depth != null ? ` × ${num(d.depth, 3)}` : ''}`;
  const parts = [d.width_x ?? d.width, d.length_y ?? d.length, d.depth].filter((v) => v != null).map((v) => num(v, 3));
  const radius = d.corner_radius != null ? ` R${num(d.corner_radius, 3)}` : '';
  return parts.length ? `${parts.join(' × ')}${radius}` : DASH;
}

/** Координаты «X; Y; Z». */
export function xyz(p: Partial<Record<'x' | 'y' | 'z', number | null>> | null | undefined): string {
  if (!p) return DASH;
  return ['x', 'y', 'z'].map((k) => num(p[k as 'x'], 3)).join('; ');
}

/** Число в тексте требования: «0.1», «-0,05». */
const NUMERIC = /^[+-]?\d+(?:[.,]\d+)?$/;
/** Число из текста с десятичной запятой; не число — как есть. */
const ru = (text: string): string => (NUMERIC.test(text) ? num(Number(text.replace(',', '.')), 4) : text);
/** Отклонение со знаком «+» или «−»; не число — как есть. */
const signed = (text: string): string => {
  const v = Number(text.replace(',', '.'));
  if (!NUMERIC.test(text)) return text;
  return `${v > 0 ? '+' : v < 0 ? '−' : ''}${num(Math.abs(v), 4)}`;
};

/** Номинал требования: число с запятой или обозначение как есть («A», «H7»). */
export const nominalText = (r: Pick<EngRequirement, 'nominal'>): string => (r.nominal ? ru(r.nominal) : DASH);

/** Отклонения требования: «±0,1», «+0,1 / −0,05», одно отклонение или пусто. */
export function devText(r: Pick<EngRequirement, 'lower' | 'upper'>): string {
  const lo = r.lower?.trim();
  const up = r.upper?.trim();
  if (!lo && !up) return '';
  if (lo && up && NUMERIC.test(lo) && NUMERIC.test(up) && Number(lo.replace(',', '.')) === -Number(up.replace(',', '.'))) {
    return `±${num(Math.abs(Number(up.replace(',', '.'))), 4)}`;
  }
  return [up && signed(up), lo && signed(lo)].filter(Boolean).join(' / ');
}

/** Параметр A02 без подчёркиваний: «Глубина_от_верха» → «Глубина от верха». */
export const paramText = (text: string | null | undefined): string => (text || '').replace(/_/g, ' ');

/** Источник числа одной строкой: «A06_02 · RES_POCK_R · n_min_rpm». */
export function srcText(s: SourceRef): string {
  return [s.table, s.row, s.column].filter(Boolean).join(' · ');
}

/** Источники без повторов, в порядке появления. */
export function uniqueSources(list: readonly SourceRef[]): SourceRef[] {
  const seen = new Set<string>();
  return list.filter((s) => {
    const key = srcText(s);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** Подсказка к числу: правило получения и источники. */
export function quantityTitle(q: Quantity | null | undefined): string | undefined {
  if (!q) return undefined;
  const lines = [q.derivation, ...uniqueSources(q.sources).map(srcText)].filter(Boolean);
  return lines.length ? lines.join('\n') : undefined;
}

/** Проверка выполнимости по-русски (agents/a4_process). */
const CHECK_RU: Record<string, string> = {
  envelope: 'Рабочая зона', method: 'Метод обработки', tool_machine: 'Инструмент', holder_machine: 'Державка',
  fixture_machine: 'Приспособление', mode_row: 'Строка режимов', rpm_range: 'Обороты', feed_range: 'Подача',
  reach: 'Вылет инструмента', geometry: 'Геометрия', positioning: 'Точность станка',
};

/** Проверка выполнимости по-русски; незнакомая — код без подчёркиваний. */
export const checkRu = (check: string): string => CHECK_RU[check] || check.replace(/_/g, ' ');

/** Состояние станка в A08 по-русски. */
export const STATE_RU: Record<string, string> = {
  RUN: 'работа', IDLE: 'простой', FAILURE: 'отказ', PLANNED_MAINT: 'плановое ТО', OTHER_STOP: 'останов',
};

/** Категория оснастки A06_01 коротко: для заголовка свойств. */
function toolKind(category: string | null | undefined): string {
  return category || 'Оснастка';
}

/** Прогноз станка операции. */
export function machineRisk(run: Pick<RunSummary, 'forecast'> | null, machineId: string | null | undefined): ForecastMachine | null {
  if (!run?.forecast || !machineId) return null;
  return run.forecast.machines.find((m) => m.machine_id === machineId) ?? null;
}

/** Единицы требований (A02 пишет их латиницей) по-русски; незнакомая — как есть. */
const UNIT_RU: Record<string, string> = { mm: 'мм', um: 'мкм', 'µm': 'мкм', deg: '°', min: 'мин', pcs: 'шт', rpm: 'об/мин' };
/** Единица требования по-русски; пустая — пусто. */
export const unitRu = (unit: string | null | undefined): string => (unit ? UNIT_RU[unit.trim().toLowerCase()] ?? unit : '');

/** Название модели прогноза по-русски (как в сводке A07_02); незнакомое — как есть. */
const MODEL_RU: Record<string, string> = { logreg_l2: 'логистическая регрессия с L2-регуляризацией' };
/** Модель прогноза по-русски; пустая — «–». */
export const modelRu = (name: string | null | undefined): string => (name ? MODEL_RU[name] ?? name : DASH);

/** Установ по операциям: «setup-OP50-OP60» → «OP50–OP60». */
export const setupText = (id: string | null | undefined): string => (id ?? '').replace(/^setup-/, '').replace(/-(?=OP)/g, DASH);

/**
 * Карта по номеру («ОК-040»): её файл из списка документов, содержание открывается в окне (см. docTarget).
 * Файла карты нет — раздел HTML-копии комплекта; null — показать нечего.
 */
export function cardSel(run: Pick<RunSummary, 'docs'> | null, cardId: string | null | undefined): Sel | null {
  if (!run || !cardId) return null;
  // Карта эскизов носит номер своей ОК: по номеру открывается сама ОК, а не эскиз
  // Сводки, прогноз и вопросы номера карты не имеют: их раздел комплекта известен по виду документа
  const own = run.docs.find((d) => d.kind !== 'КЭ' && !/\.html?$/i.test(d.name)
    && (d.card_id ? d.card_id === cardId : KIND_ANCHOR[d.kind ?? ''] === cardId));
  if (own && docTarget(run, own)) return { t: 'doc', url: own.url };
  const html = run.docs.find((d) => /\.html?$/i.test(d.name));
  return html ? { t: 'doc', url: html.url, anchor: cardId } : null;
}

/** Раздел HTML-комплекта, в котором лежит содержание документа: по виду документа. */
const KIND_ANCHOR: Record<string, string> = {
  'МК': 'МК', A07_02: 'A07_02', 'Вопросы технологу': 'Вопросы', 'Сводка исходных данных': 'Сводка',
};

/** Что открыть в окне, чтобы увидеть содержание документа. */
export interface DocTarget {
  /** Адрес HTML с содержанием. */
  url: string;
  /** Раздел внутри него («ОК-040», «МК»); null — с начала. */
  anchor: string | null;
  /** html — текст карт; pdf — карта эскизов, показывается средством просмотра PDF. */
  kind: 'html' | 'pdf';
}

/**
 * Содержание документа для показа в окне. HTML открывается сам (anchor — карта внутри него).
 * Карта эскизов (PDF) показывается сама. Карта .docx (МК, ОК, ОК ТК, сводки) показывается своим разделом HTML-комплекта того же прогона:
 * оба файла выпускает агент 5 из одних данных. null — показать нечего (комплекта нет или раздел неизвестен).
 */
export function docTarget(run: Pick<RunSummary, 'docs'> | null, doc: DocItem | null | undefined, anchor?: string | null): DocTarget | null {
  if (!run || !doc) return null;
  if (/\.html?$/i.test(doc.name)) return { url: doc.url, anchor: anchor ?? null, kind: 'html' };
  // Карта эскизов — PDF с изображением из STEP: показывается сама, а не разделом комплекта
  if (/\.pdf$/i.test(doc.name)) return { url: doc.url, anchor: null, kind: 'pdf' };
  const html = run.docs.find((d) => /\.html?$/i.test(d.name));
  const section = doc.card_id ?? KIND_ANCHOR[doc.kind ?? ''] ?? null;
  return html && section ? { url: html.url, anchor: section, kind: 'html' } : null;
}

/** Число закрытых требований: у которых есть операция и пункт контроля. */
export function coverageCount(eng: Pick<Engineering, 'requirements'>): { covered: number; total: number } {
  const total = eng.requirements.length;
  const covered = eng.requirements.filter((r) => r.coverage.length > 0).length;
  return { covered, total };
}

/** Строка поиска по кодам: код, подпись, раздел и объект, который она выбирает. */
export interface SearchItem {
  code: string;
  label: string;
  group: string;
  sel: Sel;
}

/** Всё, что можно найти по коду: операции, переходы, элементы, требования, станки, оснастка, правила, документы. */
export function searchItems(eng: Engineering | null, docs: readonly DocItem[] = []): SearchItem[] {
  if (!eng) return [];
  const items: SearchItem[] = [];
  for (const op of eng.ops) {
    items.push({ code: op.seq, label: `${op.op_code ?? ''} ${op.name}`.trim(), group: 'Операция', sel: { t: 'op', id: op.seq } });
    for (const tr of op.transitions) {
      items.push({ code: tr.tid, label: `${op.seq}.${tr.tr_no} ${tr.text}`, group: 'Переход', sel: { t: 'tr', op: op.seq, id: tr.tr_no } });
    }
  }
  for (const f of eng.geometry?.features ?? []) {
    items.push({
      code: f.fid, label: `${kindRu(f.kind)} ${dimsText(f)}${f.element_id ? ` · ${f.element_id}` : ''}`, group: 'Элемент',
      sel: { t: 'feature', id: f.fid },
    });
  }
  for (const r of eng.requirements) {
    items.push({
      code: r.requirement_id, label: `${r.element_id} ${paramText(r.parameter)} ${nominalText(r)} ${devText(r)}`.trim(),
      group: 'Требование', sel: { t: 'req', id: r.requirement_id },
    });
  }
  for (const m of eng.machines) {
    items.push({ code: m.id, label: [m.model, m.equipment_type].filter(Boolean).join(' · '), group: 'Станок', sel: { t: 'machine', id: m.id } });
  }
  for (const t of eng.tooling) {
    items.push({ code: t.id, label: t.description ?? '', group: toolKind(t.category), sel: { t: 'tool', id: t.id } });
  }
  for (const r of eng.rules) {
    items.push({ code: r.rule_id, label: r.text_excerpt, group: 'Правило A04', sel: { t: 'rule', id: r.rule_id } });
  }
  for (const d of docs) {
    items.push({ code: d.card_id ?? d.kind ?? 'Док', label: d.name, group: 'Документ', sel: { t: 'doc', url: d.url } });
  }
  return items;
}

/** Поиск: все слова запроса встречаются в коде или подписи; совпадение по началу кода — выше. */
export function searchFilter(items: readonly SearchItem[], query: string, limit = 40): SearchItem[] {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return items.slice(0, limit);
  const scored: { item: SearchItem; score: number }[] = [];
  for (const item of items) {
    const code = item.code.toLowerCase();
    const text = `${code} ${item.label.toLowerCase()} ${item.group.toLowerCase()}`;
    if (!words.every((w) => text.includes(w))) continue;
    const first = words[0];
    scored.push({ item, score: code === first ? 0 : code.startsWith(first) ? 1 : code.includes(first) ? 2 : 3 });
  }
  return scored.sort((a, b) => a.score - b.score).slice(0, limit).map((s) => s.item);
}

// Свой комплект из файлов оператора: какой файл чем является и чего не хватает до расчёта.
// Правила те же, что на сервере (web/uploads.py): STEP — по заголовку ISO-10303-21, задание — CSV
// «Параметр,Значение» или Word, справочники — по набору столбцов первой строки CSV. Сервер проверяет
// всё ещё раз; здесь — только подсказка оператору до отправки.

import type { KitFileKind, UploadFile } from './types';

/** Без этих файлов расчёт не запустить. */
export const REQUIRED_KINDS: readonly KitFileKind[] = ['step', 'A02', 'order'];
/** Справочники цеха: по желанию, иначе берутся стандартные. */
export const SHOP_KINDS: readonly KitFileKind[] = ['A05_01', 'A05_02', 'A05_03', 'A06_01', 'A06_02', 'A08', 'A09'];

/** Название вида файла комплекта для строки окна «Свой комплект». */
export const KIND_TITLES: Record<KitFileKind, string> = {
  step: '3D-модель STEP',
  A02: 'Требования A02',
  order: 'Производственное задание',
  A05_01: 'A05_01 Оборудование',
  A05_02: 'A05_02 Операции',
  A05_03: 'A05_03 Переходы',
  A06_01: 'A06_01 Оснастка',
  A06_02: 'A06_02 Режимы',
  A08: 'A08 История показаний',
  A09: 'A09 Журнал событий',
  profile: 'Профиль импорта',
};

/** Вид CSV по столбцам первой строки: первый подошедший набор (как CSV_KINDS на сервере). */
const CSV_KINDS: readonly [KitFileKind, readonly string[]][] = [
  ['A02', ['requirement_id', 'element_id', 'parameter']],
  ['A05_01', ['machine_id', 'equipment_type', 'available']],
  ['A05_02', ['operation_id', 'operation_name']],
  ['A05_03', ['transition_id', 'operation_id']],
  ['A06_01', ['resource_id', 'category']],
  ['A06_02', ['cutting_resource_id', 'material']],
  ['A08', ['machine_id', 'timestamp']],
  ['A09', ['event_id', 'machine_id', 'event_type']],
];

/** Первая строка CSV как список столбцов (BOM и кавычки убраны). */
export function csvColumns(head: string): string[] {
  const line = head.replace(/^\uFEFF/, '').split(/\r?\n/, 1)[0] ?? '';
  // Заводской CSV из Excel бывает с «;» или табуляцией: разделитель — тот, что чаще в первой строке
  const delimiter = [',', ';', '\t'].reduce((best, d) => (line.split(d).length > line.split(best).length ? d : best), ',');
  return line.split(delimiter).map((cell) => cell.trim().replace(/^"|"$/g, ''));
}

/** Профиль импорта: первая строка «что,было,стало». */
const isProfile = (head: string): boolean => csvColumns(head).slice(0, 3).map((c) => c.toLowerCase()).join(',') === 'что,было,стало';

/** Переименования столбцов из профиля импорта: заводское название (без регистра) → столбец схемы. */
export function profileColumns(head: string): Map<string, string> {
  const result = new Map<string, string>();
  const lines = head.replace(/^\uFEFF/, '').split(/\r?\n/).slice(1);
  for (const line of lines) {
    const [rule, from, to] = csvColumns(line);
    if (rule?.toLowerCase() === 'столбец' && from && to) result.set(from.toLowerCase(), to);
  }
  return result;
}

/** Вид файла по имени и началу содержимого; columns — переименования профиля импорта; null — не распознан. */
export function kindOf(name: string, head: string, columns?: Map<string, string>): KitFileKind | null {
  const lower = name.toLowerCase();
  if (lower.endsWith('.step') || lower.endsWith('.stp') || head.trimStart().startsWith('ISO-10303-21')) return 'step';
  if (lower.endsWith('.docx')) return 'order';
  if (!lower.endsWith('.csv')) return null;
  if (isProfile(head)) return 'profile';
  const own = csvColumns(head);
  const first = (own[0] ?? '').toLowerCase();
  if (first === 'параметр' || first === 'поле') return 'order';
  const native = CSV_KINDS.find(([, needed]) => needed.every((c) => own.includes(c)));
  if (native || !columns) return native ? native[0] : null;
  // Не узнан как есть — пробуем названия столбцов после профиля импорта (так же решает сервер)
  const mapped = own.map((c) => columns.get(c.toLowerCase()) ?? c);
  const found = CSV_KINDS.find(([, needed]) => needed.every((c) => mapped.includes(c)));
  return found ? found[0] : null;
}

/** Выбранный файл и что это. */
export interface Picked {
  file: File;
  kind: KitFileKind | null;
  /** Начало файла: по нему вид пересчитывается, когда добавлен профиль импорта. */
  head?: string;
}

/** Виды выбранных файлов с учётом профиля импорта среди них. */
export function classifyPicked(picked: readonly Picked[]): Picked[] {
  const profile = picked.find((p) => p.kind === 'profile');
  const columns = profile?.head ? profileColumns(profile.head) : undefined;
  return picked.map((p) => (p.kind === 'profile' || p.head === undefined ? p : { ...p, kind: kindOf(p.file.name, p.head, columns) }));
}

/** Добавляет файлы к выбранным: файл того же вида заменяет прежний (оператор выбрал исправленный). */
export function mergePicked(current: readonly Picked[], added: readonly Picked[]): Picked[] {
  const result = [...current];
  for (const item of added) {
    const same = item.kind ? result.findIndex((p) => p.kind === item.kind) : result.findIndex((p) => p.file.name === item.file.name);
    if (same >= 0) result[same] = item;
    else result.push(item);
  }
  return result;
}

/** Чего не хватает до расчёта. */
export function missingKinds(picked: readonly Picked[]): KitFileKind[] {
  return REQUIRED_KINDS.filter((kind) => !picked.some((p) => p.kind === kind));
}

/** Начало файла как текст: для определения вида хватает первых килобайт. */
export async function readHead(file: File): Promise<string> {
  const bytes = await file.slice(0, 4096).arrayBuffer();
  // Excel в русской Windows сохраняет CSV в Windows-1251: не UTF-8 — читаем в ней
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder('windows-1251').decode(bytes);
  }
}

/** Файл для отправки: имя и содержимое в base64. */
export async function toUpload(file: File): Promise<UploadFile> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = '';
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return { name: file.name, content: btoa(binary) };
}

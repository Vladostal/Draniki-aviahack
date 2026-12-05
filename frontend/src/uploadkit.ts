// Свой комплект из файлов оператора: какой файл чем является и чего не хватает до расчёта.
// Правила те же, что на сервере (web/uploads.py): STEP — по заголовку ISO-10303-21, задание — CSV
// «Параметр,Значение» или Word, справочники — по набору столбцов первой строки CSV. Сервер проверяет
// всё ещё раз; здесь — только подсказка оператору до отправки.

import type { KitFileKind, UploadFile } from './types';

/** Без этих файлов расчёт не запустить. */
export const REQUIRED_KINDS: readonly KitFileKind[] = ['step', 'A02', 'order'];
/** Справочники цеха: по желанию, иначе берутся стандартные. */
export const SHOP_KINDS: readonly KitFileKind[] = ['A05_01', 'A05_02', 'A05_03', 'A06_01', 'A06_02', 'A08', 'A09'];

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
  const line = head.replace(/^﻿/, '').split(/\r?\n/, 1)[0] ?? '';
  return line.split(',').map((cell) => cell.trim().replace(/^"|"$/g, ''));
}

/** Вид файла по имени и началу содержимого; null — не распознан. */
export function kindOf(name: string, head: string): KitFileKind | null {
  const lower = name.toLowerCase();
  if (lower.endsWith('.step') || lower.endsWith('.stp') || head.trimStart().startsWith('ISO-10303-21')) return 'step';
  if (lower.endsWith('.docx')) return 'order';
  if (!lower.endsWith('.csv')) return null;
  const columns = csvColumns(head);
  const first = (columns[0] ?? '').toLowerCase();
  if (first === 'параметр' || first === 'поле') return 'order';
  const found = CSV_KINDS.find(([, needed]) => needed.every((c) => columns.includes(c)));
  return found ? found[0] : null;
}

/** Выбранный файл и что это. */
export interface Picked {
  file: File;
  kind: KitFileKind | null;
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
  return file.slice(0, 4096).text();
}

/** Файл для отправки: имя и содержимое в base64. */
export async function toUpload(file: File): Promise<UploadFile> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = '';
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return { name: file.name, content: btoa(binary) };
}

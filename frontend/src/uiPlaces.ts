// Места окна, которые помощник называет в ответах: надпись в «ёлочках» → значок и сам элемент окна.
// В ответе рядом с надписью ставится её значок, щелчок открывает вкладку (если это вкладка) и подсвечивает место.
// Перечень надписей совпадает с src/cncplan/assistant/interface.py (PLACES и разделы из готовых ответов).

import type { IconName } from './icons';
import { DOCK_TABS } from './tabs';

/** Место окна, которое помощник может назвать: надпись, значок и что подсветить. */
export interface UiPlace {
  /** Надпись как в окне. */
  name: string;
  icon: IconName;
  /** Селектор элемента окна, который подсвечивается. */
  target: string;
  /** Вкладка, которую можно открыть щелчком, не уводя оператора из диалога. */
  open?: boolean;
}

/** Селектор элемента по data-testid. */
const at = (testId: string) => `[data-testid="${testId}"]`;
/** Сколько горит подсветка, мс. */
const SPOT_MS = 2600;

/** Все места окна, известные помощнику; вкладки дока добавляются из DOCK_TABS. */
const UI_PLACES: readonly UiPlace[] = [
  { name: 'Загрузить', icon: 'upload', target: at('upload-open') },
  { name: 'Рассчитать', icon: 'play', target: at('run-button') },
  { name: 'Пересчитать', icon: 'rerun', target: at('rerun-button') },
  { name: 'Поиск по коду', icon: 'search', target: at('search-open') },
  { name: 'Вид', icon: 'sliders', target: at('view-menu-open') },
  { name: 'Навигатор', icon: 'tree', target: at('tab-nav'), open: true },
  { name: 'Детали', icon: 'folder', target: at('tab-parts'), open: true },
  { name: 'Комплекты', icon: 'box', target: at('tab-parts'), open: true },
  { name: 'Рассчитать все', icon: 'play', target: at('tab-parts'), open: true },
  { name: 'Модель', icon: 'box', target: at('tab-model'), open: true },
  { name: 'Вибрации шпинделя', icon: 'activity', target: at('tab-nav'), open: true },
  { name: 'Вибрации', icon: 'activity', target: at('tab-vibro'), open: true },
  ...DOCK_TABS.map((t): UiPlace => ({ name: t.label, icon: t.icon, target: at(`tab-${t.id}`), open: true })),
  // Разделы внутри вкладок: ведём на саму вкладку
  { name: 'Условия пересчёта', icon: 'compare', target: at('tab-changes'), open: true },
  { name: 'Что изменилось', icon: 'compare', target: at('tab-changes'), open: true },
  { name: 'История прогонов', icon: 'history', target: at('tab-changes'), open: true },
  { name: 'Документы', icon: 'folder', target: at('tab-nav'), open: true },
  { name: 'Открыть карту', icon: 'file', target: at('tab-control'), open: true },
  // Правая панель: только подсветка — открыть «Свойства» значило бы спрятать сам диалог
  { name: 'Источники', icon: 'info', target: at('tab-props') },
  { name: 'Свойства', icon: 'info', target: at('tab-props') },
  { name: 'Помощник', icon: 'chat', target: at('tab-assistant') },
];

/** Основа слова без окончания: «Изменениях» узнаётся как «Изменения». Короткие надписи — только точно. */
const stem = (word: string) => word.slice(0, word.length - 2);

/** Место окна по надписи из ответа; модель может поставить надпись в падеж — сверяем по основе слова. */
export function findPlace(text: string): UiPlace | null {
  const said = text.trim().toLowerCase();
  const exact = UI_PLACES.find((p) => p.name.toLowerCase() === said);
  if (exact || said.includes(' ')) return exact ?? null;
  return UI_PLACES.find((p) => {
    const name = p.name.toLowerCase();
    return !name.includes(' ') && name.length >= 6 && Math.abs(name.length - said.length) <= 3 && said.startsWith(stem(name));
  }) ?? null;
}

/** Ответ по кускам: обычный текст и надписи окна (в тексте они стоят в «ёлочках»). */
export function splitPlaces(text: string): (string | { place: UiPlace; label: string })[] {
  const parts: (string | { place: UiPlace; label: string })[] = [];
  let last = 0;
  for (const m of text.matchAll(/«([^«»]+)»/g)) {
    const place = findPlace(m[1]);
    if (!place) continue;
    if (m.index > last) parts.push(text.slice(last, m.index));
    parts.push({ place, label: m[1] });
    last = m.index + m[0].length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

/**
 * Показать место в окне: вкладку открыть, элемент подсветить на SPOT_MS. false — элемента сейчас нет на экране
 * (например, «Пересчитать» видна только на вкладке «Изменения»).
 */
export function showPlace(place: UiPlace, root: ParentNode = document): boolean {
  const el = root.querySelector<HTMLElement>(place.target);
  if (!el) return false;
  if (place.open && el.getAttribute('aria-selected') !== 'true') el.click();
  el.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  // Метка в data-атрибуте: React при перерисовке его не трогает; снятие и постановка заново перезапускают мигание
  delete el.dataset.spot;
  void el.offsetWidth;
  el.dataset.spot = 'on';
  window.setTimeout(() => { delete el.dataset.spot; }, SPOT_MS);
  return true;
}

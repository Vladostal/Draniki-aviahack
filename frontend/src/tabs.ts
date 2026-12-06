// Вкладки дока под 3D-видом и адрес окна: #run=<id>&tab=<вкладка>.
// Старые ссылки вида &screen=route|changes|docs открывают соответствующую вкладку.

import type { DockTab } from './components/ctx';
import type { IconName } from './icons';

/** Вкладки дока по порядку: id, подпись и значок. */
export const DOCK_TABS: readonly { id: DockTab; label: string; icon: IconName }[] = [
  { id: 'route', label: 'Маршрут', icon: 'route' },
  { id: 'reqs', label: 'Требования', icon: 'ruler' },
  { id: 'control', label: 'Контроль', icon: 'clipboard' },
  { id: 'machines', label: 'Станки', icon: 'machine' },
  { id: 'refs', label: 'Справочники', icon: 'book' },
  { id: 'changes', label: 'Изменения', icon: 'compare' },
  { id: 'options', label: 'Варианты', icon: 'checks' },
  { id: 'questions', label: 'Вопросы', icon: 'help' },
  { id: 'log', label: 'Журнал', icon: 'list' },
];

const isTab = (value: string | undefined): value is DockTab => DOCK_TABS.some((t) => t.id === value);

/** Безопасное декодирование id из адреса: битый %-код даёт undefined, а не URIError. */
function decodeId(raw: string | undefined): string | undefined {
  if (raw === undefined) return undefined;
  try { return decodeURIComponent(raw); } catch { return undefined; }
}

/** Прогон из адреса #run=<id>; нет — undefined. */
export const runFromHash = (hash: string): string | undefined => decodeId(/run=([^&]+)/.exec(hash)?.[1]);

/** Вкладка из адреса: tab=<вкладка>, иначе прежний screen=<экран>; нет — null. */
export function tabFromHash(hash: string): DockTab | null {
  const tab = /[#&]tab=([a-z]+)/.exec(hash)?.[1];
  if (isTab(tab)) return tab;
  const screen = /[#&]screen=([a-z]+)/.exec(hash)?.[1];
  return isTab(screen) ? screen : null;
}

/** Адрес окна для прогона и вкладки. */
export const hashOf = (runId: string, tab: DockTab): string => `#run=${encodeURIComponent(runId)}&tab=${tab}`;

// Экраны приложения вместо одной длинной страницы: четыре вкладки в шапке.
// Связанное лежит вместе. Прогноз рисков станков стоит на «Маршруте», потому что риск влияет на выбор станка.
// История прогонов стоит на «Изменениях», потому что из неё сравнивают прогоны.

export type ScreenId = 'run' | 'route' | 'changes' | 'docs';

export interface ScreenTab {
  id: ScreenId;
  label: string;
  /** Экран недоступен (например, ещё нет прогона). */
  disabled?: boolean;
}

export const SCREENS: readonly { id: ScreenId; label: string }[] = [
  { id: 'run', label: 'Расчёт' },
  { id: 'route', label: 'Маршрут' },
  { id: 'changes', label: 'Изменения' },
  { id: 'docs', label: 'Документы' },
];

const IDS = SCREENS.map((s) => s.id) as readonly string[];

/** Старые адреса бывших вкладок: ссылки и закладки ведут на экран, где этот блок лежит теперь. */
const LEGACY: ReadonlyMap<string, ScreenId> = new Map<string, ScreenId>([['forecast', 'route'], ['history', 'changes']]);

/** Экран из адреса #run=<id>&screen=<экран>. Неизвестный или отсутствующий экран даёт null. */
export function screenFromHash(hash: string): ScreenId | null {
  const value = /(?:^#|&)screen=([a-z]+)/.exec(hash)?.[1] ?? '';
  if (IDS.includes(value)) return value as ScreenId;
  return LEGACY.get(value) ?? null;
}

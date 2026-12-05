// Экраны приложения вместо одной длинной страницы: каждый блок — своё окно во всю высоту.

export type ScreenId = 'run' | 'route' | 'forecast' | 'changes' | 'docs' | 'history';

export interface ScreenTab {
  id: ScreenId;
  label: string;
  /** Экран недоступен (например, ещё нет прогона). */
  disabled?: boolean;
}

export const SCREENS: readonly { id: ScreenId; label: string }[] = [
  { id: 'run', label: 'Расчёт' },
  { id: 'route', label: 'Маршрут' },
  { id: 'forecast', label: 'Прогноз' },
  { id: 'changes', label: 'Изменения' },
  { id: 'docs', label: 'Документы' },
  { id: 'history', label: 'История' },
];

const IDS = SCREENS.map((s) => s.id) as readonly string[];

/** Экран из адреса: #run=<id>&screen=<экран>; неизвестный или отсутствующий — null. */
export function screenFromHash(hash: string): ScreenId | null {
  const value = /(?:^#|&)screen=([a-z]+)/.exec(hash)?.[1] ?? '';
  return IDS.includes(value) ? (value as ScreenId) : null;
}

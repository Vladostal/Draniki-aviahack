// Верхняя панель окна: комплект, «Рассчитать», поиск по кодам и меню «Вид» (масштаб, тема, размеры панелей).
// Помощник открывается вкладкой правой панели: второй кнопки для него здесь нет.

import { Icon } from '../icons';
import type { Kit } from '../types';
import { ViewMenu } from './ViewMenu';

export interface TopBarProps {
  kits: Kit[];
  kitId: string;
  onKitChange: (id: string) => void;
  busy: boolean;
  onRun: () => void;
  /** Загрузка своего комплекта; undefined — недоступна (режим образцов). */
  onUpload?: () => void;
  onSearch: () => void;
  /** Вернуть размеры панелей к исходным. */
  onResetLayout: () => void;
}

/** Название комплекта в списке: номер детали; загруженный через «Свой комплект» — с пометкой «(свой)». */
const kitName = (k: Kit): string => `${k.part ?? k.label}${k.uploaded ? ' (свой)' : ''}`;

/** Комплекты по алфавиту, числа в названии — как числа (NP-2 раньше NP-10); при равном номере выданный раньше своего. */
export const sortKits = (kits: readonly Kit[]): Kit[] => [...kits].sort((a, b) => (
  (a.part ?? a.label).localeCompare(b.part ?? b.label, 'ru', { numeric: true }) || Number(Boolean(a.uploaded)) - Number(Boolean(b.uploaded)) || a.id.localeCompare(b.id)
));

export function TopBar({ kits, kitId, onKitChange, busy, onRun, onUpload, onSearch, onResetLayout }: TopBarProps) {
  return (
    <header className="topbar" data-testid="topbar">
      <div className="brand" title="Draniki: техпроцесс для станков с ЧПУ"><i className="brand-mark"><Icon name="op" /></i>Draniki</div>
      <div className="kit-box">
        <label htmlFor="kit-select">Комплект</label>
        <select id="kit-select" data-testid="kit-select" value={kitId} disabled={busy} onChange={(e) => onKitChange(e.target.value)}>
          {!kits.length && <option value="">нет комплектов</option>}
          {/* Только номер детали; загруженный через «Свой комплект» — с пометкой «(свой)» */}
          {sortKits(kits).map((k) => <option key={k.id} value={k.id}>{kitName(k)}</option>)}
        </select>
        <Icon name="chevron" />
      </div>
      {onUpload && (
        <button type="button" className="tbtn" data-testid="upload-open" disabled={busy} onClick={onUpload} title="Загрузить свой комплект: STEP, требования, задание">
          <Icon name="upload" />Свой комплект
        </button>
      )}
      <button type="button" className="btn primary" data-testid="run-button" disabled={busy || !kitId} onClick={onRun}>
        <Icon name="play" />{busy ? 'Идёт расчёт' : 'Рассчитать'}
      </button>
      <span className="grow" />
      <button type="button" className="search-open" data-testid="search-open" onClick={onSearch} title="Найти операцию, элемент, требование, станок или инструмент по коду">
        <Icon name="search" /><span>Поиск по коду</span><kbd>Ctrl K</kbd>
      </button>
      <span className="grow" />
      <ViewMenu onResetLayout={onResetLayout} />
    </header>
  );
}

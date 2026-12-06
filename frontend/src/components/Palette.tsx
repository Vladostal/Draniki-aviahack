// Поиск по кодам (Ctrl+K): операция, переход, элемент, требование, станок, оснастка, правило, документ — и детали:
// по обозначению можно перейти к другой детали, как к файлу в редакторе.
// Enter выбирает объект в окне; стрелки листают, Esc закрывает.

import { useEffect, useMemo, useRef, useState } from 'react';
import { searchFilter, searchItems, type SearchItem } from '../eng';
import { PART } from '../selection';
import { uniqueDocs } from '../format';
import { useWorkspace } from './ctx';

/** Деталь в поиске: обозначение, состояние словами и действие «открыть». */
export interface PalettePart {
  code: string;
  label: string;
  open: () => void;
}

/** Окно поиска по кодам: объекты открытого прогона и переход к другой детали. */
export function Palette({ open, onClose, parts = [] }: { open: boolean; onClose: () => void; parts?: readonly PalettePart[] }) {
  const { run, eng, select } = useWorkspace();
  const [query, setQuery] = useState('');
  const [index, setIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  // Детали идут после объектов открытого прогона; действие хранится рядом с записью поиска
  const actions = useMemo(() => new Map<SearchItem, () => void>(), [parts]);
  const items = useMemo(() => {
    const own = searchItems(eng, run ? uniqueDocs(run) : []);
    const other = parts.map((p): SearchItem => {
      const item: SearchItem = { code: p.code, label: p.label, group: 'Деталь', sel: PART };
      actions.set(item, p.open);
      return item;
    });
    return [...own, ...other];
  }, [eng, run, parts, actions]);
  const found = useMemo(() => searchFilter(items, query), [items, query]);

  useEffect(() => {
    if (!open) return;
    setQuery('');
    setIndex(0);
    inputRef.current?.focus();
  }, [open]);
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.scrollIntoView?.({ block: 'nearest' });
  }, [index]);

  if (!open) return null;
  const pick = (i: number) => {
    const item = found[i];
    if (!item) return;
    const action = actions.get(item);
    if (action) action(); else select(item.sel);
    onClose();
  };
  return (
    <div className="overlay" data-testid="palette" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="palette" role="dialog" aria-label="Поиск по кодам">
        <input
          ref={inputRef} value={query} placeholder="OP30, T02, RQ-11, F002, M02, деталь NP-05…" aria-label="Код или название" data-testid="palette-input"
          onChange={(e) => { setQuery(e.target.value); setIndex(0); }}
          onKeyDown={(e) => {
            e.stopPropagation();
            if (e.key === 'Escape') onClose();
            if (e.key === 'ArrowDown') { e.preventDefault(); setIndex((i) => Math.min(i + 1, found.length - 1)); }
            if (e.key === 'ArrowUp') { e.preventDefault(); setIndex((i) => Math.max(i - 1, 0)); }
            if (e.key === 'Enter') { e.preventDefault(); pick(index); }
          }}
        />
        <ul ref={listRef} role="listbox">
          {found.map((item, i) => (
            <li key={`${item.group}-${item.code}-${i}`}>
              <button type="button" role="option" aria-selected={i === index} onMouseEnter={() => setIndex(i)} onClick={() => pick(i)}>
                <span className="c">{item.code}</span>
                <span className="lbl">{item.label}</span>
                <span className="dim">{item.group}</span>
              </button>
            </li>
          ))}
          {!found.length && <li className="empty">{eng || parts.length ? 'Ничего не найдено.' : 'Поиск работает после расчёта.'}</li>}
        </ul>
      </div>
    </div>
  );
}

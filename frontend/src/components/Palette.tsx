// Поиск по кодам (Ctrl+K): операция, переход, элемент, требование, станок, оснастка, правило, документ.
// Enter выбирает объект в окне; стрелки листают, Esc закрывает.

import { useEffect, useMemo, useRef, useState } from 'react';
import { searchFilter, searchItems } from '../eng';
import { uniqueDocs } from '../format';
import { useWorkspace } from './ctx';

export function Palette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { run, eng, select } = useWorkspace();
  const [query, setQuery] = useState('');
  const [index, setIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const items = useMemo(() => searchItems(eng, run ? uniqueDocs(run) : []), [eng, run]);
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
    select(item.sel);
    onClose();
  };
  return (
    <div className="overlay" data-testid="palette" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="palette" role="dialog" aria-label="Поиск по кодам">
        <input
          ref={inputRef} value={query} placeholder="OP30, T02, RQ-11, F002, M02…" aria-label="Код или название" data-testid="palette-input"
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
          {!found.length && <li className="empty">{eng ? 'Ничего не найдено.' : 'Поиск работает после расчёта.'}</li>}
        </ul>
      </div>
    </div>
  );
}

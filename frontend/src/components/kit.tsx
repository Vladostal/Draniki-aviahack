// Примитивы инженерного интерфейса: код, число с источником, таблица свойств, секция, вкладки,
// разделитель панелей с запоминанием размера, полоса диапазона режима. Стили — styles/app.css.

import {
  useCallback, useEffect, useRef, useState, useSyncExternalStore, type CSSProperties, type KeyboardEvent,
  type PointerEvent as ReactPointerEvent, type ReactNode,
} from 'react';
import { quantityTitle, srcText, uniqueSources } from '../eng';
import { DASH, levelRu, num } from '../format';
import { Icon, type IconName } from '../icons';
import type { Sel } from '../selection';
import type { Quantity, SourceRef } from '../types';
import { useWorkspace } from './ctx';

/** Код объекта (OP10, T01, RQ-04): моноширинным. */
export function Code({ children }: { children: ReactNode }) {
  return <span className="c">{children}</span>;
}

/** Код-ссылка: щелчок выбирает объект в окне. */
export function Ref({ to, children, title }: { to: Sel; children: ReactNode; title?: string }) {
  const { select } = useWorkspace();
  return (
    <button type="button" className="link c" title={title} onClick={(e) => { e.stopPropagation(); select(to); }}>
      {children}
    </button>
  );
}

/** Список кодов-ссылок через пробел; пустой — тире. */
export function Refs({ ids, to }: { ids: readonly string[]; to: (id: string) => Sel }) {
  if (!ids.length) return <span className="dim">{DASH}</span>;
  return (
    <span className="chips">
      {ids.map((id) => <Ref key={id} to={to(id)}>{id}</Ref>)}
    </span>
  );
}

/** Число с источником: подсказка показывает правило получения и строки справочников. */
export function Val({ q, digits = 2, unit = false }: { q: Quantity | null | undefined; digits?: number; unit?: boolean }) {
  if (!q || q.value === null || q.value === undefined) return <span className="dim">{DASH}</span>;
  return (
    <span title={quantityTitle(q)}>
      {num(q.value, digits)}
      {unit && q.unit && <span className="u">{q.unit}</span>}
    </span>
  );
}

/** Отметка состояния: значок по смыслу (выполнено, внимание, отказ) и подпись словами. */
export function Mark({ tone, children }: { tone: 'ok' | 'warn' | 'bad' | 'off'; children?: ReactNode }) {
  const icon: IconName = tone === 'ok' ? 'okc' : tone === 'warn' ? 'alert' : 'ban';
  return (
    <span className={`mark ${tone}`}>
      <Icon name={icon} />{children}
    </span>
  );
}

/** Уровень риска: шкала из трёх делений (низкий, средний, высокий) и подпись словами. */
export function Level({ level, text = true }: { level: string | null | undefined; text?: boolean }) {
  if (!level || level === 'unknown') return <span className="dim">{text ? levelRu(level) || DASH : DASH}</span>;
  return (
    <span className={`lvl ${level}`} title={`Уровень риска: ${levelRu(level)}`}>
      <span className="lvl-bars" aria-hidden="true"><i /><i /><i /></span>
      {text && levelRu(level)}
    </span>
  );
}

/** Секция панели свойств. */
export function Section({ title, children, fold = false }: { title: string; children: ReactNode; fold?: boolean }) {
  // fold — справочная часть (источники, допущения, сведения о модели): свёрнута, пока её не открыли щелчком
  if (fold) {
    return (
      <details className="sec fold">
        <summary><h3>{title}</h3></summary>
        {children}
      </details>
    );
  }
  return (
    <section className="sec">
      <h3>{title}</h3>
      {children}
    </section>
  );
}

/** Строка свойств: подпись и значение; пустое значение (null, '', false) пропускается. */
export type PropRow = readonly [label: string, value: ReactNode];

/** Таблица свойств «подпись — значение». */
export function Props({ rows }: { rows: readonly PropRow[] }) {
  const shown = rows.filter(([, v]) => v !== null && v !== undefined && v !== '' && v !== false);
  if (!shown.length) return null;
  return (
    <dl className="props">
      {shown.map(([label, value]) => [<dt key={`${label}-t`}>{label}</dt>, <dd key={`${label}-d`}>{value}</dd>])}
    </dl>
  );
}

/** Источники: справочник · строка · столбец, без повторов. */
export function Sources({ list }: { list: readonly SourceRef[] }) {
  const unique = uniqueSources(list);
  if (!unique.length) return null;
  return (
    <ul className="src-list" data-testid="sources">
      {unique.map((s) => (
        <li key={srcText(s)} title={s.file}>
          <b>{s.table}</b>{s.row ? ` · ${s.row}` : ''}{s.column ? ` · ${s.column}` : ''}
        </li>
      ))}
    </ul>
  );
}

/** Полоса диапазона: [мин … макс] справочника, выбранное значение и предел станка. */
export function RangeBar({ min, max, value, limit }: { min: number; max: number; value: number | null; limit?: number | null }) {
  // Шкала от нуля до наибольшего из верха диапазона и предела станка: видно запас до предела
  const top = Math.max(max, value ?? 0, limit && limit < max * 3 ? limit : 0) * 1.05 || 1;
  const pos = (v: number): string => `${Math.min(100, Math.max(0, (v / top) * 100))}%`;
  return (
    <div className="range" role="img" aria-label={`Диапазон ${num(min, 3)}–${num(max, 3)}, выбрано ${num(value, 3)}`}>
      <div className="track" />
      <div className="band" style={{ left: pos(min), width: `calc(${pos(max)} - ${pos(min)})` }} />
      {limit != null && limit <= top && <div className="limit" style={{ left: pos(limit) }} title={`Предел станка ${num(limit, 3)}`} />}
      {value != null && <div className="mark" style={{ left: pos(value) }} />}
    </div>
  );
}

/** Вкладка панели. */
export interface TabItem<T extends string> {
  id: T;
  label: string;
  /** Значок перед названием. */
  icon?: IconName;
  /** Счётчик рядом с названием; tone красит его (вопросы, блокировки). */
  count?: number | string | null;
  tone?: 'bad' | 'warn';
  disabled?: boolean;
  /** Подсказка при наведении (имя файла у вкладки документа). */
  title?: string;
  /** Вкладку можно закрыть: крестик, щелчок колёсиком или Delete на вкладке. */
  onClose?: () => void;
}

/** Полоса вкладок: счётчики, закрываемые вкладки (крестик, средняя кнопка мыши, Delete) и инструменты справа. */
export function Tabs<T extends string>({ tabs, value, onChange, tools, label, testId }: {
  tabs: readonly TabItem<T>[]; value: T; onChange: (id: T) => void; tools?: ReactNode; label: string; testId?: string;
}) {
  // Выбранная вкладка прокручивается в видимую часть полосы (узкий док, выбор клавишей или из другой панели)
  const strip = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    strip.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  }, [value]);
  return (
    <div ref={strip} className="tabs" role="tablist" aria-label={label} data-testid={testId}>
      {tabs.map((t) => {
        const close = t.onClose;
        const tab = (
          <button
            key={t.id} type="button" role="tab" className="tab" aria-selected={t.id === value} disabled={t.disabled} title={t.title}
            data-testid={`tab-${t.id}`} onClick={() => onChange(t.id)}
            onAuxClick={close && ((e) => { if (e.button === 1) { e.preventDefault(); close(); } })}
            onKeyDown={close && ((e) => { if (e.key === 'Delete') close(); })}
          >
            {t.icon && <Icon name={t.icon} />}
            {t.label}
            {t.count != null && t.count !== 0 && <span className={`count${t.tone ? ` ${t.tone}` : ''}`}>{t.count}</span>}
          </button>
        );
        if (!close) return tab;
        // Закрываемая вкладка: крестик — отдельная кнопка рядом (кнопка внутри кнопки недопустима)
        return (
          <span key={t.id} className="tab-box">
            {tab}
            <button
              type="button" className="tab-x" data-testid={`tab-close-${t.id}`} onClick={close}
              aria-label={`Закрыть вкладку «${t.label}»`} title="Закрыть вкладку"
            >
              <Icon name="close" />
            </button>
          </span>
        );
      })}
      <span className="grow" />
      {tools && <div className="tools">{tools}</div>}
    </div>
  );
}

/* ---------- Разделы вкладки: на экране один, остальные — по переключателю ---------- */

// Какой раздел открыт в каждой вкладке: помнится, пока окно открыто, и может быть задан снаружи (setPart)
const partChosen = new Map<string, string>();
const partListeners = new Set<() => void>();

/** Открыть раздел вкладки: «docs» → «questions». Работает и до показа вкладки, и когда она уже на экране. */
export function setPart(tab: string, part: string): void {
  if (partChosen.get(tab) === part) return;
  partChosen.set(tab, part);
  partListeners.forEach((notify) => notify());
}

/** Открытый раздел вкладки и его смена; initial — раздел, пока пользователь не выбрал другой. */
export function usePart<T extends string>(tab: string, initial: T): [T, (part: T) => void] {
  const subscribe = useCallback((notify: () => void) => { partListeners.add(notify); return () => { partListeners.delete(notify); }; }, []);
  const value = useSyncExternalStore(subscribe, () => partChosen.get(tab) ?? initial);
  const set = useCallback((part: T) => setPart(tab, part), [tab]);
  return [value as T, set];
}

/** Раздел в переключателе: название и короткая отметка (число, итог проверок). */
export interface PartItem<T extends string> {
  id: T;
  label: string;
  note?: ReactNode;
  tone?: 'ok' | 'warn' | 'bad';
}

/**
 * Переключатель разделов вкладки. Сами разделы — <section data-on> внутри .cols.one: показан тот, у которого
 * data-on="true" (остальные скрывает CSS), поэтому раздел сохраняет прокрутку и введённые значения.
 */
export function PartSwitch<T extends string>({ items, value, onChange, label, children }: {
  items: readonly PartItem<T>[]; value: T; onChange: (id: T) => void; label: string; children?: ReactNode;
}) {
  return (
    <div className="parts-bar">
      <div className="seg" role="group" aria-label={label}>
        {items.map((item) => (
          <button key={item.id} type="button" aria-pressed={item.id === value} data-testid={`part-${item.id}`} onClick={() => onChange(item.id)}>
            {item.label}
            {item.note != null && item.note !== '' && <span className={`part-note${item.tone ? ` ${item.tone}` : ''}`}>{item.note}</span>}
          </button>
        ))}
      </div>
      {children}
    </div>
  );
}

/** Размер панели, который тянут разделителем: хранится в браузере. */
export function useSize(key: string, initial: number, min: number, max: number): [number, (next: number) => void] {
  const [size, setSize] = useState<number>(() => {
    try {
      const saved = Number(localStorage.getItem(key));
      if (Number.isFinite(saved) && saved >= min && saved <= max) return saved;
    } catch { /* хранилище недоступно */ }
    return initial;
  });
  const set = useCallback((next: number) => {
    const clamped = Math.round(Math.min(max, Math.max(min, next)));
    setSize(clamped);
    try { localStorage.setItem(key, String(clamped)); } catch { /* хранилище недоступно */ }
  }, [key, min, max]);
  return [size, set];
}

/**
 * Разделитель панелей. orientation — как у role="separator": vertical делит по горизонтали (тянется влево-вправо).
 * sign: +1 — размер растёт при движении вправо или вниз, −1 — наоборот (панель справа или снизу).
 */
export function Splitter({ orientation, size, onSize, sign = 1, label }: {
  orientation: 'vertical' | 'horizontal'; size: number; onSize: (next: number) => void; sign?: 1 | -1; label: string;
}) {
  const [drag, setDrag] = useState(false);
  const start = useRef({ at: 0, size: 0 });
  const axis = orientation === 'vertical' ? 'clientX' : 'clientY';

  useEffect(() => {
    if (!drag) return undefined;
    document.body.dataset.resizing = 'on';
    return () => { delete document.body.dataset.resizing; };
  }, [drag]);

  const onDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    start.current = { at: e[axis], size };
    e.currentTarget.setPointerCapture?.(e.pointerId);
    setDrag(true);
  };
  const onMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    // Масштаб окна (меню «Вид») задан zoom у <html>: сдвиг мыши делится на него, иначе панель обгоняет курсор
    const zoom = Number(document.documentElement.style.zoom) || 1;
    if (drag) onSize(start.current.size + (sign * (e[axis] - start.current.at)) / zoom);
  };
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? 48 : 16;
    const plus = orientation === 'vertical' ? 'ArrowRight' : 'ArrowDown';
    const minus = orientation === 'vertical' ? 'ArrowLeft' : 'ArrowUp';
    if (e.key === plus) { e.preventDefault(); onSize(size + sign * step); }
    if (e.key === minus) { e.preventDefault(); onSize(size - sign * step); }
  };
  return (
    <div
      className="split" role="separator" aria-orientation={orientation} aria-label={label} aria-valuenow={size} tabIndex={0}
      data-drag={drag ? 'on' : 'off'} onPointerDown={onDown} onPointerMove={onMove}
      onPointerUp={() => setDrag(false)} onPointerCancel={() => setDrag(false)} onKeyDown={onKey}
    />
  );
}

/** CSS-переменные в style. */
export const vars = (v: Record<`--${string}`, string | number>): CSSProperties => v as CSSProperties;

/** Признаки строки таблицы: выбрана, связана с выбранным объектом. */
export function rowState(selected: boolean, related: boolean): { 'aria-selected': boolean; className: string } {
  return { 'aria-selected': selected, className: `pick${related && !selected ? ' rel' : ''}` };
}

/**
 * Обрезанный многоточием текст без своей подсказки получает её при наведении: полный текст виден всегда —
 * в ячейке таблицы, строке дерева, шапке. Подсказку, поставленную здесь, окно само обновляет и снимает.
 */
export function useAutoTitle(): void {
  useEffect(() => {
    const onOver = (e: MouseEvent) => {
      let el = e.target instanceof HTMLElement ? e.target : null;
      for (let depth = 0; el && depth < 3; depth += 1, el = el.parentElement) {
        const own = el.dataset.autoTitle !== undefined;
        if ((el.title && !own) || (!own && el.closest('[title]'))) return;
        const cut = el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).textOverflow === 'ellipsis';
        if (cut) {
          el.title = (el.textContent ?? '').trim();
          el.dataset.autoTitle = '';
          return;
        }
        if (own) { el.removeAttribute('title'); delete el.dataset.autoTitle; }
      }
    };
    document.addEventListener('mouseover', onOver);
    return () => document.removeEventListener('mouseover', onOver);
  }, []);
}

/** Прокручивает выбранную строку панели в видимую область, когда выбор пришёл из другой панели. */
export function useReveal<T extends HTMLElement>(key: string): React.RefObject<T | null> {
  const ref = useRef<T | null>(null);
  useEffect(() => {
    const el = ref.current?.querySelector<HTMLElement>('[aria-selected="true"]');
    el?.scrollIntoView?.({ block: 'nearest' });
  }, [key]);
  return ref;
}

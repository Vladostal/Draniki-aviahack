// Мелкие общие элементы: подпись «было → стало» со стрелкой, риск со степенью, цвет статуса в тексте,
// изменение условий по-русски и строка отдельных коротких фактов (Facts) вместо склейки через «,», «;», «—».
// Стили — в styles/global.css (.ico-in, .tx-*, .facts). Пилюль-статусов нет: статус и контекст
// пишутся словами или видны по состоянию объекта.

import { Fragment, type CSSProperties, type ReactNode } from 'react';
import { arrowParts, moment, num, riskParts, ruText, textLines, type PillTone } from '../format';
import { Icon } from '../icons';

/** Пользовательские свойства CSS (--i, --w …) для атрибута style. */
export type CssVars = Record<`--${string}`, string | number>;

/** style с пользовательскими свойствами CSS: React-тип CSSProperties их не знает. */
export const cssVars = (vars: CssVars): CSSProperties => vars as CSSProperties;

/**
 * Раскладка строки фактов: элементы с зазором, перенос целыми элементами. Задана здесь, чтобы строка
 * не склеивалась в «M02 выключенданные образца», даже если в CSS нет правила .facts.
 */
const FACTS_STYLE: CSSProperties = { display: 'flex', flexWrap: 'wrap', alignItems: 'baseline', columnGap: '1.1em', rowGap: '0.25em' };

export interface FactsProps {
  /** Короткие элементы строки; пустые (false, null, '') пропускаются. */
  items: readonly ReactNode[];
  className?: string;
  id?: string;
  testId?: string;
  /** Тег обёртки: p — отдельная строка блока, span — внутри строки. */
  as?: 'p' | 'span' | 'div';
  /** Живая область для экранного диктора (aria-live="polite"). */
  live?: boolean;
}

/** Строка фактов: «8 операций», «3 рабочих места», «Партия 50 шт» — отдельными элементами, без знаков-разделителей. */
export function Facts({ items, className, id, testId, as = 'p', live = false }: FactsProps) {
  const shown = items.filter((x) => x !== null && x !== undefined && x !== false && x !== '');
  // Пустая строка фактов не рисуется: у пустого <p> остались бы отступы
  if (!shown.length) return null;
  const Tag = as;
  return (
    <Tag className={className ? `facts ${className}` : 'facts'} id={id} data-testid={testId} style={FACTS_STYLE}
      aria-live={live ? 'polite' : undefined}
    >
      {shown.map((x, i) => <span className="fact" key={i}>{x}</span>)}
    </Tag>
  );
}

/** Текст бэкенда отдельными строками (format.textLines): каждая — свой абзац с классом className. */
export function Lines({ text, className }: { text: string | null | undefined; className?: string }) {
  return <>{textLines(text).map((line, i) => <p className={className} key={i}>{line}</p>)}</>;
}

/** Класс цвета слова-статуса в тексте (tx-ok, tx-bad, tx-warn, tx-sage); обычный текст — ''. */
export function toneClass(tone: PillTone): string {
  return tone === 'ok' || tone === 'bad' || tone === 'warn' || tone === 'sage' ? `tx-${tone}` : '';
}

/** Текст бэкенда (ruText), стрелки «→» заменены иконкой Lucide. */
export function ArrowText({ text }: { text: string | null | undefined }) {
  const parts = arrowParts(text);
  return (
    <>
      {parts.map((part, i) => (
        <Fragment key={i}>
          {i > 0 && <> <Icon name="arrow" className="ico-in" /> </>}
          {part}
        </Fragment>
      ))}
    </>
  );
}

/** Риск: меньше 0,001 — мантисса и степень десяти в <sup> («3,0 × 10⁻⁷»). */
export function Risk({ value }: { value: number | null | undefined }) {
  const { mantissa, exponent } = riskParts(value);
  if (exponent === null) return <>{mantissa}</>;
  return <>{mantissa}&thinsp;×&thinsp;10<sup>{exponent}</sup></>;
}

const YES = new Set(['yes', 'да', 'true', '1']);

/**
 * Изменение условия коротко по-русски: «A05_01 M02.available: «yes» → «no»» → «M02 выключен»,
 * «Задание.batch_size: «24 шт.» → «50 шт.»» → «партия 50 шт», «A06_01: строка T05 удалена» → «оснастка T05 удалена».
 * Незнакомая запись — как есть (ruText).
 */
export function changeRu(text: string): string {
  const machine = /^A05_01 (\S+)\.available: «([^»]*)» → «([^»]*)»$/.exec(text);
  if (machine) return `${machine[1]} ${YES.has(machine[3].toLowerCase()) ? 'включён' : 'выключен'}`;
  const order = /^Задание\.(\w+): «[^»]*» → «([^»]*)»$/.exec(text);
  if (order) {
    const [, field, value] = order;
    // Бэкенд пишет партию как «50 шт.»: число без точки сокращения
    const n = /^(\d+)\s*(?:шт\.?)?$/.exec(value)?.[1];
    if (field === 'batch_size') return `партия ${n ? `${num(Number(n), 0)} шт` : value}`;
    if (field === 'as_of') return `прогноз на ${/^\d{4}-/.test(value) ? moment(value) : value}`;
    return `${field} ${ruText(value)}`;
  }
  // Удалённая строка справочника — словом, что удалено; незнакомый справочник — кодом таблицы
  const dropped = /^(\S+): строка (\S+) удалена$/.exec(text);
  if (dropped) {
    const [, table, row] = dropped;
    if (table === 'A05_01') return `станок ${row} удалён`;
    if (table === 'A06_01') return `оснастка ${row} удалена`;
    return `удалена строка ${table}.${row}`;
  }
  return ruText(text);
}

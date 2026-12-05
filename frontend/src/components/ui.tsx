// Мелкие общие элементы: подпись «было → стало» со стрелкой, риск со степенью,
// цвет статуса в тексте и изменение условий по-русски. Стили — в styles/global.css (.ico-in, .tx-*).
// Пилюль-статусов нет: статус и контекст пишутся словами в строке или видны по состоянию объекта.

import { Fragment, type CSSProperties } from 'react';
import { arrowParts, moment, riskParts, ruText, type PillTone } from '../format';
import { Icon } from '../icons';

/** Пользовательские свойства CSS (--i, --w …) для атрибута style. */
export type CssVars = Record<`--${string}`, string | number>;

/** style с пользовательскими свойствами CSS: React-тип CSSProperties их не знает. */
export const cssVars = (vars: CssVars): CSSProperties => vars as CSSProperties;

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
    if (field === 'batch_size') return `партия ${n ? `${n} шт` : value}`;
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

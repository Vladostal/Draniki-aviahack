// «Что изменилось» на образце перезапуска (M02 выключен) и на diff с блокировкой (партия 50, удалена строка T05):
// крупные числа только ненулевые, перенос M02 → M01 без повтора причины, карты без повторов, сырых кодов нет.

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import rerunJson from '../mock/mock-rerun.json';
import type { Diff, RunSummary } from '../types';
import { DiffView } from './DiffView';

const diff = (rerunJson as unknown as RunSummary).diff as Diff;

/** Тексты отдельных элементов строки фактов (ui.Facts), пробелы нормализованы. */
const facts = (el: Element | null | undefined) => [...(el?.querySelectorAll(':scope > .fact') ?? [])]
  .map((f) => f.textContent?.replace(/\s+/g, ' ').trim());

/** Diff перезапуска с блокировкой: сокращённая копия реального прогона (партия 50, удалена строка A06_01.T05). */
const blockedDiff: Diff = {
  before: '/runs/20261205T071914-bd57cf7e',
  after: '/runs/20261205T071918-86712015',
  changes: ['Задание.batch_size: «24 шт.» → «50 шт.»', 'A06_01: строка T05 удалена'],
  status: { before: 'complete', after: 'blocked' },
  added: [{ key: 'unsupported:F005', seq: '060', op_code: null, machine_id: null, status: 'blocked' }],
  removed: [
    { key: 'OP50', seq: '060', op_code: 'OP50', machine_id: 'M02', status: 'planned' },
    { key: 'OP60', seq: '070', op_code: 'OP60', machine_id: 'M02', status: 'planned' },
  ],
  changed: [
    { key: 'OP10', seq: '010', op_code: 'OP10', name: 'Подготовка', changes: { t_batch: { before: 91.6, after: 180 } },
      risk: { before: 'M02 1.3e-07 (low)', after: 'M02 1.3e-07 (low)' }, reason: null },
  ],
  // Сервер (full_batch_minutes): у прогона с заблокированной операцией времени партии нет
  total_minutes: { before: 545.6, after: null },
  blocked: [{
    seq: '060', op_code: null, name: 'Элемент H04 (сквозное отверстие, +Z/-Z): нет строки справочника',
    reason_code: 'RESOURCE_MISSING', features: ['F005'],
  }],
  process_cards: [
    { key: 'OP10', card_before: 'ОК-010', card_after: 'ОК-010',
      fields: [{ field: 'P10A требование и контроль', before: 'ОК-ТК-100 п.01', after: 'ОК-ТК-090 п.01' }] },
    { key: 'OP50', card_before: 'ОК-060', card_after: null, fields: [{ field: 'станок', before: 'M02', after: null }] },
    { key: 'OP75', card_before: 'ОК-080', card_after: 'ОК-070', fields: [] },
    { key: 'unsupported:F005', card_before: null, card_after: 'ОК-060', fields: [{ field: 'статус', before: null, after: 'blocked' }] },
  ],
  questions: {
    added: [{
      qid: 'A3-unsupported:F005',
      text: '[blocker] 060 Элемент H04: нет строки справочника. Причина: в A06_01 нет оснастки T05; Ø10 [10; 10.015].',
    }],
    removed: [],
  },
  forecast: [],
  docs: {
    added: ['ОК-060_ЗАБЛОКИРОВАНО.docx', 'ОК-070_OP75.docx'],
    removed: ['ОК-060_OP50.docx', 'ОК-080_OP75.docx'],
  },
};

describe('DiffView', () => {
  afterEach(cleanup);

  it('показывает числа и перенос операций со станка на станок', () => {
    const { container } = render(<DiffView diff={diff} title="Что изменилось" before={null} after={null} />);
    expect(container.querySelector('h2')?.textContent).toBe('Что изменилось');
    expect(facts(container.querySelector('.diff-line'))).toEqual(['M02 выключен']);
    expect(screen.getByTestId('diff-moved').querySelector('.metric-n')?.textContent).toBe('8');
    expect(screen.getByTestId('diff-moved').textContent).toContain('операций сменили станок');
    expect(screen.getByTestId('diff-minutes').querySelector('.metric-n')?.textContent).toBe('±0');
    expect([...screen.getByTestId('diff-minutes').querySelectorAll('.metric-l')].map((p) => p.textContent?.replace(/\s+/g, ' ').trim()))
      .toEqual(['мин на партию', '545,6 545,6']);
    // Вопросы не менялись — крупного «+0/−0» нет
    expect(screen.queryByTestId('diff-questions')).toBeNull();
    const move = container.querySelector('.move:not(.blocked)') as HTMLElement;
    expect(move.querySelector('.old')?.textContent).toBe('M02');
    expect(move.querySelector('.new')?.textContent).toBe('M01');
    // Операции переноса — отдельными элементами, без запятых
    expect(facts(move.querySelector('.move-ops'))).toEqual(['OP10', 'OP20', 'OP25', 'OP30', 'OP40', 'OP50', 'OP60', 'OP75']);
    // Причина повторяет «M02 выключен» — не показана; риск по-русски, без «e-07», «low» и сырого поля
    expect(facts(move.querySelector('.move-why'))).toEqual(['Риск 1,3 × 10⁻⁷ (низкий) 3,0 × 10⁻⁷ (низкий)']);
    expect(container.textContent).not.toMatch(/e-0|low|available = no/);
    const rows = [...container.querySelectorAll('.diff-list .facts')].map((r) => facts(r));
    expect(rows).toEqual([
      ['Изменены', 'ОК-010', 'ОК-020', 'ОК-030', 'ОК-040', 'ОК-050', 'ОК-060', 'ОК-070', 'ОК-080'],
      ['Поля', 'рабочее место', 'риск', 'станок'],
    ]);
    // Ни в одной строке нет склейки через «;» и « — »
    expect(container.textContent).not.toMatch(/;| – |·/);
    expect(container.querySelector('.pill-s, .chip-op')).toBeNull();
    expect(screen.queryByTestId('diff-blocked')).toBeNull();
  });

  it('при сравнении показывает пару прогонов, при пустом diff — «не изменились»', () => {
    const empty: Diff = {
      ...diff, changes: [], changed: [], blocked: [], added: [], removed: [], process_cards: [], forecast: [],
      questions: { added: [], removed: [] }, docs: { added: [], removed: [] },
      total_minutes: { before: 10, after: 10 }, status: { before: 'complete', after: 'complete' },
    };
    const { container } = render(<DiffView diff={empty} title="Сравнение" before="05.12 08:08:06" after="05.12 08:15:39" />);
    expect(facts(container.querySelector('.diff-line'))).toEqual(['05.12 08:08:06 05.12 08:15:39']);
    expect(container.querySelector('.diff-empty')?.textContent).toBe('Маршрут и карты не изменились');
    expect(screen.queryByTestId('diff-moved')).toBeNull();
  });

  it('блокировка: причина словами, без повторов карт и операций, документы ссылками', () => {
    const { container } = render(<DiffView diff={blockedDiff} title="Что изменилось" before={null} after={null} />);
    const text = (sel: string) => container.querySelector(sel)?.textContent?.replace(/\s+/g, ' ');
    // Статус — одним словом нового состояния, без «Статус: готово → …»
    expect(text('.diff-head .diff-status')).toBe('Есть блокировки');
    expect(container.querySelector('.diff-head .diff-status')?.className).toContain('tx-bad');
    expect(facts(container.querySelector('.diff-line'))).toEqual(['Партия 50 шт', 'Оснастка T05 удалена', 'Есть блокировки']);
    expect(screen.getByTestId('diff-blocked').textContent).toContain('заблокирована');
    // Имя позиции от A3 разрезано: заголовок «Элемент H04» и причина отдельной строкой
    expect([...screen.getByTestId('diff-blocked').querySelectorAll('.move-why')].map((p) => p.textContent))
      .toEqual(['Элемент H04', 'Нет строки справочника']);
    expect(container.textContent).not.toMatch(/RESOURCE_MISSING|\[blocker\]|\.docx|10\.015/);
    // Нулевые числа скрыты: переносов нет; время, карты и вопросы есть
    expect(screen.queryByTestId('diff-moved')).toBeNull();
    // После блокировки партия не будет изготовлена: разницы во времени нет, «было → не определено»
    expect(screen.getByTestId('diff-minutes').querySelector('.metric-n')?.textContent).toBe('–');
    expect(screen.getByTestId('diff-minutes').textContent).toContain('545,6');
    expect(screen.getByTestId('diff-minutes').textContent).toContain('не определено');
    expect(screen.getByTestId('diff-cards').querySelector('.metric-n')?.textContent).toBe('2');
    expect(screen.getByTestId('diff-questions').querySelector('.metric-n')?.textContent).toBe('+1');
    const subs = [...container.querySelectorAll('.diff-sub')].map((p) => p.textContent);
    expect(subs).toEqual(['Операции', 'Карты', 'Вопросы технологу', 'Документы']);
    const rows = [...container.querySelectorAll('.diff-list .facts')].map((r) => facts(r));
    // Заблокированная позиция уже в карточке — в «Операциях» только удалённые; время по операциям не перечисляем
    expect(rows[0]).toEqual(['Удалены', 'OP50', 'OP60']);
    expect(rows[1]).toEqual(['Изменены', 'ОК-010']);
    expect(rows[2]).toEqual(['Поле', 'требование и контроль']);
    expect(rows[3]).toEqual(['Новый номер', 'ОК-080 ОК-070']);
    // Вопрос: суть отдельными кусками, цвет по важности
    const q = container.querySelector('.diff-section:nth-of-type(3) .facts, .diff-list .facts.tx-bad') as HTMLElement;
    expect(q.className).toContain('tx-bad');
    expect(facts(q)).toEqual(['+ 060 Элемент H04', 'Нет строки справочника']);
    expect(container.textContent).not.toMatch(/;| – |·/);
    const links = [...screen.getByTestId('diff-docs').querySelectorAll('a')];
    expect(links.map((a) => a.textContent)).toEqual(['ОК-060 заблокирована', 'ОК-070 OP75']);
    expect(links[1].getAttribute('href')).toBe(`/runs/20261205T071918-86712015/out/${encodeURIComponent('ОК-070_OP75.docx')}`);
  });
});

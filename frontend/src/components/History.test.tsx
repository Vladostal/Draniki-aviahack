// История: выбор двух прогонов кружками, сравнение по возрастанию id, открытие прогона.

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { RunListItem } from '../types';
import { History } from './History';
import { changeRu } from './ui';

const runs: RunListItem[] = [
  { id: '20261205T051539-c926cb50', created: null, part: 'NP-03', status: 'complete', base: '20261205T050806-15e7e79c',
    changes: ['A05_01 M02.available: «yes» → «no»'], duration_s: 4.21 },
  { id: '20261205T050806-15e7e79c', created: null, part: 'NP-03', status: 'complete', base: null, changes: [], duration_s: 12.5 },
  { id: '20261205T040000-00000000', created: null, part: 'NP-03', status: 'complete', base: null, changes: [], duration_s: null },
];

/** Перезапуск с блокировками и прогон другой детали. */
const blockedRun: RunListItem = {
  id: '20261205T060000-aaaaaaaa', created: null, part: 'NP-03', status: 'blocked', base: '20261205T050806-15e7e79c',
  changes: ['Задание.batch_size: «24» → «50»'], duration_s: 0.24,
};
const otherPart: RunListItem = {
  id: '20261205T030000-bbbbbbbb', created: null, part: 'NP-01', status: 'complete', base: null, changes: [], duration_s: 1.09,
};

const pick = (id: string) => screen.getByTestId(`history-${id}`).querySelector('.h-pick') as HTMLButtonElement;
const compareButton = () => screen.getByTestId('compare-button') as HTMLButtonElement;

describe('History', () => {
  afterEach(cleanup);

  it('строки: время по Москве, изменения словами, длительность с запятой, текущий открыт', () => {
    render(<History runs={runs} currentId={runs[0].id} busy={false} onOpen={() => {}} onCompare={() => {}} />);
    const row = screen.getByTestId(`history-${runs[0].id}`);
    expect(row.className).toContain('current');
    expect(row.querySelector('.h-time')?.textContent).toBe('05.12 08:15:39');
    expect(row.querySelector('.h-ch')?.textContent).toBe('M02 выключен');
    // Перезапуск подписан временем базового прогона (тот же день — только часы)
    expect(row.querySelector('.h-from')?.textContent).toBe('Из прогона 08:08:06');
    expect(row.querySelector('.h-flag')).toBeNull();
    expect(row.querySelector('.h-part')?.textContent).toBe('NP-03');
    expect(row.querySelector('.h-dur')?.textContent).toBe('4,21 с');
    expect((row.querySelector('.h-open') as HTMLButtonElement).disabled).toBe(true);
    expect(row.querySelector('.h-open')?.textContent).toBe('Открыт');
    expect(screen.getByTestId(`history-${runs[1].id}`).querySelector('.h-what')?.textContent).toBe('Базовый прогон');
    expect(screen.getByTestId(`history-${runs[1].id}`).querySelector('.h-from')).toBeNull();
    expect(screen.getByTestId(`history-${runs[2].id}`).querySelector('.h-dur')?.textContent).toBe('—');
  });

  it('у прогона с блокировками — «Есть блокировки» отдельным элементом', () => {
    render(<History runs={[blockedRun, ...runs]} currentId={null} busy={false} onOpen={() => {}} onCompare={() => {}} />);
    const row = screen.getByTestId(`history-${blockedRun.id}`);
    expect(row.querySelector('.h-flag')?.textContent).toBe('Есть блокировки');
    expect(row.querySelector('.h-flag')?.className).toContain('tx-bad');
  });

  it('прогоны разных деталей не сравниваются', () => {
    const onCompare = vi.fn();
    render(<History runs={[...runs, otherPart]} currentId={null} busy={false} onOpen={() => {}} onCompare={onCompare} />);
    fireEvent.click(pick(runs[0].id));
    fireEvent.click(pick(otherPart.id));
    expect(compareButton().disabled).toBe(true);
    expect(compareButton().title).toBe('Прогоны разных деталей');
    fireEvent.click(compareButton());
    expect(onCompare).not.toHaveBeenCalled();
  });

  it('два выбранных сравниваются раньше → позже, номера по времени; третий вытесняет первый', () => {
    const onCompare = vi.fn();
    render(<History runs={runs} currentId={null} busy={false} onOpen={() => {}} onCompare={onCompare} />);
    expect(compareButton().disabled).toBe(true);
    fireEvent.click(pick(runs[0].id));
    fireEvent.click(pick(runs[1].id));
    // 1 — более ранний прогон («до»), независимо от порядка нажатий
    expect(pick(runs[1].id).textContent).toBe('1');
    expect(pick(runs[0].id).textContent).toBe('2');
    expect(compareButton().disabled).toBe(false);
    fireEvent.click(compareButton());
    expect(onCompare).toHaveBeenLastCalledWith(runs[1].id, runs[0].id);

    fireEvent.click(pick(runs[2].id));
    expect(pick(runs[0].id).getAttribute('aria-pressed')).toBe('false');
    expect(pick(runs[2].id).textContent).toBe('1');
    expect(pick(runs[1].id).textContent).toBe('2');
    fireEvent.click(pick(runs[2].id));
    expect(compareButton().disabled).toBe(true);
  });

  it('открытие прогона и блокировка во время расчёта', () => {
    const onOpen = vi.fn();
    const { rerender } = render(<History runs={runs} currentId={runs[0].id} busy={false} onOpen={onOpen} onCompare={() => {}} />);
    fireEvent.click(screen.getByTestId(`history-${runs[1].id}`).querySelector('.h-open') as HTMLButtonElement);
    expect(onOpen).toHaveBeenCalledWith(runs[1].id);
    rerender(<History runs={runs} currentId={runs[0].id} busy onOpen={onOpen} onCompare={() => {}} />);
    expect(pick(runs[1].id).disabled).toBe(true);
    expect((screen.getByTestId(`history-${runs[1].id}`).querySelector('.h-open') as HTMLButtonElement).disabled).toBe(true);
    expect(compareButton().disabled).toBe(true);
  });
});

describe('changeRu', () => {
  it('изменения условий коротко по-русски, незнакомое — как есть', () => {
    expect(changeRu('A05_01 M02.available: «yes» → «no»')).toBe('M02 выключен');
    expect(changeRu('A05_01 M02.available: «no» → «yes»')).toBe('M02 включён');
    expect(changeRu('Задание.batch_size: «24» → «30»')).toBe('партия 30 шт');
    expect(changeRu('Задание.as_of: «2026-11-28T09:00:00+03:00» → «2026-11-29T09:30:00+03:00»')).toBe('прогноз на 29.11.2026 09:30');
    expect(changeRu('Задание.batch_size: «24 шт.» → «50 шт.»')).toBe('партия 50 шт');
    expect(changeRu('A06_01: строка T05 удалена')).toBe('оснастка T05 удалена');
    expect(changeRu('A05_01: строка M02 удалена')).toBe('станок M02 удалён');
    expect(changeRu('A99: строка X удалена')).toBe('удалена строка A99.X');
    expect(changeRu('Телеметрия A08: новые показания x.csv')).toBe('Телеметрия A08: новые показания x.csv');
  });
});

// Раздел «Отказ станка»: пересчёт всех деталей без станка, детали под угрозой — сверху.

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Api } from '../../api';
import type { FleetItem, FleetState } from '../../types';
import { FleetPanel, details, sortItems } from './FleetPanel';

const item = (kit: string, verdict: FleetItem['verdict'], extra: Partial<FleetItem> = {}): FleetItem => ({
  kit, label: kit, part: kit, state: 'done', verdict, reason: '', base: `b-${kit}`, run: `r-${kit}`, ...extra,
});

const done: FleetState = {
  id: 'abcdef012345', machine: 'M02', state: 'done', started: '', finished: '',
  items: [
    item('NP-01', 'unaffected', { reason: 'Маршрут не использовал станок' }),
    item('NP-03', 'moved', { used_ops: ['010 Фрезерование'], moved: [{ op: '010 Фрезерование', from: 'M02', to: 'M01' }] }),
    item('NP-05', 'threat', { used_ops: ['020 Карман'], blocked: [{ op: '020 Карман', why: 'нет станка' }] }),
  ],
};

describe('FleetPanel: отказ станка по всем деталям', () => {
  afterEach(cleanup);

  it('детали под угрозой первыми; подробности — что заблокировано или куда перенесено', () => {
    expect(sortItems(done.items).map((i) => i.kit)).toEqual(['NP-05', 'NP-03', 'NP-01']);
    expect(details(done.items[1])).toBe('010 → M01');
    expect(details(done.items[2])).toBe('020 Карман');
  });

  it('запускает пересчёт выбранного станка, показывает итог и открывает пересчёт детали', async () => {
    const running: FleetState = { ...done, state: 'running', items: done.items.map((i) => ({ ...i, state: 'queued', verdict: null })) };
    const startFleet = vi.fn().mockResolvedValue(running);
    const getFleet = vi.fn().mockImplementation(async (id?: string) => (id ? done : null));
    const onOpenRun = vi.fn();
    render(<FleetPanel api={{ startFleet, getFleet } as unknown as Api} machines={['M01', 'M02']} initial="M02" onOpenRun={onOpenRun} />);
    fireEvent.click(screen.getByTestId('fleet-start'));
    await waitFor(() => expect(startFleet).toHaveBeenCalledWith('M02'));
    await waitFor(() => expect(screen.getByTestId('fleet-progress').textContent).toContain('под угрозой 1'), { timeout: 3000 });
    const threat = screen.getByTestId('fleet-row-NP-05');
    expect(threat.className).toBe('blocked');
    expect(threat.textContent).toContain('под угрозой');
    fireEvent.click(threat.querySelector('button')!);
    expect(onOpenRun).toHaveBeenCalledWith('r-NP-05');
  });
});

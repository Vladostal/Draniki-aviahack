// Вкладка «Варианты»: проверенные пересчётом решения блокировки и другие маршруты.

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Api } from '../../api';
import rerunJson from '../../mock/mock-rerun.json';
import type { RunSummary, UnblockOption } from '../../types';
import { OptionsTab, toRerun } from './OptionsTab';

const option = (extra: Partial<UnblockOption> = {}): UnblockOption => ({
  text: 'Вернуть станок M02 в работу', why: '', base: 'r1', change_texts: ['A05_01 M02.available: «no» → «yes»'],
  changes: [{ table: 'A05_01', key: 'M02', field: 'available', value: 'yes', op: 'set' }],
  verified: true, error: '', solves: true, unblocked: ['040 Карман'], still_blocked: [], new_blocked: [],
  readiness: 'ready', minutes_before: null, minutes_after: 545.6, ...extra,
});

describe('OptionsTab', () => {
  afterEach(cleanup);

  it('изменения предложения переводятся в тело пересчёта; добавление строки и пробел в значении — нет', () => {
    expect(toRerun(option())).toEqual({ base: 'r1', set: ['A05_01.M02.available=yes'], drop: [], as_of: null });
    expect(toRerun(option({ changes: [{ table: 'A06_01', key: 'T05', field: null, value: null, op: 'drop' }] }))?.drop).toEqual(['A06_01.T05']);
    expect(toRerun(option({ changes: [{ table: 'order', key: 'order', field: 'material', value: 'Сталь 45', op: 'set' }] }))).toBeNull();
    expect(toRerun(option({ changes: [{ table: 'A06_01', key: 'T09', field: null, value: null, op: 'add' }] }))).toBeNull();
  });

  it('заблокированный прогон: разбор запускается сам, решение применяется обычным пересчётом', async () => {
    const run = rerunJson as unknown as RunSummary;
    const blocked: RunSummary = { ...run, route: run.route && { ...run.route, ops: run.route.ops.map((o, i) => (i === 0 ? { ...o, status: 'blocked' } : o)) } };
    const done = { state: 'done', kind: 'unblock', run: run.id, result: { run: run.id, blocked: ['010'], options: [option()], actions: [] } };
    const getAnalysis = vi.fn().mockResolvedValueOnce({ state: 'none', kind: 'unblock', run: run.id }).mockResolvedValue(done);
    const startAnalysis = vi.fn().mockResolvedValue(done);
    const onRerun = vi.fn();
    render(<OptionsTab api={{ getAnalysis, startAnalysis } as unknown as Api} run={blocked} busy={false} onRerun={onRerun} />);
    await waitFor(() => expect(startAnalysis).toHaveBeenCalledWith(run.id, 'unblock'));
    fireEvent.click(await screen.findByTestId('unblock-apply-0'));
    expect(onRerun).toHaveBeenCalledWith({ base: 'r1', set: ['A05_01.M02.available=yes'], drop: [], as_of: null });
    expect(screen.getByTestId('unblock-option-0').textContent).toContain('снимает всё');
  });
});

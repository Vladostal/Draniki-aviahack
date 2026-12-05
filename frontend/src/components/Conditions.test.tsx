// Условия перезапуска: тумблер станка, валидация полей и тело POST /api/rerun на образце перезапуска.

import { useState } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import rerunJson from '../mock/mock-rerun.json';
import { pendingFromRun, type PendingChanges } from '../format';
import type { RerunRequest, RunSummary } from '../types';
import { Conditions } from './Conditions';

const run = rerunJson as unknown as RunSummary;

/** Обёртка с черновиком в состоянии, как в App. */
function Harness({ busy = false, onRerun }: { busy?: boolean; onRerun: (body: RerunRequest) => void }) {
  const [pending, setPending] = useState<PendingChanges>(() => pendingFromRun(run));
  return <Conditions run={run} pending={pending} onPendingChange={setPending} busy={busy} onRerun={onRerun} />;
}

const button = () => screen.getByTestId('rerun-button') as HTMLButtonElement;
const input = (id: string) => screen.getByTestId(id) as HTMLInputElement;

describe('Conditions', () => {
  afterEach(cleanup);

  it('показывает станки и значения прогона, без изменений кнопка выключена', () => {
    render(<Harness onRerun={() => {}} />);
    expect(screen.getByTestId('machine-toggle-M02').getAttribute('aria-pressed')).toBe('false');
    expect(screen.getByTestId('machine-toggle-M01').textContent).toContain('в работе');
    expect(screen.getByTestId('machine-toggle-M01').textContent).toContain('фрезерный центр');
    expect(input('batch-input').value).toBe('24');
    expect(input('asof-input').value).toBe('28.11.2026 09:00');
    expect(screen.getByTestId('pending-changes').textContent).toBe('Изменений пока нет');
    expect(button().disabled).toBe(true);
  });

  it('тумблер станка и поля дают тело перезапуска; повторное нажатие снимает изменение', () => {
    const onRerun = vi.fn();
    render(<Harness onRerun={onRerun} />);
    const m01 = screen.getByTestId('machine-toggle-M01');
    fireEvent.click(m01);
    expect(m01.getAttribute('aria-pressed')).toBe('false');
    expect(m01.dataset.changed).toBe('1');
    expect(screen.getByTestId('pending-changes').textContent).toBe('M01 выключен');
    fireEvent.click(m01);
    expect(m01.dataset.changed).toBe('0');
    expect(button().disabled).toBe(true);

    fireEvent.click(screen.getByTestId('machine-toggle-M02'));
    fireEvent.change(input('batch-input'), { target: { value: '30' } });
    fireEvent.change(input('asof-input'), { target: { value: '29.11.2026 9:30' } });
    fireEvent.change(input('drop-input'), { target: { value: 'A06_01.T05' } });
    expect(button().disabled).toBe(false);
    fireEvent.click(button());
    expect(onRerun).toHaveBeenCalledWith({
      base: run.id,
      set: ['A05_01.M02.available=yes', 'order.batch_size=30'],
      drop: ['A06_01.T05'],
      as_of: '2026-11-29T09:30:00+03:00',
    });
  });

  it('неверные поля помечены, ошибка показана, кнопка выключена', () => {
    render(<Harness onRerun={() => {}} />);
    fireEvent.change(input('asof-input'), { target: { value: '29.11.26' } });
    fireEvent.change(input('drop-input'), { target: { value: 'T05' } });
    expect(input('asof-input').getAttribute('aria-invalid')).toBe('true');
    expect(input('drop-input').getAttribute('aria-invalid')).toBe('true');
    expect(input('batch-input').hasAttribute('aria-invalid')).toBe(false);
    const err = document.getElementById('cond-error') as HTMLElement;
    expect(err.hidden).toBe(false);
    expect(err.textContent).toContain('ДД.ММ.ГГГГ ЧЧ:ММ');
    expect(button().disabled).toBe(true);
  });

  it('несуществующая дата или время по шаблону — ошибка, кнопка выключена', () => {
    render(<Harness onRerun={() => {}} />);
    for (const value of ['31.02.2026 09:00', '28.11.2026 25:00', '28.13.2026 09:00', '28.11.2026 09:60']) {
      fireEvent.change(input('asof-input'), { target: { value } });
      expect(input('asof-input').getAttribute('aria-invalid')).toBe('true');
      expect((document.getElementById('cond-error') as HTMLElement).textContent).toContain('Такой даты');
      expect(button().disabled).toBe(true);
    }
    fireEvent.change(input('asof-input'), { target: { value: '29.02.2028 23:59' } });
    expect(input('asof-input').hasAttribute('aria-invalid')).toBe(false);
    expect(button().disabled).toBe(false);
  });

  it('во время расчёта всё заблокировано', () => {
    render(<Harness busy onRerun={() => {}} />);
    expect((screen.getByTestId('machine-toggle-M01') as HTMLButtonElement).disabled).toBe(true);
    expect(input('batch-input').disabled).toBe(true);
    expect(button().disabled).toBe(true);
  });
});

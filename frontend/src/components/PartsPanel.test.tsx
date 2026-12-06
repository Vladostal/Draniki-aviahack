// Панель «Детали»: заказ с очередью и одиночные комплекты; щелчок открывает прогон или комплект, поиск отбирает детали.

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Kit, Order, OrderPart, RunListItem } from '../types';
import { orderProgress, PartsPanel } from './PartsPanel';

const kit = (id: string, part: string, uploaded = false): Kit => ({ id, label: id, path: `/data/${id}`, part, uploaded });
const part = (name: string, state: OrderPart['state'], extra: Partial<OrderPart> = {}): OrderPart => ({
  part: name, state, kit: null, path: null, job_id: null, run_id: null, error: null, elapsed_s: null, ...extra,
});
const run = (id: string, kitPath: string, status: RunListItem['status'] = 'complete'): RunListItem => ({
  id, created: null, part: null, status, base: null, changes: [], duration_s: 1, kit: kitPath,
});

const ORDER: Order = {
  id: 'a1b2c3d4e5f6', name: 'Заказ декабрь', created: '2026-12-06T10:00:00+03:00', state: 'running', skipped: ['лишнее.csv: не распознан'],
  parts: [
    part('NP-11', 'done', { kit: 'NP-11_1', run_id: 'r11' }),
    part('NP-12', 'running', { kit: 'NP-12_1' }),
    part('NP-13', 'queued', { kit: 'NP-13_1' }),
    part('NP-14', 'rejected', { error: 'Не хватает: Производственное задание' }),
  ],
};
const KITS = [kit('Команда_3', 'NP-03'), kit('Команда_1', 'NP-01'), kit('NP-11_1', 'NP-11', true), kit('NP-12_1', 'NP-12', true), kit('NP-13_1', 'NP-13', true)];
const RUNS = [run('r11', '/data/NP-11_1'), run('r3', '/data/Команда_3', 'blocked')];

function setup(orders: Order[] = [ORDER]) {
  const on = { kit: vi.fn(), run: vi.fn(), stop: vi.fn(), resume: vi.fn() };
  render(<PartsPanel kits={KITS} kitId="Команда_3" runId="r3" runs={RUNS} orders={orders} onKit={on.kit} onRun={on.run} onStop={on.stop} onResume={on.resume} />);
  return on;
}
const row = (id: string) => screen.getByTestId(`part-row-${id}`);

describe('PartsPanel', () => {
  afterEach(cleanup);

  it('заказ показывает ход очереди и состояние каждой детали; непринятая деталь — с причиной', () => {
    setup();
    expect(orderProgress(ORDER)).toEqual({ finished: 1, total: 3 });
    expect(screen.getByTestId(`order-${ORDER.id}`).textContent).toContain('1 из 3');
    expect(row(`${ORDER.id}:0`).textContent).toContain('готово');
    expect(row(`${ORDER.id}:1`).dataset.state).toBe('running');
    expect(row(`${ORDER.id}:2`).textContent).toContain('в очереди');
    expect((row(`${ORDER.id}:3`) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId('parts-panel').textContent).toContain('Не хватает: Производственное задание');
  });

  it('щелчок: посчитанная деталь открывает свой прогон, непосчитанная — комплект; комплекты заказа в «Комплектах» не повторяются', () => {
    const on = setup();
    fireEvent.click(row(`${ORDER.id}:0`));
    expect(on.run).toHaveBeenCalledWith('r11');
    fireEvent.click(row(`${ORDER.id}:2`));
    expect(on.kit).toHaveBeenCalledWith('NP-13_1');
    expect(screen.queryByTestId('part-row-NP-11_1')).toBeNull();
    // Одиночные комплекты — по алфавиту; открытый отмечен, статус его прогона — словами
    expect(row('Команда_3').getAttribute('aria-selected')).toBe('true');
    expect(row('Команда_3').textContent).not.toContain('готово');
    expect(row('Команда_1').textContent).toContain('не считалась');
    fireEvent.click(row('Команда_1'));
    expect(on.kit).toHaveBeenCalledWith('Команда_1');
  });

  it('непринятая деталь нажимается: открывает загрузку недостающих файлов', () => {
    const upload = vi.fn();
    render(<PartsPanel kits={KITS} kitId="Команда_3" runId="r3" runs={RUNS} orders={[ORDER]} onKit={vi.fn()} onRun={vi.fn()} onStop={vi.fn()} onResume={vi.fn()} onUpload={upload} />);
    const rejected = row(`${ORDER.id}:3`) as HTMLButtonElement;
    expect(rejected.disabled).toBe(false);
    fireEvent.click(rejected);
    fireEvent.click(screen.getByTestId(`part-fix-${ORDER.id}:3`));
    expect(upload).toHaveBeenCalledTimes(2);
  });

  it('крестик удаляет свою деталь, деталь заказа и заказ; выданные и считающиеся детали без крестика', () => {
    const del = { kit: vi.fn(), order: vi.fn(), part: vi.fn() };
    const done: Order = { ...ORDER, state: 'done', parts: ORDER.parts.map((p) => ({ ...p, state: p.state === 'rejected' ? 'rejected' : 'done' })) };
    render(
      <PartsPanel
        kits={[...KITS, kit('NP-20_1', 'NP-20', true)]} kitId="Команда_3" runId={null} runs={RUNS} orders={[ORDER, { ...done, id: 'ffffffffffff' }]}
        onKit={vi.fn()} onRun={vi.fn()} onStop={vi.fn()} onResume={vi.fn()} onDeleteKit={del.kit} onDeleteOrder={del.order} onDeletePart={del.part}
      />,
    );
    expect(screen.queryByTestId('kit-del-Команда_3')).toBeNull();
    fireEvent.click(screen.getByTestId('kit-del-NP-20_1'));
    expect(del.kit).toHaveBeenCalledWith(expect.objectContaining({ id: 'NP-20_1' }));
    // Идущий заказ: считающаяся и ждущая детали без крестика, непринятая — с крестиком; заказ целиком не удаляется
    expect(screen.queryByTestId(`part-del-${ORDER.id}:1`)).toBeNull();
    expect(screen.queryByTestId(`part-del-${ORDER.id}:2`)).toBeNull();
    expect(screen.queryByTestId(`order-del-${ORDER.id}`)).toBeNull();
    fireEvent.click(screen.getByTestId(`part-del-${ORDER.id}:3`));
    expect(del.part).toHaveBeenCalledWith(ORDER, 3);
    fireEvent.click(screen.getByTestId('order-del-ffffffffffff'));
    expect(del.order).toHaveBeenCalledWith(expect.objectContaining({ id: 'ffffffffffff' }));
  });

  it('«Рассчитать все»: у заказа — все его детали, у «Комплектов» — найденные детали одним заказом', () => {
    const run = { order: vi.fn(), kits: vi.fn() };
    const done: Order = { ...ORDER, id: 'ffffffffffff', state: 'done', parts: ORDER.parts.map((p) => ({ ...p, state: p.state === 'rejected' ? 'rejected' : 'done' })) };
    render(
      <PartsPanel
        kits={KITS} kitId="Команда_3" runId={null} runs={RUNS} orders={[ORDER, done]} onKit={vi.fn()} onRun={vi.fn()}
        onStop={vi.fn()} onResume={vi.fn()} onRunOrder={run.order} onRunKits={run.kits}
      />,
    );
    // Идущий заказ пересчитать нельзя — у него «Остановить»
    expect(screen.queryByTestId(`order-run-${ORDER.id}`)).toBeNull();
    fireEvent.click(screen.getByTestId('order-run-ffffffffffff'));
    expect(run.order).toHaveBeenCalledWith('ffffffffffff');
    fireEvent.click(screen.getByTestId('kits-run-all'));
    expect(run.kits).toHaveBeenCalledWith(['Команда_1', 'Команда_3']);
  });

  it('очередь останавливается и досчитывается кнопкой в строке заказа', () => {
    const on = setup();
    fireEvent.click(screen.getByTestId(`order-stop-${ORDER.id}`));
    expect(on.stop).toHaveBeenCalledWith(ORDER.id);
    cleanup();
    const stopped: Order = { ...ORDER, state: 'stopped', parts: ORDER.parts.map((p) => (p.state === 'queued' || p.state === 'running' ? { ...p, state: 'stopped' } : p)) };
    const again = setup([stopped]);
    fireEvent.click(screen.getByTestId(`order-resume-${ORDER.id}`));
    expect(again.resume).toHaveBeenCalledWith(ORDER.id);
  });

  it('поиск отбирает детали по обозначению во всех группах; Enter открывает первую найденную', () => {
    const on = setup();
    const find = screen.getByTestId('parts-find');
    fireEvent.change(find, { target: { value: 'np-1' } });
    expect(screen.queryByTestId('part-row-Команда_3')).toBeNull();
    expect(screen.queryByTestId('part-row-Команда_1')).toBeNull();
    expect(screen.getByTestId(`part-row-${ORDER.id}:1`)).toBeTruthy();
    fireEvent.keyDown(find, { key: 'Enter' });
    expect(on.run).toHaveBeenCalledWith('r11');
    fireEvent.change(find, { target: { value: 'нет такой' } });
    expect(screen.getByTestId('parts-panel').textContent).toContain('Деталей с таким обозначением нет.');
  });
});

// Вкладка «Изменения»: условия пересчёта и тело POST /api/rerun, diff перезапуска таблицами, история прогонов.

import { useState } from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import baseJson from '../../mock/mock-base.json';
import rerunJson from '../../mock/mock-rerun.json';
import { pendingFromRun, type PendingChanges } from '../../format';
import type { Sel } from '../../selection';
import type { IntakeRequest, RerunRequest, RunListItem, RunSummary } from '../../types';
import { WorkspaceContext, type Workspace } from '../ctx';
import { ChangesTab, type ShownDiff } from './ChangesTab';

const base = baseJson as unknown as RunSummary;
const rerun = rerunJson as unknown as RunSummary;

const listItem = (r: RunSummary): RunListItem => ({
  id: r.id, part: r.part, status: r.status, base: r.base, changes: r.changes, duration_s: r.duration_s,
} as unknown as RunListItem);
// Как /api/runs: по убыванию id
const runs: RunListItem[] = [listItem(rerun), listItem(base)];

const EMPTY: ReadonlySet<string> = new Set();
function workspace(select: (sel: Sel) => void): Workspace {
  return {
    run: rerun, eng: null, sel: { t: 'part' },
    focus: { fids: EMPTY, seqs: EMPTY, reqs: EMPTY, machines: EMPTY, tools: EMPTY }, select, openTab: () => {}, openView: () => {},
  };
}

interface HarnessProps {
  run?: RunSummary | null;
  busy?: boolean;
  shown?: ShownDiff | null;
  list?: RunListItem[];
  onRerun?: (body: RerunRequest) => void;
  onIntake?: (body: IntakeRequest) => void;
  onOpenRun?: (id: string) => void;
  onCompare?: (before: string, after: string) => void;
  select?: (sel: Sel) => void;
}

/** Обёртка с черновиком в состоянии, как в App. */
function Harness({
  run = rerun, busy = false, shown = null, list = runs, onRerun = () => {}, onIntake = () => {}, onOpenRun = () => {},
  onCompare = () => {}, select = () => {},
}: HarnessProps) {
  const [pending, setPending] = useState<PendingChanges>(() => (run ? pendingFromRun(run) : { machines: {}, batch: '', asOf: '', drop: '' }));
  return (
    <WorkspaceContext.Provider value={workspace(select)}>
      <ChangesTab
        run={run} runs={list} pending={pending} onPendingChange={setPending} busy={busy} onRerun={onRerun}
        onIntake={onIntake} shown={shown} onOpenRun={onOpenRun} onCompare={onCompare}
      />
    </WorkspaceContext.Provider>
  );
}

const button = () => screen.getByTestId('rerun-button') as HTMLButtonElement;
const input = (id: string) => screen.getByTestId(id) as HTMLInputElement;
const ownDiff: ShownDiff = { diff: rerun.diff!, title: 'Что изменилось', before: null, after: null, runId: rerun.id };

describe('ChangesTab: условия пересчёта', () => {
  afterEach(cleanup);

  it('показывает станки и значения прогона, без изменений кнопка выключена', () => {
    render(<Harness />);
    const machines = screen.getByTestId('machines');
    expect(within(machines).getAllByRole('row')).toHaveLength(1 + (rerun.machines || []).length);
    expect(input('machine-toggle-M01').checked).toBe(true);
    expect(input('machine-toggle-M02').checked).toBe(false);
    expect(machines.textContent).toContain('УЦ-Ф3-01');
    expect(input('batch-input').value).toBe('24');
    expect(input('asof-input').value).toBe('28.11.2026 09:00');
    expect(screen.getByTestId('pending-changes').textContent).toBe('Изменений нет');
    expect(button().disabled).toBe(true);
    expect(button().className).toContain('primary');
  });

  it('отметка станка и поля дают тело перезапуска; повторная отметка снимает изменение', () => {
    const onRerun = vi.fn();
    render(<Harness onRerun={onRerun} />);
    const m01 = input('machine-toggle-M01');
    fireEvent.click(m01);
    expect(m01.checked).toBe(false);
    expect(m01.closest('tr')!.dataset.changed).toBe('1');
    expect(screen.getByTestId('pending-changes').textContent).toBe('M01 выключен');
    fireEvent.click(m01);
    expect(m01.closest('tr')!.dataset.changed).toBe('0');
    expect(button().disabled).toBe(true);

    fireEvent.click(input('machine-toggle-M02'));
    fireEvent.change(input('batch-input'), { target: { value: '30' } });
    fireEvent.change(input('asof-input'), { target: { value: '29.11.2026 9:30' } });
    fireEvent.change(input('drop-input'), { target: { value: 'A06_01.T05' } });
    expect(button().disabled).toBe(false);
    fireEvent.click(button());
    expect(onRerun).toHaveBeenCalledWith({
      base: rerun.id,
      set: ['A05_01.M02.available=yes', 'order.batch_size=30'],
      drop: ['A06_01.T05'],
      as_of: '2026-11-29T09:30:00+03:00',
    });
  });

  it('неверный ввод помечает поле, показывает ошибку и блокирует пересчёт', () => {
    render(<Harness />);
    fireEvent.change(input('batch-input'), { target: { value: '0' } });
    expect(input('batch-input').getAttribute('aria-invalid')).toBe('true');
    expect(input('asof-input').getAttribute('aria-invalid')).toBeNull();
    expect(screen.getByRole('alert').textContent).not.toBe('');
    expect(button().disabled).toBe(true);
  });

  it('во время расчёта поля и кнопка заблокированы', () => {
    render(<Harness busy />);
    expect(input('machine-toggle-M01').disabled).toBe(true);
    expect(input('batch-input').disabled).toBe(true);
    expect(button().disabled).toBe(true);
  });

  it('без прогона условий нет, diff и история пустые', () => {
    render(<Harness run={null} list={[]} />);
    expect(screen.queryByTestId('rerun-button')).toBeNull();
    expect(screen.getByTestId('conditions').textContent).toContain('Сначала рассчитайте деталь');
    expect(screen.queryByTestId('diff-view')).toBeNull();
    expect(screen.queryByTestId('history')).toBeNull();
  });
});

describe('ChangesTab: что изменилось', () => {
  afterEach(cleanup);

  it('без diff подсказывает, что сделать', () => {
    render(<Harness />);
    expect(screen.queryByTestId('diff-view')).toBeNull();
    expect(screen.getByTestId('changes-tab').textContent).toContain('Измените условие в разделе «Условия пересчёта» и нажмите «Пересчитать»');
  });

  it('показывает условие, время партии и перенесённые операции с причиной и риском', () => {
    render(<Harness shown={ownDiff} />);
    const view = screen.getByTestId('diff-view');
    expect(view.textContent).toContain('M02 выключен');
    expect(screen.getByTestId('diff-minutes').textContent).toContain('545,6 → 545,6');
    expect(screen.getByTestId('diff-minutes').textContent).toContain('без изменений');
    const moved = screen.getByTestId('diff-moved');
    const rows = within(moved).getAllByRole('row');
    expect(rows).toHaveLength(1 + rerun.diff!.changed.length);
    expect(rows[1].textContent).toContain('010');
    expect(rows[1].textContent).toContain('Подготовка базовых плоскостей');
    expect(rows[1].textContent).toContain('M02 выключен');
    // Риск без кода станка: станок уже в столбцах «Было» и «Стало»
    expect(rows[1].lastElementChild!.textContent).not.toMatch(/M0\d/);
    expect(rows[1].lastElementChild!.textContent).toContain('→');
    expect(screen.getByTestId('diff-cards').textContent).toContain('станок');
    expect(screen.queryByTestId('diff-blocked')).toBeNull();
  });

  it('код операции и станка выбирают объект в окне', () => {
    const select = vi.fn();
    render(<Harness shown={ownDiff} select={select} />);
    const row = within(screen.getByTestId('diff-moved')).getAllByRole('row')[1];
    fireEvent.click(within(row).getByRole('button', { name: '010' }));
    expect(select).toHaveBeenLastCalledWith({ t: 'op', id: '010' });
    fireEvent.click(within(row).getByRole('button', { name: 'M01' }));
    expect(select).toHaveBeenLastCalledWith({ t: 'machine', id: 'M01' });
  });

  it('сравнение из истории: заголовок и пара прогонов', () => {
    render(<Harness shown={{ ...ownDiff, title: 'Сравнение', before: '05.12 08:54:20', after: '05.12 08:54:24' }} />);
    expect(screen.getByTestId('changes-tab').textContent).toContain('Сравнение');
    expect(screen.getByTestId('diff-view').textContent).toContain('05.12 08:54:20 → 05.12 08:54:24');
  });

  it('заблокированная операция, новый вопрос и добавленный документ', () => {
    const diff = {
      ...rerun.diff!,
      status: { before: 'complete', after: 'blocked' },
      total_minutes: { before: 545.6, after: null },
      changed: [],
      process_cards: [],
      blocked: [{ seq: '050', op_code: 'OP40', name: 'Обработка отверстий: нет допустимого станка', reason_code: null, features: ['F3'] }],
      questions: { added: [{ qid: 'A3-BLOCK', text: '[blocking] Операция 050 не выполнима' }], removed: [] },
      docs: { added: ['ОК-050_OP40_ЗАБЛОКИРОВАНО.docx'], removed: ['ОК-050_OP40.docx'] },
    } as unknown as ShownDiff['diff'];
    render(<Harness shown={{ diff, title: 'Что изменилось', before: null, after: null, runId: 'run 1' }} />);
    const blocked = screen.getByTestId('diff-blocked');
    expect(blocked.textContent).toContain('050');
    expect(blocked.textContent).toContain('Нет допустимого станка');
    expect(screen.getByTestId('diff-minutes').textContent).toContain('545,6 → не определено');
    expect(screen.getByTestId('diff-view').textContent).toContain('Статус');
    expect(screen.getByTestId('diff-questions').textContent).toContain('новый');
    const link = within(screen.getByTestId('diff-docs')).getByRole('link');
    expect(link.getAttribute('href')).toBe(`/runs/run%201/out/${encodeURIComponent('ОК-050_OP40_ЗАБЛОКИРОВАНО.docx')}`);
    expect(screen.getByTestId('diff-docs').textContent).toContain('удалён');
  });
});

describe('ChangesTab: история прогонов', () => {
  afterEach(cleanup);

  it('показывает прогоны, открытый отмечен', () => {
    render(<Harness />);
    const history = screen.getByTestId('history');
    expect(within(history).getAllByRole('row')).toHaveLength(1 + runs.length);
    expect(screen.getByTestId(`history-${rerun.id}`).getAttribute('aria-selected')).toBe('true');
    expect(screen.getByTestId(`history-${base.id}`).getAttribute('aria-selected')).toBe('false');
    expect(screen.getByTestId(`history-${rerun.id}`).textContent).toContain('M02 выключен');
    expect(screen.getByTestId(`history-${base.id}`).textContent).toContain('Базовый прогон');
    expect(screen.getByTestId(`history-${base.id}`).textContent).toContain('NP-03');
  });

  it('щелчок по строке открывает прогон, по открытому — ничего', () => {
    const onOpenRun = vi.fn();
    render(<Harness onOpenRun={onOpenRun} />);
    fireEvent.click(screen.getByTestId(`history-${rerun.id}`));
    expect(onOpenRun).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId(`history-${base.id}`));
    expect(onOpenRun).toHaveBeenCalledWith(base.id);
  });

  it('«Сравнить» отдаёт пару «раньше → позже» и не открывает прогон', () => {
    const onOpenRun = vi.fn();
    const onCompare = vi.fn();
    render(<Harness onOpenRun={onOpenRun} onCompare={onCompare} />);
    expect(screen.queryByTestId(`compare-${rerun.id}`)).toBeNull();
    fireEvent.click(screen.getByTestId(`compare-${base.id}`));
    expect(onCompare).toHaveBeenCalledWith(base.id, rerun.id);
    expect(onOpenRun).not.toHaveBeenCalled();
  });

  it('прогон другой детали не сравнивается; во время расчёта строки не открываются', () => {
    const other = { ...listItem(base), id: '20261204T101010-aaaaaaaa', part: 'NP-01' } as RunListItem;
    const onOpenRun = vi.fn();
    render(<Harness busy list={[...runs, other]} onOpenRun={onOpenRun} />);
    expect((screen.getByTestId(`compare-${other.id}`) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByTestId(`history-${base.id}`));
    expect(onOpenRun).not.toHaveBeenCalled();
  });
});

describe('ChangesTab: документ с изменением условий', () => {
  afterEach(cleanup);

  it('текст документа уходит в запрос; пустой текст и расчёт блокируют кнопку', () => {
    const onIntake = vi.fn();
    const { rerender } = render(<Harness onIntake={onIntake} />);
    const send = screen.getByTestId('intake-button') as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    fireEvent.change(screen.getByTestId('intake-text'), { target: { value: 'Станок M02 выведен в ремонт.' } });
    expect(send.disabled).toBe(false);
    fireEvent.click(send);
    expect(onIntake).toHaveBeenCalledWith({ base: rerun.id, text: 'Станок M02 выведен в ремонт.' });
    rerender(<Harness onIntake={onIntake} busy />);
    expect((screen.getByTestId('intake-button') as HTMLButtonElement).disabled).toBe(true);
  });

  it('показывает применённое с цитатой, отклонённое с причиной и ссылку на извещение', () => {
    const run: RunSummary = {
      ...rerun,
      intake: {
        document: 'записка.txt', sha256: 'ab', reader: 'правила',
        accepted: [{ what: 'A05_01 M02.available', old: 'yes', new: 'no', quote: 'Станок M02 выведен в ремонт.', source: 'правила' }],
        rejected: [{ what: 'A05_01 M01.max_spindle_rpm = «3000»', reason: 'числа 3000 нет в цитате', quote: 'Обороты M01 до 6000.', source: 'модель' }],
        unparsed: ['По станку M01 замечаний нет.'], issues: [], notice: 'intake/Извещение_об_изменении.docx',
      },
    };
    render(<Harness run={run} />);
    const accepted = within(screen.getByTestId('intake-accepted'));
    expect(accepted.getByText('A05_01 M02.available')).toBeTruthy();
    expect(accepted.getByText('Станок M02 выведен в ремонт.')).toBeTruthy();
    expect(within(screen.getByTestId('intake-rejected')).getByText('числа 3000 нет в цитате')).toBeTruthy();
    expect(within(screen.getByTestId('intake-unparsed')).getByText('По станку M01 замечаний нет.')).toBeTruthy();
    const link = within(screen.getByTestId('intake')).getByText('Извещение об изменении (.docx)') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toBe(`/runs/${rerun.id}/intake/${encodeURIComponent('Извещение_об_изменении.docx')}`);
  });
});

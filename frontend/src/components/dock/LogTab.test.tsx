// Вкладка «Журнал»: агенты готового прогона и идущего расчёта, проверки, события с возвратом A4 → A3.

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import baseJson from '../../mock/mock-base.json';
import replanJson from '../../mock/mock-replan.json';
import rerunJson from '../../mock/mock-rerun.json';
import type { Sel } from '../../selection';
import type { JobEvent, RunSummary } from '../../types';
import { WorkspaceContext, type Workspace } from '../ctx';
import { AGENT_ORDER, LogTab, agentLive } from './LogTab';
import { clock, eventRu, invariantRu } from './text';

const base = baseJson as unknown as RunSummary;
const rerun = rerunJson as unknown as RunSummary;
const replan = replanJson as unknown as RunSummary;

const EMPTY: ReadonlySet<string> = new Set();
function show(run: RunSummary | null, events: JobEvent[] = [], running = false, select: (sel: Sel) => void = () => {}) {
  const ws: Workspace = {
    run, eng: null, sel: { t: 'part' }, focus: { fids: EMPTY, seqs: EMPTY, reqs: EMPTY, machines: EMPTY, tools: EMPTY }, select,
    openTab: () => {}, openView: () => {},
  };
  return render(<WorkspaceContext.Provider value={ws}><LogTab run={run} events={events} running={running} /></WorkspaceContext.Provider>);
}

const ev = (agent: string, kind: string, extra: Partial<JobEvent> = {}, at = 0): JobEvent => ({
  ts: new Date(Date.UTC(2026, 11, 5, 5, 54, 20) + at * 1000).toISOString(), agent, kind, ...extra,
});

describe('тексты журнала', () => {
  it('время события — по Москве, неразборчивая метка — пусто', () => {
    expect(clock('2026-12-05T05:54:21.680004+00:00')).toBe('08:54:21');
    expect(clock('когда-то')).toBe('');
  });

  it('проверки и события названы по-русски, незнакомые — как есть', () => {
    expect(invariantRu('machine_eligible')).toBe('Станок допустим для операции');
    expect(invariantRu('new_check')).toBe('new check');
    expect(eventRu('replan')).toBe('возврат в маршрут');
    expect(eventRu('odd')).toBe('odd');
  });
});

describe('agentLive', () => {
  it('без событий все ждут; started → считает; результат → готово со сводкой и временем', () => {
    expect(Object.values(agentLive([])).every((a) => a.state === 'wait')).toBe(true);
    const live = agentLive([
      ev('A1', 'started'), ev('A2', 'started'),
      ev('A1', 'output', { summary: 'правил: 16', questions: 0 }, 1.5),
    ]);
    expect(live.A1).toMatchObject({ state: 'done', summary: 'правил: 16', questions: 0, seconds: 1.5 });
    expect(live.A2.state).toBe('run');
    expect(live.A3.state).toBe('wait');
  });

  it('возврат A4 → A3 ставит обоих в очередь, вторая итерация снова считает; failed → ошибка', () => {
    const events = [
      ev('A3', 'started', { iteration: 1 }), ev('A3', 'output', { summary: 'операций: 10' }),
      ev('A4', 'started', { iteration: 1 }), ev('A4', 'output', { summary: 'ОК: 8, отказов: 1' }),
      ev('A4', 'replan', { iteration: 1, refusals: [{ op: 'OP50', machine: 'M03', reason_code: 'HOLDER_NOT_FOR_MACHINE' }] }),
    ];
    expect(agentLive(events).A3.state).toBe('wait');
    expect(agentLive(events).A4.state).toBe('wait');
    const next = agentLive([...events, ev('A3', 'started', { iteration: 2 })]);
    expect(next.A3).toMatchObject({ state: 'run', iteration: 2 });
    const broken = agentLive([...events, ev('A3', 'failed', { message: 'нет станков' }), ev('A5', 'llm')]);
    expect(broken.A3).toMatchObject({ state: 'fail', summary: 'нет станков' });
    expect(broken.A5.state).toBe('wait');
  });
});

describe('LogTab', () => {
  afterEach(cleanup);

  it('готовый прогон: агенты по порядку с режимом, временем, сводкой и вопросами', () => {
    show(base);
    const rows = within(screen.getByTestId('log-agents')).getAllByRole('row').slice(1);
    expect(rows.map((r) => r.firstElementChild!.textContent)).toEqual([...AGENT_ORDER]);
    const a1 = screen.getByTestId('log-agent-A1');
    expect(a1.textContent).toContain('Нормативы');
    expect(a1.textContent).toContain('расчёт');
    expect(a1.textContent).toContain('0,75');
    expect(a1.textContent).toContain('правил: 16');
    expect(screen.getByTestId('log-agent-A4').lastElementChild!.textContent).toBe('2');
    expect(screen.getByTestId('log-agents').textContent).toContain('Режим');
  });

  it('перезапуск: режим «из базового прогона» виден', () => {
    show(rerun);
    expect(screen.getByTestId('log-agents').textContent).toContain('из базового прогона');
    expect(screen.getByTestId('log-agents').textContent).toContain('пересчёт');
  });

  it('проверки: название по-русски и результат словом с цветом', () => {
    show({ ...base, invariants: [...base.invariants, { check_id: 'documents_verified', ok: false, details: ['нет ОК-060'] }] });
    const ok = screen.getByTestId('log-check-machine_eligible');
    expect(ok.textContent).toContain('Станок допустим для операции');
    expect(ok.children[1].textContent).toBe('выполнена');
    expect(ok.children[1].className).toContain('ok');
    const bad = screen.getByTestId('log-check-documents_verified');
    expect(bad.children[1].textContent).toBe('нарушена');
    expect(bad.children[1].className).toContain('bad');
    expect(bad.textContent).toContain('нет ОК-060');
    expect(screen.getByTestId('log-tab').textContent).toContain('нарушено: 1');
  });

  it('события готового прогона: время, агент, событие по-русски и сводка', () => {
    show(base);
    const rows = within(screen.getByTestId('log-events')).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(base.events.length);
    expect(rows[0].textContent).toContain('08:54:21');
    expect(rows[0].textContent).toContain('A1 Нормативы');
    expect(rows[0].textContent).toContain('Начал расчёт');
    expect(rows[3].textContent).toContain('Результат готов');
    expect(rows[3].textContent).toContain('правил: 16');
    // Сводка A6 — по-русски: без e-нотации и английских уровней
    expect(rows[5].textContent).not.toMatch(/e-07|low/);
  });

  it('возврат A4 → A3 виден с отказом; операция и станок — ссылки', () => {
    const select = vi.fn();
    show(replan, [], false, select);
    const row = screen.getByTestId('log-events').querySelector('[data-kind="replan"]') as HTMLElement;
    expect(row.textContent).toContain('Возврат в маршрут');
    expect(row.children[2].className).toContain('warn');
    expect(row.textContent).toContain('на M03');
    expect(row.textContent).not.toContain('HOLDER_NOT_FOR_MACHINE');
    fireEvent.click(within(row).getByRole('button', { name: '060' }));
    expect(select).toHaveBeenLastCalledWith({ t: 'op', id: '060' });
    fireEvent.click(within(row).getByRole('button', { name: 'M03' }));
    expect(select).toHaveBeenLastCalledWith({ t: 'machine', id: 'M03' });
    expect(screen.getByTestId('log-events').textContent).toContain('Начал расчёт, итерация 2');
  });

  it('идёт расчёт: состояния агентов по событиям, проверок ещё нет', () => {
    const events = [
      ev('A1', 'started'), ev('A2', 'started'), ev('A6', 'started'),
      ev('A1', 'output', { summary: 'правил: 16', questions: 0 }, 1),
      ev('A2', 'failed', { message: 'STEP не читается' }, 2),
    ];
    // Открытый прежний прогон не подменяет состояния идущего расчёта
    show(base, events, true);
    expect(screen.getByTestId('log-agents').textContent).toContain('Состояние');
    expect(screen.getByTestId('log-agent-A1').dataset.state).toBe('done');
    expect(screen.getByTestId('log-agent-A1').textContent).toContain('готово');
    expect(screen.getByTestId('log-agent-A1').textContent).toContain('правил: 16');
    expect(screen.getByTestId('log-agent-A6').textContent).toContain('считает');
    expect(screen.getByTestId('log-agent-A2').textContent).toContain('ошибка');
    expect(screen.getByTestId('log-agent-A2').textContent).toContain('STEP не читается');
    expect(screen.getByTestId('log-agent-A3').textContent).toContain('ждёт');
    expect(screen.queryByTestId('log-checks')).toBeNull();
    expect(within(screen.getByTestId('log-events')).getAllByRole('row')).toHaveLength(1 + events.length + 1);
    expect(screen.getByTestId('log-event-4').children[2].className).toContain('bad');
  });

  it('без прогона и событий — пустые состояния', () => {
    show(null);
    expect(screen.queryByTestId('log-agents')).toBeNull();
    expect(screen.queryByTestId('log-events')).toBeNull();
    expect(screen.getByTestId('log-tab').textContent).toContain('Журнал появится после расчёта');
  });

  it('упавший расчёт без прогона: события и ошибка агента остаются на экране', () => {
    show(null, [ev('A1', 'started'), ev('runner', 'failed', { message: 'комплект неполный' }, 1)]);
    expect(screen.getByTestId('log-agent-A1').textContent).toContain('считает');
    expect(screen.getByTestId('log-event-1').textContent).toContain('Расчёт');
    expect(screen.getByTestId('log-event-1').textContent).toContain('комплект неполный');
  });
});

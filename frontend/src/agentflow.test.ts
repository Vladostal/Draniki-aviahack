// Тесты хода агентов: шаги по реальным журналам (база, перезапуск с кэшем, синтетический replan),
// такты показа, расписание повтора и проигрыватель с очередью на фальшивых таймерах.

import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  buildTimeline, factsRu, groupBeats, inputsOf, REPLAY_MS, replaySchedule, stepText, useAgentPlayback,
  type PlaybackOptions,
} from './agentflow';
import baseSample from './mock/mock-base.json';
import rerunSample from './mock/mock-rerun.json';
import replanSample from './mock/mock-replan.json';
import type { JobEvent, RunSummary } from './types';

const base = baseSample as unknown as RunSummary;
const rerun = rerunSample as unknown as RunSummary;
const replan = replanSample as unknown as RunSummary;

/** Событие с меткой «секунды от 10:00:00». */
const ev = (agent: string, kind: string, sec: number, extra: Partial<JobEvent> = {}): JobEvent => ({
  ts: new Date(Date.UTC(2026, 11, 5, 7, 0, 0) + sec * 1000).toISOString(), agent, kind, ...extra,
});

describe('buildTimeline', () => {
  it('базовый прогон: A1, A2, A6 параллельно, затем A3 → A4 → A5 со сводками', () => {
    const steps = buildTimeline(base.events);
    expect(steps.map((s) => s.agent)).toEqual(['A1', 'A2', 'A6', 'A3', 'A4', 'A5']);
    const [a1, a2, a6, a3, a4, a5] = steps;
    // Старт почти одновременно, интервалы перекрываются
    expect(Math.max(a1.startMs, a2.startMs, a6.startMs)).toBeLessThan(5);
    expect(a1.endMs! > a6.startMs && a2.endMs! > a6.startMs).toBe(true);
    expect(a6.endMs).toBeGreaterThan(a1.endMs!);
    expect(a3.startMs).toBeGreaterThanOrEqual(a6.endMs!);
    expect(a3.from).toEqual(['A1', 'A2', 'A6']);
    expect(a4.from).toEqual(['A3']);
    expect(a5.from[0]).toBe('A4');
    expect(a5.from).toEqual(expect.arrayContaining(['A1', 'A2', 'A3', 'A6']));
    expect(a1.from).toEqual([]);
    expect(steps.every((s) => s.kind === 'output' && s.endMs !== null)).toBe(true);
    expect(a1.summary).toMatch(/^правил: \d+$/);
    expect(a6.summary).toContain('M01');
    expect(a4.questions).toBeGreaterThan(0);
    expect(a3.iteration).toBe(1);
    expect(a5.endMs).toBeCloseTo(base.duration_s! * 1000, -2);
  });

  it('перезапуск: A2 и A6 из кэша, A1 пересчитан, сводки есть и у кэша', () => {
    const steps = buildTimeline(rerun.events);
    const by = (id: string) => steps.find((s) => s.agent === id)!;
    expect(by('A2').kind).toBe('cache_hit');
    expect(by('A6').kind).toBe('cache_hit');
    expect(by('A2').summary).toMatch(/элементов/);
    expect(by('A1').kind).toBe('recomputed');
    expect(by('A3').kind).toBe('output');
  });

  it('replan: A4 вернул OP50 на M03, A3 и A4 во второй итерации', () => {
    const steps = buildTimeline(replan.events);
    const a3 = steps.filter((s) => s.agent === 'A3');
    const a4 = steps.filter((s) => s.agent === 'A4');
    expect(a3.map((s) => s.iteration)).toEqual([1, 2]);
    expect(a4.map((s) => s.iteration)).toEqual([1, 2]);
    expect(a4[0].kind).toBe('replan');
    expect(a4[0].refusals).toEqual([{ op: 'OP50', machine: 'M03', reason_code: 'HOLDER_NOT_FOR_MACHINE' }]);
    expect(a4[0].summary).toContain('отказов: 1');
    expect(a4[1].kind).toBe('output');
    expect(a4[1].refusals).toEqual([]);
    expect(a3[1].from).toEqual(['A4']);
    expect(a3[1].startMs).toBeGreaterThanOrEqual(a4[0].endMs!);
    expect(a3[1].summary).toContain('итерация: 2');
    expect(new Set(steps.map((s) => s.key)).size).toBe(steps.length);
  });

  it('незавершённый шаг — running без конца; runner и llm шагов не дают', () => {
    const steps = buildTimeline([
      ev('A1', 'started', 0), ev('A2', 'started', 0), ev('A1', 'output', 1, { summary: 'правил: 3', questions: 2 }),
      ev('A1', 'llm', 1.1), ev('runner', 'failed', 1.5, { message: 'стоп' }),
    ]);
    expect(steps).toHaveLength(2);
    expect(steps[0]).toMatchObject({ kind: 'output', endMs: 1000, summary: 'правил: 3', questions: 2 });
    expect(steps[1]).toMatchObject({ agent: 'A2', kind: 'running', endMs: null });
  });

  it('replan_limit без started — мгновенный шаг A3 последней итерации', () => {
    const steps = buildTimeline([
      ev('A3', 'started', 0, { iteration: 5 }), ev('A3', 'output', 0.1),
      ev('A4', 'started', 0.2, { iteration: 5 }), ev('A4', 'output', 0.3),
      ev('A4', 'replan', 0.31, { iteration: 5, refusals: [{ op: 'OP30', machine: 'M01', reason_code: 'TOOL_REACH' }] }),
      ev('A3', 'replan_limit', 0.32, { file: '03_route.json', summary: 'операций: 4, заблокировано: 1, итерация: 5' }),
      ev('A4', 'failed', 0.4, { message: 'A4 упал' }),
    ]);
    const limit = steps.find((s) => s.kind === 'replan_limit')!;
    expect(limit).toMatchObject({ agent: 'A3', iteration: 5, startMs: 320, endMs: 320, from: ['A4'] });
    const failed = steps.find((s) => s.kind === 'failed')!;
    expect(failed).toMatchObject({ agent: 'A4', iteration: 5, message: 'A4 упал' });
  });

  it('входы агентов по схеме', () => {
    expect(inputsOf('A3', 1)).toEqual(['A1', 'A2', 'A6']);
    expect(inputsOf('A3', 3)).toEqual(['A4']);
    expect(inputsOf('A6', 1)).toEqual([]);
  });
});

describe('подписи шагов', () => {
  it('factsRu: десятичная запятая, степень надстрочно, уровни по-русски', () => {
    expect(factsRu('M01 3.0e-07 (low); M02 1.3e-07 (high)')).toBe('M01 3,0 × 10⁻⁷ (низкий); M02 1,3 × 10⁻⁷ (высокий)');
    expect(factsRu('операций: 10, заблокировано: 0, итерация: 1')).toBe('операций: 10, заблокировано: 0, итерация: 1');
    expect(factsRu('доля 0.25')).toBe('доля 0,25');
  });

  it('stepText: считает, кэш, возврат в A3', () => {
    const steps = buildTimeline(replan.events);
    expect(stepText(steps.find((s) => s.kind === 'replan')!)).toBe('вернул OP50 (M03) в A3');
    const cached = buildTimeline(rerun.events).find((s) => s.kind === 'cache_hit')!;
    expect(stepText(cached)).toMatch(/, из базового прогона$/);
    const [running] = buildTimeline([ev('A3', 'started', 0, { iteration: 2 })]);
    expect(stepText(running)).toBe('итерация 2');
  });
});

describe('такты и расписание повтора', () => {
  it('база: параллельный старт — один такт, остальные события по одному', () => {
    expect(groupBeats(base.events)).toEqual([3, 4, 5, 6, 7, 8, 9, 10, 11, 12]);
  });

  it('перезапуск: почти одновременное завершение A1/A2/A6 — один такт', () => {
    expect(groupBeats(rerun.events)).toEqual([3, 6, 7, 8, 9, 10, 11, 12]);
  });

  it('один агент дважды подряд не склеивается; llm едет в текущем такте', () => {
    const events = [
      ev('A4', 'output', 0), ev('A4', 'replan', 0.001, { iteration: 1 }), ev('A3', 'llm', 0.002),
      ev('A3', 'started', 0.003, { iteration: 2 }),
    ];
    expect(groupBeats(events)).toEqual([1, 3, 4]);
  });

  it('повтор занимает 6–9 с, такты монотонны, A3/A4/A5 не сливаются', () => {
    for (const run of [base, rerun, replan]) {
      const times = replaySchedule(run.events);
      expect(times[0]).toBe(0);
      expect(times.at(-1)).toBe(REPLAY_MS);
      expect(REPLAY_MS).toBeGreaterThanOrEqual(6000);
      expect(REPLAY_MS).toBeLessThanOrEqual(9000);
      for (let i = 1; i < times.length; i++) expect(times[i] - times[i - 1]).toBeGreaterThanOrEqual(250);
    }
    // Долгий A6 в базе заметно длиннее, чем шаг A3 → A4
    const t = replaySchedule(base.events);
    expect(t[3] - t[0]).toBeGreaterThan(t[5] - t[4]);
  });
});

describe('useAgentPlayback', () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  const play = (initial: PlaybackOptions) =>
    renderHook((props: PlaybackOptions) => useAgentPlayback(props), { initialProps: initial });
  const tick = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });

  it('живой режим: всё пришло разом — такты не чаще minStepMs, параллельный старт одним тактом', () => {
    const { result } = play({ events: base.events, live: true, minStepMs: 650 });
    expect(result.current.shown).toBe(0);
    tick(0);
    expect(result.current.shown).toBe(3);
    expect(result.current.steps.map((s) => s.kind)).toEqual(['running', 'running', 'running']);
    tick(649);
    expect(result.current.shown).toBe(3);
    tick(1);
    expect(result.current.shown).toBe(4);
    expect(result.current.steps[0].kind).toBe('output');
    tick(650 * 8);
    expect(result.current.shown).toBe(12);
    expect(result.current.pending).toBe(false);
    expect(result.current.atMs).toBeCloseTo(base.duration_s! * 1000, -2);
  });

  it('живой режим: редкие события показываются сразу, частые ждут в очереди', () => {
    const ev3 = base.events.slice(0, 3);
    const { result, rerender } = play({ events: ev3, live: true, minStepMs: 650 });
    tick(0);
    expect(result.current.shown).toBe(3);
    tick(2000);
    // Прошло больше minStepMs — новый такт без ожидания
    rerender({ events: base.events.slice(0, 4), live: true, minStepMs: 650 });
    tick(0);
    expect(result.current.shown).toBe(4);
    // Сразу ещё два такта: второй ждёт 650 мс после первого
    rerender({ events: base.events.slice(0, 6), live: true, minStepMs: 650 });
    tick(0);
    expect(result.current.shown).toBe(4);
    tick(650);
    expect(result.current.shown).toBe(5);
    tick(650);
    expect(result.current.shown).toBe(6);
  });

  it('конец расчёта (job.events → run.events) очередь не сбрасывает', () => {
    const { result, rerender } = play({ events: [...base.events], live: true, minStepMs: 650 });
    tick(0);
    tick(650);
    expect(result.current.shown).toBe(4);
    rerender({ events: base.events, live: false, minStepMs: 650 });
    expect(result.current.shown).toBe(4);
    tick(650);
    expect(result.current.shown).toBe(5);
  });

  it('прогон из истории — сразу целиком; новый живой расчёт — с пустой сцены', () => {
    const { result, rerender } = play({ events: rerun.events, live: false });
    expect(result.current.shown).toBe(rerun.events.length);
    expect(result.current.steps.find((s) => s.agent === 'A2')?.kind).toBe('cache_hit');
    rerender({ events: base.events, live: false });
    expect(result.current.shown).toBe(base.events.length);
    rerender({ events: [], live: true });
    expect(result.current.shown).toBe(0);
    rerender({ events: base.events.slice(0, 3), live: true });
    tick(0);
    expect(result.current.shown).toBe(3);
  });

  it('повтор: с пустой сцены по растянутому журналу, весь за REPLAY_MS, затем конечное состояние', () => {
    const { result } = play({ events: replan.events, live: false });
    act(() => { result.current.replay(); });
    expect(result.current.shown).toBe(0);
    expect(result.current.replaying).toBe(true);
    tick(0);
    expect(result.current.shown).toBe(3);
    tick(REPLAY_MS / 2);
    expect(result.current.shown).toBeGreaterThan(3);
    expect(result.current.shown).toBeLessThan(replan.events.length);
    // Шаг replan появляется по ходу повтора
    tick(REPLAY_MS / 2 - 1);
    expect(result.current.replaying).toBe(true);
    tick(1);
    expect(result.current.shown).toBe(replan.events.length);
    expect(result.current.replaying).toBe(false);
    expect(result.current.steps.find((s) => s.kind === 'replan')?.refusals[0].op).toBe('OP50');
  });

  it('replay(2) вдвое быстрее', () => {
    const { result } = play({ events: base.events, live: false });
    act(() => { result.current.replay(2); });
    tick(REPLAY_MS / 2);
    expect(result.current.shown).toBe(base.events.length);
    expect(result.current.replaying).toBe(false);
  });

  it('prefers-reduced-motion: живой режим и повтор сразу в конечном состоянии', () => {
    vi.stubGlobal('matchMedia', (q: string) => ({ matches: q.includes('reduce'), media: q }));
    const { result } = play({ events: base.events, live: true });
    expect(result.current.shown).toBe(base.events.length);
    act(() => { result.current.replay(); });
    expect(result.current.shown).toBe(base.events.length);
    expect(result.current.replaying).toBe(false);
  });

  it('размонтирование снимает таймеры', () => {
    const { unmount } = play({ events: base.events, live: true });
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});

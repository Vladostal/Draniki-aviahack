// Граф передачи: состояния узлов, подписи рёбер по образцам, кэш при перезапуске, возврат A4 → A3,
// живой показ тактами и повтор.

import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import baseSample from '../../../mock/mock-base.json';
import replanSample from '../../../mock/mock-replan.json';
import rerunSample from '../../../mock/mock-rerun.json';
import type { RunSummary } from '../../../types';
import type { StageProps } from '../StageProps';
import { GraphStage, stepsFromRun, transferText } from './Stage';

const base = baseSample as unknown as RunSummary;
const rerun = rerunSample as unknown as RunSummary;
const replan = replanSample as unknown as RunSummary;

const props = (run: RunSummary, extra: Partial<StageProps> = {}): StageProps => ({
  stage: 'done', events: run.events, run, isRerun: Boolean(run.base),
  timerStart: null, timerSeconds: run.duration_s, ...extra,
});

const st = (a: string) => screen.getByTestId(`agent-${a}`).dataset.st;
const labels = (c: HTMLElement) => [...c.querySelectorAll('.g-label')].map((t) => t.textContent ?? '');

describe('GraphStage', () => {
  afterEach(() => { cleanup(); vi.useRealTimers(); });

  it('прогон из истории: все узлы готовы, рёбра подписаны одной строкой, посылок нет, дуги возврата нет', () => {
    const { container } = render(<GraphStage {...props(base)} />);
    for (const a of ['A1', 'A2', 'A3', 'A4', 'A5', 'A6']) expect(st(a)).toBe('done');
    expect(labels(container)).toEqual([
      '16 правил', '6 элементов', 'риск низкий', '10 операций', '8 операционных карт', '14 файлов',
    ]);
    for (const t of container.querySelectorAll('.g-label')) expect(t.querySelectorAll(':scope > tspan[dy]').length).toBeLessThanOrEqual(1);
    expect(container.querySelector('.g-parcel')).toBeNull();
    expect(container.querySelector('.g-edge[data-edge="A4-A3"]')).toBeNull();
    expect(screen.getByTestId('stage-graph').dataset.motion).toBe('off');
    expect(screen.getByTestId('stage-graph').dataset.showing).toBe('off');
    // Таймер готового прогона — его duration_s
    expect(screen.getByTestId('timer').textContent).toBe('1,57');
  });

  it('перезапуск: A2 и A6 из базового прогона помечены cached, A1 пересчитан', () => {
    const { container } = render(<GraphStage {...props(rerun)} />);
    expect(st('A2')).toBe('cached');
    expect(st('A6')).toBe('cached');
    expect(st('A1')).toBe('done');
    expect(container.querySelectorAll('.g-label[data-cached="on"]')).toHaveLength(2);
    // Что результат из базы, говорит диктор и aria-label, а не надпись на сцене
    expect(container.textContent).not.toContain('из базового прогона');
  });

  it('живой перезапуск: A2 и A6 из базы передают в маршрут вместе с A1 — три посылки и три свежие трубы', () => {
    vi.useFakeTimers();
    const evs = rerun.events;
    const { container } = render(<GraphStage {...props(rerun, { stage: 'running', events: evs.slice(0, 6), run: null })} />);
    // Такт 1 — старт A1, A2, A6; такт 2 через 650 мс — их результаты одним тактом
    act(() => { vi.advanceTimersByTime(10); });
    expect(['A1', 'A2', 'A6'].map(st)).toEqual(['running', 'running', 'running']);
    act(() => { vi.advanceTimersByTime(700); });
    expect([st('A1'), st('A2'), st('A6')]).toEqual(['done', 'cached', 'cached']);
    expect(container.querySelectorAll('.g-parcel')).toHaveLength(3);
    for (const id of ['A1-A3', 'A2-A3', 'A6-A3']) {
      expect(container.querySelector(`.g-edge[data-edge="${id}"] .g-flow`)?.getAttribute('data-fresh')).toBe('on');
    }
  });

  it('возврат A4 → A3: дуга подписана, A3 и A4 на второй итерации', () => {
    const { container } = render(<GraphStage {...props(replan)} />);
    expect(container.querySelector('.g-label[data-back="on"]')?.textContent).toBe('OP50 на M03назад в маршрут');
    expect(container.querySelector('.g-edge[data-edge="A4-A3"] .g-flow')).toBeTruthy();
    expect(screen.getByTestId('agent-A3').textContent).toContain('итерация 2');
    expect(st('A4')).toBe('done');
  });

  it('живой расчёт: такты по очереди, посылки едут, диктор говорит о передаче', () => {
    vi.useFakeTimers();
    const evs = base.events;
    const { container, rerender } = render(<GraphStage {...props(base, { stage: 'running', events: evs.slice(0, 3), run: null })} />);
    act(() => { vi.advanceTimersByTime(10); });
    expect(['A1', 'A2', 'A6'].map(st)).toEqual(['running', 'running', 'running']);
    rerender(<GraphStage {...props(base, { stage: 'running', events: evs.slice(0, 4), run: null })} />);
    act(() => { vi.advanceTimersByTime(700); });
    expect(st('A1')).toBe('done');
    expect(container.querySelectorAll('.g-parcel')).toHaveLength(1);
    expect(container.querySelector('[aria-live]')?.textContent).toBe('A1 Нормативы передал в A3 Маршрут: 16 правил');
    act(() => { vi.advanceTimersByTime(700); });
    expect(container.querySelector('.g-parcel')).toBeNull();
  });

  it('конец расчёта: очередь доигрывается, пока граф не показал всё — data-showing, затем таймер = duration_s', () => {
    vi.useFakeTimers();
    const evs = base.events;
    const shows: boolean[] = [];
    const onShowChange = (v: boolean) => { shows.push(v); };
    const { rerender } = render(
      <GraphStage {...props(base, { stage: 'running', events: [], run: null, timerStart: null, timerSeconds: 0, onShowChange })} />,
    );
    // Агенты ещё не начали (App ещё не поставил timerStart): на таймере ноль, а не время запуска процесса
    expect(screen.getByTestId('timer').textContent).toBe('0,00');
    rerender(<GraphStage {...props(base, { stage: 'running', events: evs, run: null, timerStart: performance.now(), onShowChange })} />);
    // В журнале уже итог A5: таймер стоит на времени агентов по журналу
    expect(screen.getByTestId('timer').textContent).toBe('1,57');
    rerender(<GraphStage {...props(base, { stage: 'done', events: evs, timerStart: null, timerSeconds: 3.34, onShowChange })} />);
    expect(screen.getByTestId('stage-graph').dataset.showing).toBe('on');
    expect(screen.getByTestId('timer').textContent).toBe('1,57');
    act(() => { vi.advanceTimersByTime(8000); });
    expect(screen.getByTestId('stage-graph').dataset.showing).toBe('off');
    expect(st('A5')).toBe('done');
    expect(shows.at(0)).toBe(true);
    expect(shows.at(-1)).toBe(false);
  });

  it('ошибка: считающий агент остановлен; без журнала — по таблице агентов', () => {
    const evs = base.events.slice(0, 9);
    render(<GraphStage {...props(base, { stage: 'failed', events: evs, run: null })} />);
    expect(st('A4')).toBe('stopped');
    cleanup();
    render(<GraphStage {...props(rerun, { events: [] })} />);
    expect(st('A2')).toBe('cached');
    expect(st('A5')).toBe('done');
    expect(stepsFromRun(null)).toEqual([]);
  });

  it('transferText: кэш и возврат', () => {
    const steps = stepsFromRun(rerun);
    expect(transferText(steps[1])).toBe('A2 Геометрия передал в A3 Маршрут: 6 элементов, из базового прогона');
    expect(transferText(steps[5])).toBe('A5 Документы: готово, 14 файлов');
  });
});

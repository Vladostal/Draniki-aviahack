// Сцена хода агентов: выбор визуализации по ?viz= и кнопка «Показать ещё раз».

import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import replanSample from '../../mock/mock-replan.json';
import type { RunSummary } from '../../types';
import { AgentStage, vizFromSearch, type AgentStageProps } from './AgentStage';

const replan = replanSample as unknown as RunSummary;

const props = (extra: Partial<AgentStageProps> = {}): AgentStageProps => ({
  viz: 'graph', stage: 'done', events: replan.events, run: replan, isRerun: false,
  timerStart: null, timerSeconds: replan.duration_s, announcement: '', ...extra,
});

describe('AgentStage', () => {
  afterEach(() => { cleanup(); vi.useRealTimers(); });

  it('vizFromSearch: всегда graph', () => {
    expect(vizFromSearch('?viz=graph')).toBe('graph');
    expect(vizFromSearch('?viz=nope')).toBe('graph');
    expect(vizFromSearch('')).toBe('graph');
  });

  it('рисует граф с шестью агентами', () => {
    render(<AgentStage {...props()} />);
    for (const id of ['A1', 'A2', 'A3', 'A4', 'A5', 'A6']) {
      expect(screen.getByTestId(`agent-${id}`)).toBeTruthy();
    }
  });

  it('«Показать ещё раз» только у показанного прогона с журналом', () => {
    const { rerender } = render(<AgentStage {...props({ stage: 'running', run: null })} />);
    expect(screen.queryByTestId('replay-button')).toBeNull();
    rerender(<AgentStage {...props({ events: [] })} />);
    expect(screen.queryByTestId('replay-button')).toBeNull();
    rerender(<AgentStage {...props()} />);
    expect(screen.getByTestId('replay-button').textContent).toBe('Показать ещё раз');
  });

  it('после живого расчёта: повтор и onShowEnd — только когда граф доиграл', () => {
    vi.useFakeTimers();
    let ended = 0;
    const onShowEnd = () => { ended += 1; };
    const { container, rerender } = render(<AgentStage {...props({ stage: 'running', events: [], run: null, onShowEnd })} />);
    rerender(<AgentStage {...props({ stage: 'running', run: null, onShowEnd })} />);
    rerender(<AgentStage {...props({ onShowEnd })} />);
    expect(container.querySelector('.agent-stage')?.getAttribute('data-showing')).toBe('on');
    expect(screen.queryByTestId('replay-button')).toBeNull();
    expect(ended).toBe(0);
    act(() => { vi.advanceTimersByTime(10_000); });
    expect(container.querySelector('.agent-stage')?.getAttribute('data-showing')).toBe('off');
    expect(screen.getByTestId('replay-button')).toBeTruthy();
    expect(ended).toBe(1);
  });

  it('прогон из истории: onShowEnd не зовётся', () => {
    let ended = 0;
    render(<AgentStage {...props({ onShowEnd: () => { ended += 1; } })} />);
    expect(ended).toBe(0);
  });
});

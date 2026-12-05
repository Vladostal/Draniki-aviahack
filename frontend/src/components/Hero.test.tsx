// Hero экрана «Расчёт»: только главное — деталь, строка о прогоне, итог перезапуска и три числа.

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import rerunSample from '../mock/mock-rerun.json';
import type { Diff, RunSummary } from '../types';
import { changeShort, diffLine, Hero } from './Hero';

const run = rerunSample as unknown as RunSummary;

describe('Hero', () => {
  afterEach(cleanup);

  it('перезапуск: что изменено, итог одной строкой, три числа без документов и проверок', () => {
    const { container } = render(<Hero stage="done" run={run} kits={[]} mock job={null} failure={null} />);
    expect(container.querySelector('.pill-s')).toBeNull();
    expect(container.querySelector('.hero-title')?.textContent).toBe('Техпроцесс NP-03');
    expect(container.querySelector('#hero-line')?.textContent).toBe('Перезапуск: M02 выключен, данные образца');
    expect(screen.getByTestId('hero-result').textContent).toBe('8 операций перенесено M02 → M01');
    expect(screen.getByTestId('metrics').childElementCount).toBe(3);
    expect(screen.getByTestId('metric-ops').textContent).toBe('10операций');
    expect(screen.getByTestId('metric-minutes').textContent).toBe('545,6минна партию 24 шт');
    expect(screen.getByTestId('metric-questions').textContent).toBe('0вопросов технологу');
    expect(screen.queryByTestId('hero-checks')).toBeNull();
  });

  it('базовый прогон с блокировками: момент прогноза, статус словом, замечания проверок строкой', () => {
    const base: RunSummary = {
      ...run, base: null, changes: [], status: 'blocked', kit: '/kits/Команда_3',
      invariants: [...run.invariants.slice(1), { ...run.invariants[0], ok: false }],
      route: run.route && { ...run.route, ops: run.route.ops.map((o, i) => (i === 0 ? { ...o, status: 'blocked' } : o)) },
    };
    const { container } = render(<Hero stage="done" run={base} kits={[]} mock={false} job={null} failure={null} />);
    expect(container.querySelector('#hero-line')?.textContent).toBe('Прогноз на 28.11.2026 09:00, есть блокировки');
    expect(container.querySelector('#hero-line .tx-bad')?.textContent).toBe('есть блокировки');
    expect(screen.queryByTestId('hero-result')).toBeNull();
    expect(screen.getByTestId('metric-ops').className).toContain('bad');
    expect(screen.getByTestId('metric-ops').textContent).toBe('10операций, заблокировано 1');
    expect(screen.getByTestId('hero-checks').textContent).toBe('Проверки: пройдено 3 из 4, есть замечания');
  });

  it('расчёт без чисел прошлого прогона, ошибка и пустое состояние', () => {
    const { container, rerender } = render(
      <Hero stage="running" run={run} kits={[]} mock={false} job={{ kind: 'rerun', part: 'NP-03' }} failure={null} />,
    );
    expect(container.querySelector('.hero-title')?.textContent).toBe('Идёт перезапуск NP-03');
    expect(screen.queryByTestId('metrics')).toBeNull();
    expect(container.querySelector('.hero-line')).toBeNull();
    rerender(<Hero stage="failed" run={run} kits={[]} mock={false} job={null} failure="Сервер не отвечает" />);
    expect(container.querySelector('.hero-title')?.textContent).toBe('Расчёт NP-03 остановлен');
    expect(container.querySelector('.hero-line')?.textContent).toBe('Сервер не отвечает');
    expect(screen.queryByTestId('metrics')).toBeNull();
    rerender(<Hero stage="empty" run={null} kits={[]} mock={false} job={null} failure={null} />);
    expect(container.querySelector('.hero-title')?.textContent).toBe('Выберите деталь');
  });

  it('changeShort и diffLine', () => {
    expect(changeShort('A06_01: строка T05 удалена')).toBe('оснастка T05 удалена');
    expect(changeShort('A05_01: строка M02 удалена')).toBe('станок M02 удалён');
    expect(changeShort('Задание.batch_size: «24 шт.» → «50 шт.»')).toBe('партия 50 шт');
    const empty: Diff = { ...run.diff!, changed: [], added: [], removed: [], total_minutes: { before: 545.6, after: 545.6 } };
    expect(diffLine(empty)).toBe('Маршрут не изменился');
    expect(diffLine({ ...empty, changed: run.diff!.changed.slice(0, 1), total_minutes: { before: 545.6, after: 1007 } }))
      .toBe('1 операция перенесена M02 → M01');
    expect(diffLine({ ...empty, removed: run.diff!.changed.slice(0, 1) as never, total_minutes: { before: 545.6, after: 1007 } })
      .replace(/\s/g, ' ')).toBe('Время на партию 545,6 → 1 007 мин');
  });
});

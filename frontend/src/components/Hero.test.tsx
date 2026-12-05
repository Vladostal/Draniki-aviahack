// Hero экрана «Расчёт»: только главное — деталь, факты о прогоне отдельными элементами, итог перезапуска и числа.

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import rerunSample from '../mock/mock-rerun.json';
import type { Diff, RunSummary } from '../types';
import { changeShort, diffLine, Hero } from './Hero';

const run = rerunSample as unknown as RunSummary;

/** Тексты отдельных элементов строки фактов (ui.Facts), пробелы нормализованы. */
const facts = (el: Element | null | undefined) => [...(el?.querySelectorAll('.fact') ?? [])].map((f) => f.textContent?.replace(/\s/g, ' '));

describe('Hero', () => {
  afterEach(cleanup);

  it('перезапуск: что изменено, итог одной строкой, числа без документов и проверок', () => {
    const { container } = render(<Hero stage="done" run={run} kits={[]} mock job={null} failure={null} />);
    expect(container.querySelector('.pill-s')).toBeNull();
    expect(container.querySelector('.hero-title')?.textContent).toBe('Техпроцесс NP-03');
    expect(facts(container.querySelector('#hero-line'))).toEqual(['Перезапуск', 'M02 выключен', 'Данные образца']);
    expect(facts(screen.getByTestId('hero-result'))).toEqual(['8 операций перенесено M02 → M01']);
    // Знаков-разделителей в строках нет
    expect(container.querySelector('#hero-line')?.textContent).not.toMatch(/[;:,·–]/);
    expect(screen.getByTestId('metrics').childElementCount).toBe(4);
    expect(screen.getByTestId('metric-ops').textContent).toBe('10операций');
    expect(screen.getByTestId('metric-minutes').textContent).toBe('545,6минна партию 24 шт');
    // Справки info — не вопросы, но число совпадает с строками «к сведению» в Вопросы_технологу.docx
    expect(screen.getByTestId('metric-questions').textContent).toBe('0вопросов технологу');
    expect(screen.getByTestId('metric-assumptions').textContent).toBe('2принятых допущения');
    expect(screen.queryByTestId('hero-checks')).toBeNull();
  });

  it('без справок info числа допущений нет', () => {
    const plain: RunSummary = { ...run, questions: run.questions.filter((q) => q.severity !== 'info') };
    render(<Hero stage="done" run={plain} kits={[]} mock job={null} failure={null} />);
    expect(screen.queryByTestId('metric-assumptions')).toBeNull();
    expect(screen.getByTestId('metrics').childElementCount).toBe(3);
  });

  it('базовый прогон с блокировками: момент прогноза, статус словом, замечания проверок строкой', () => {
    const base: RunSummary = {
      ...run, base: null, changes: [], status: 'blocked', kit: '/kits/Команда_3',
      invariants: [...run.invariants.slice(1), { ...run.invariants[0], ok: false }],
      route: run.route && { ...run.route, ops: run.route.ops.map((o, i) => (i === 0 ? { ...o, status: 'blocked' } : o)) },
    };
    const { container } = render(<Hero stage="done" run={base} kits={[]} mock={false} job={null} failure={null} />);
    expect(facts(container.querySelector('#hero-line'))).toEqual(['Прогноз на 28.11.2026 09:00', 'Есть блокировки']);
    expect(container.querySelector('#hero-line .tx-bad')?.textContent).toBe('Есть блокировки');
    expect(screen.queryByTestId('hero-result')).toBeNull();
    // Заблокированные — отдельным красным числом, а не хвостом «, заблокировано 1» у операций
    expect(screen.getByTestId('metric-ops').textContent).toBe('10операций');
    expect(screen.getByTestId('metric-blocked').className).toContain('bad');
    expect(screen.getByTestId('metric-blocked').textContent).toBe('1операция заблокирована');
    // Заблокированная операция: времени на партию нет — вместо числа прочерк и подпись словами
    expect(screen.getByTestId('metric-minutes').textContent).toBe('–время на партию 24 шт не определено');
    expect(screen.getByTestId('metrics').childElementCount).toBe(5);
    expect(screen.getByTestId('hero-checks').textContent).toBe('Пройдено проверок 3 из 4');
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
    expect(diffLine(empty)).toEqual(['Маршрут не изменился']);
    expect(diffLine({ ...empty, changed: run.diff!.changed.slice(0, 1), total_minutes: { before: 545.6, after: 1007 } }))
      .toEqual(['1 операция перенесена M02 → M01']);
    expect(diffLine({ ...empty, removed: run.diff!.changed.slice(0, 1) as never, total_minutes: { before: 545.6, after: 1007 } })
      .map((x) => x.replace(/\s/g, ' '))).toEqual(['Время на партию 545,6 → 1 007 мин']);
    // Переносы на разные станки: главный — первой фразой, остальные — отдельной, без « — »
    const two = run.diff!.changed.slice(0, 2);
    const other = { ...two[1], changes: { machine_id: { before: 'M02', after: 'M03' } } };
    expect(diffLine({ ...empty, changed: [two[0], two[0], other] as never }))
      .toEqual(['2 операции перенесены M02 → M01', 'Ещё 1 на другие станки']);
  });
});

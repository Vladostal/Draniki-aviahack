// Тесты экрана «Прогноз» на образце перезапуска (M02 выключен). Hero, Questions и Docs — в своих файлах тестов.

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import rerunSample from '../mock/mock-rerun.json';
import type { RunSummary } from '../types';
import { Forecast } from './Forecast';

const run = rerunSample as unknown as RunSummary;

/** Тексты отдельных элементов строки фактов (ui.Facts), пробелы нормализованы. */
const facts = (el: Element | null | undefined) => [...(el?.querySelectorAll(':scope > .fact') ?? [])]
  .map((f) => f.textContent?.replace(/\s+/g, ' ').trim());

describe('Forecast', () => {
  afterEach(cleanup);

  it('крупно уровень риска, оценка A6 строкой, факторы с единицами и метрика модели фразой', () => {
    const { container } = render(<Forecast forecast={run.forecast!} machines={[]} />);
    const m01 = screen.getByTestId('forecast-M01');
    expect(m01.querySelector('.fc-risk')?.textContent).toBe('Низкий риск');
    expect(m01.querySelector('.fc-sub')?.textContent?.replace(/\s/g, ' ')).toBe('Риск 3,0 × 10−7');
    expect(m01.querySelector('.fc-sub sup')?.textContent).toBe('−7');
    expect(screen.getByTestId('forecast-M02').className).toContain('lv-low');
    // Горизонт у всех станков общий — один раз в строке над карточками; синтетика — по-русски и исходным словом.
    // Строка — отдельными фактами, без запятых и скобок
    expect(facts(container.querySelector('#forecast-line')))
      .toEqual(['Риск отказа за 24 ч', 'С 28.11.2026 09:00 до 29.11.2026 09:00']);
    // Пометка SYNTHETIC остаётся в документах A07_02, на экране её нет
    expect(container.querySelector('#forecast-line .fc-data')).toBeNull();
    expect(container.textContent?.match(/29\.11\.2026/g)).toHaveLength(1);
    // Подпись фактора: части через запятую — строками через <br>, без самой запятой
    const rows = [...m01.querySelectorAll('.factor-row')]
      .map((r) => [r.querySelector('span')?.innerHTML.replace(/&nbsp;|\u00a0/g, ' '), r.querySelector('b')?.textContent?.replace(/\u00a0/g, ' ')]);
    expect(rows).toEqual([
      ['Доля работы за 24 ч', '63 %'],
      ['Вибрация<br>максимум за 24 ч', '2,98 мм/с'],
      ['Часов с последнего планового ТО', '336 ч'],
    ]);
    expect(container.querySelector('.model-metrics')?.textContent)
      .toBe('На проверке модель заранее отметила высоким риском 4 из 4 отказов');
    expect(container.textContent).not.toMatch(/Brier|PR-AUC|ROC-AUC/);
    expect(container.querySelector('.pill-s')).toBeNull();
  });

  it('выключенный в расчёте станок помечен словом, без риска и факторов', () => {
    render(<Forecast forecast={run.forecast!} machines={run.machines} />);
    const m02 = screen.getByTestId('forecast-M02');
    expect(run.machines.find((m) => m.id === 'M02')?.available).toBe(false);
    expect(m02.className).toContain('off');
    expect(m02.querySelector('.fc-risk')?.textContent).toBe('Выключен');
    expect(m02.querySelector('.fc-sub')?.textContent).toBe('Не участвует в расчёте');
    expect(m02.querySelectorAll('.factor')).toHaveLength(0);
    expect(screen.getByTestId('forecast-M01').className).not.toContain('off');
  });

  it('факторы, снижающие риск, не рисуются; нагрузка — в процентах', () => {
    const fc = run.forecast!;
    const m = fc.machines[0];
    const forecast = {
      ...fc,
      machines: [{
        ...m, top_factors: [
          { label_ru: 'нагрузка, среднее за 24 ч', value: 34.995, contribution: 0.08 },
          { label_ru: 'вибрация, среднее за 12 ч', value: 1.2, contribution: -0.05 },
        ],
      }],
    };
    render(<Forecast forecast={forecast} />);
    const rows = [...screen.getByTestId(`forecast-${m.machine_id}`).querySelectorAll('.factor-row b')].map((b) => b.textContent);
    expect(rows).toEqual(['35 %']);
  });
});

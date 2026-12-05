// Короткая карточка операции рядом с 3D: одна строка «почему» без повторов станков, постоянный набор строк.

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import rerunSample from '../../mock/mock-rerun.json';
import type { RouteOp, RunSummary } from '../../types';
import { OpBrief } from './OpBrief';

const run = rerunSample as unknown as RunSummary;
const ops = run.route!.ops;
/** Классы строк карточки по порядку: у любой операции один и тот же. */
const layout = (root: Element) => [...root.querySelectorAll('.op-brief > *')].map((el) => el.className.split(' ')[0]);

describe('OpBrief', () => {
  afterEach(cleanup);

  it('пояснение — одна строка без «Уровни равны» и «… против …»: они видны по станкам', () => {
    const op: RouteOp = {
      ...ops[0],
      risk_effect: 'Уровни равны (низкий); выбран станок с меньшей оценкой риска A6: M02 1.3e-07 против M01 3.0e-07.',
    };
    render(<OpBrief op={op} />);
    expect(screen.getByTestId('op-brief-why').textContent).toBe('Выбран станок с меньшей оценкой риска A6');
    expect(screen.getByTestId('op-brief-cands').children.length).toBeGreaterThan(0);
  });

  it('раскладка одна у любой операции, даже без пояснения и станков: ничего не прыгает', () => {
    const shapes = new Set<string>();
    for (const op of [...ops, { ...ops[0], status: 'blocked', machine_id: null, candidates: [], risk_effect: null } as RouteOp]) {
      const { container, unmount } = render(<OpBrief op={op} />);
      shapes.add(layout(container).join(' '));
      unmount();
    }
    expect([...shapes]).toEqual(['ob-code ob-name ob-meta ob-why ob-cands']);
  });

  it('заблокированная позиция: «Нет станка», статус и причина цветом ошибки', () => {
    const op = { ...ops[0], status: 'blocked', machine_id: null, candidates: [], risk_effect: null, reason_code: 'RESOURCE_MISSING' } as RouteOp;
    const { container } = render(<OpBrief op={op} />);
    expect(container.querySelector('.ob-meta b')?.textContent).toBe('Нет станка');
    expect(screen.getByTestId('op-brief-why').className).toContain('tx-bad');
    expect(screen.getByTestId('op-brief-why').textContent).not.toBe('');
  });
});

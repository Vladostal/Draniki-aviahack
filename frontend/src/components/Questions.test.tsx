// Вопросы технологу: счётчик только настоящих вопросов, справки свёрнуты, крупно — первая фраза без сырых чисел.

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import rerunSample from '../mock/mock-rerun.json';
import type { Question, RunSummary } from '../types';
import { Questions } from './Questions';

const run = rerunSample as unknown as RunSummary;

/** Вопрос-блокировка из реального прогона (партия 50, удалена строка A06_01.T05), сокращён. */
const blocker: Question = {
  qid: 'A3-unsupported:F005', origin_agent: 'A3', severity: 'blocker', affected_ops: ['060'],
  text: '060 Элемент H04 (сквозное отверстие, +Z/-Z): нет строки справочника. Причина: в A06_01 нет оснастки T05; '
    + 'требуется Ø10 [10; 10.015]. Требования A02: RQ-25 Диаметр 10.0.',
  what_to_clarify: 'Вернуть строки справочников или указать замену: в A06_01 нет оснастки T05 (переход P60A, OP60).',
  default_assumed: 'Позиция заблокирована и не входит в расчёт времени партии.',
};

describe('Questions', () => {
  afterEach(cleanup);

  it('справки не считаются вопросами и свёрнуты в «Принятые допущения»', () => {
    const { container, rerender } = render(<Questions questions={run.questions} />);
    expect(container.querySelector('h2')?.textContent).toBe('Вопросов технологу нет');
    expect(container.querySelectorAll('.questions .q')).toHaveLength(0);
    expect(screen.getByTestId('questions-info').querySelector('summary')?.textContent).toBe('Принятые допущения (2)');
    rerender(<Questions questions={[]} />);
    expect(container.querySelector('h2')?.textContent).toBe('Вопросов технологу нет');
    expect(screen.queryByTestId('questions-info')).toBeNull();
  });

  it('вопрос-блокировка: метка словами, суть крупно, подробности свёрнуты', () => {
    const { container } = render(<Questions questions={[blocker, ...run.questions]} />);
    expect(container.querySelector('h2')?.textContent).toBe('1 вопрос технологу');
    const q = screen.getByTestId('question-A3-unsupported:F005');
    expect(q.querySelector('.q-meta')?.textContent).toBe('Блокирует, Маршрут, операция 060');
    expect(q.querySelector('.q-meta .tx-bad')?.textContent).toBe('Блокирует');
    expect(q.querySelector('.q-text')?.textContent).toBe('Элемент H04 (сквозное отверстие, +Z/-Z): нет строки справочника');
    expect(q.querySelector('.q-ask')?.textContent).toContain('нет оснастки T05');
    const more = q.querySelector('details') as HTMLElement;
    expect(more.querySelector('summary')?.textContent).toBe('Подробнее');
    expect(more.textContent).toContain('Причина: в A06_01 нет оснастки T05');
    expect(more.textContent).toContain('10,015');
    expect(more.textContent).not.toMatch(/\d\.\d/);
  });
});

// Вкладка «Вопросы»: вопросы технологу таблицей со ссылками на операции.

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import rerunJson from '../../mock/mock-rerun.json';
import type { Sel } from '../../selection';
import type { Question, RunSummary } from '../../types';
import { WorkspaceContext, type Workspace } from '../ctx';
import { QuestionsTab } from './QuestionsTab';

const run = rerunJson as unknown as RunSummary;

const EMPTY: ReadonlySet<string> = new Set();
function show(value: RunSummary, select: (sel: Sel) => void = () => {}) {
  const ws: Workspace = {
    run: value, eng: null, sel: { t: 'part' }, focus: { fids: EMPTY, seqs: EMPTY, reqs: EMPTY, machines: EMPTY, tools: EMPTY }, select,
    openTab: () => {}, openView: () => {},
  };
  return render(<WorkspaceContext.Provider value={ws}><QuestionsTab run={value} /></WorkspaceContext.Provider>);
}

describe('QuestionsTab: вопросы технологу', () => {
  afterEach(cleanup);

  it('таблица: важность словом, что уточнить и принятое по умолчанию; списка документов во вкладке нет', () => {
    show(run);
    const rows = within(screen.getByTestId('questions')).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(run.questions.length);
    const policy = screen.getByTestId('question-A4-POLICY');
    expect(policy.firstElementChild!.textContent).toBe('справка');
    expect(policy.textContent).toContain('Подтвердить политику выбора значения внутри диапазона');
    expect(policy.textContent).toContain('n на 2/3 диапазона');
    expect(screen.queryByTestId('docs')).toBeNull();
  });

  it('блокирующий вопрос: цвет важности и ссылки на операции по номеру и по коду', () => {
    const select = vi.fn();
    const q: Question = {
      qid: 'A3-BLOCK', origin_agent: 'A3', severity: 'blocker', text: '[blocker] 060 Элемент H04 не обработать. Причина: нет станка',
      affected_ops: ['060', 'OP60', 'OP99'], what_to_clarify: null, default_assumed: null,
    };
    show({ ...run, questions: [q] }, select);
    const row = screen.getByTestId('question-A3-BLOCK');
    expect(row.firstElementChild!.textContent).toBe('блокирует');
    expect(row.firstElementChild!.className).toContain('bad');
    // Номер операции в начале текста снят: он уже в столбце «Операции»
    expect(row.children[1].textContent).toBe('Элемент H04 не обработать. Причина: нет станка');
    fireEvent.click(within(row).getByRole('button', { name: '060' }));
    expect(select).toHaveBeenLastCalledWith({ t: 'op', id: '060' });
    fireEvent.click(within(row).getByRole('button', { name: '070' }));
    expect(select).toHaveBeenLastCalledWith({ t: 'op', id: '070' });
    expect(row.textContent).toContain('OP99');
  });

  it('без вопросов — пустое состояние', () => {
    show({ ...run, questions: [] });
    expect(screen.queryByTestId('questions')).toBeNull();
    expect(screen.getByTestId('questions-tab').textContent).toContain('Вопросов к технологу нет');
  });
});

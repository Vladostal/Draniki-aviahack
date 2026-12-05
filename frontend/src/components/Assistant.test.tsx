// Помощник: открывается кнопкой, отправляет вопрос с историей по текущему прогону, показывает ответ,
// файлы и «Откуда данные»; заблокированный проверкой ответ выделен.

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Api } from '../api';
import rerunSample from '../mock/mock-rerun.json';
import type { AssistantReply, RunSummary } from '../types';
import { Assistant, PANEL_W, SUGGESTIONS, answerLines } from './Assistant';

const run = rerunSample as unknown as RunSummary;
const reply: AssistantReply = {
  answer: 'МК.docx в формате PDF: файл ниже.',
  queries: [{ sql: 'SELECT file_name FROM documents', columns: ['file_name'], rows: [['МК.docx']], row_count: 1, truncated: false }],
  files: [{ name: 'МК.pdf', url: '/runs/r/out/export/%D0%9C%D0%9A.pdf', format: 'pdf' }],
  mode: 'offline', blocked: false, unverified: [],
};

describe('Assistant', () => {
  afterEach(cleanup);

  it('вопрос из примеров: ответ, файл и запросы, по текущему прогону', async () => {
    const ask = vi.fn().mockResolvedValue(reply);
    render(<Assistant api={{ ask } as unknown as Api} run={run} />);
    fireEvent.click(screen.getByTestId('assistant-open'));
    fireEvent.click(screen.getByText(SUGGESTIONS[3]));
    await waitFor(() => expect(screen.getByTestId('assistant-assistant').textContent).toContain('файл ниже'));
    expect(ask).toHaveBeenCalledWith(run.id, [{ role: 'user', content: SUGGESTIONS[3] }]);
    const link = screen.getByText('МК.pdf') as HTMLAnchorElement;
    expect(link.getAttribute('download')).toBe('МК.pdf');
    expect(screen.getByText('Откуда данные')).toBeTruthy();
    expect(screen.getByText('SELECT file_name FROM documents')).toBeTruthy();
  });

  it('второй вопрос идёт с историей; заблокированный ответ выделен', async () => {
    const ask = vi.fn()
      .mockResolvedValueOnce(reply)
      .mockResolvedValueOnce({ ...reply, answer: 'Не могу подтвердить ответ данными прогона', blocked: true, files: [] });
    render(<Assistant api={{ ask } as unknown as Api} run={run} />);
    fireEvent.click(screen.getByTestId('assistant-open'));
    const input = screen.getByTestId('assistant-input');
    fireEvent.change(input, { target: { value: 'Дай МК в PDF' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getAllByTestId('assistant-assistant')).toHaveLength(1));
    fireEvent.change(input, { target: { value: 'Стойкость T05?' } });
    fireEvent.click(screen.getByTestId('assistant-send'));
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(2));
    expect(ask.mock.calls[1][1]).toHaveLength(3);
    await waitFor(() => expect(screen.getAllByTestId('assistant-assistant')[1].className).toContain('bad'));
  });

  it('после ответа панель целая: одна панель, заголовок и поле ввода на месте', async () => {
    const ask = vi.fn().mockResolvedValue({ ...reply, answer: 'Не могу помочь: вопрос не про этот техпроцесс.', files: [], queries: [] });
    const { container } = render(<Assistant api={{ ask } as unknown as Api} run={run} />);
    fireEvent.click(screen.getByTestId('assistant-open'));
    fireEvent.change(screen.getByTestId('assistant-input'), { target: { value: 'Сделай сортировку пузырьком' } });
    fireEvent.click(screen.getByTestId('assistant-send'));
    await waitFor(() => expect(screen.getByTestId('assistant-assistant')).toBeTruthy());
    // Реплика не должна получать класс панели: иначе она становится второй фиксированной панелью поверх первой
    expect(container.querySelectorAll('.assistant')).toHaveLength(1);
    expect(screen.getByTestId('assistant-assistant').classList.contains('assistant')).toBe(false);
    expect(screen.getByTestId('assistant-input')).toBeTruthy();
    expect(screen.getByLabelText('Закрыть помощника')).toBeTruthy();
  });

  it('ответ строками: числа и уровни по-русски, маркеры списка и длинные тире убраны', () => {
    expect(answerLines('Риск низкий.\n— M01: риск 3.03136903613e-07 (low)\n- M02 — выбран\n\n2) OP60')).toEqual([
      'Риск низкий.', 'M01: риск 3,0 × 10⁻⁷ (низкий)', 'M02 – выбран', 'OP60',
    ]);
    expect(answerLines('Прогноз с 2026-11-28T09:00:00+03:00 на 24 ч')).toEqual(['Прогноз с 28.11.2026 09:00 на 24 ч']);
  });

  it('пока помощник ищет ответ — три точки; потом ответ', async () => {
    let done: (r: AssistantReply) => void = () => {};
    const ask = vi.fn().mockReturnValue(new Promise<AssistantReply>((r) => { done = r; }));
    render(<Assistant api={{ ask } as unknown as Api} run={run} />);
    fireEvent.click(screen.getByTestId('assistant-open'));
    fireEvent.click(screen.getByText(SUGGESTIONS[1]));
    expect(screen.getByTestId('assistant-typing')).toBeTruthy();
    done(reply);
    await waitFor(() => expect(screen.queryByTestId('assistant-typing')).toBeNull());
    expect(screen.getByTestId('assistant-assistant').textContent).toContain('файл ниже');
  });

  it('ширина панели: стрелки с клавиатуры, запоминается; Home — исходная', () => {
    localStorage.removeItem('cncplan-assistant-width');
    render(<Assistant api={{ ask: vi.fn() } as unknown as Api} run={run} />);
    fireEvent.click(screen.getByTestId('assistant-open'));
    const grip = screen.getByRole('separator', { name: 'Ширина помощника' });
    expect(grip.getAttribute('aria-valuenow')).toBe(String(PANEL_W.initial));
    fireEvent.keyDown(grip, { key: 'ArrowLeft' });
    expect(grip.getAttribute('aria-valuenow')).toBe(String(PANEL_W.initial + PANEL_W.step));
    expect(localStorage.getItem('cncplan-assistant-width')).toBe(String(PANEL_W.initial + PANEL_W.step));
    fireEvent.keyDown(grip, { key: 'Home' });
    expect(grip.getAttribute('aria-valuenow')).toBe(String(PANEL_W.initial));
  });

  it('без прогона спрашивать нельзя', () => {
    render(<Assistant api={{ ask: vi.fn() } as unknown as Api} run={null} />);
    fireEvent.click(screen.getByTestId('assistant-open'));
    expect(screen.getByText(/Сначала рассчитайте деталь/)).toBeTruthy();
    expect((screen.getByTestId('assistant-input') as HTMLTextAreaElement).disabled).toBe(true);
  });
});

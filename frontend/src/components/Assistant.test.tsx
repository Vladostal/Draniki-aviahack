// Помощник: открывается кнопкой, отправляет вопрос с историей по текущему прогону, показывает ответ,
// файлы и «Откуда данные»; заблокированный проверкой ответ выделен. Чаты сохраняются: «Новый чат» оставляет
// прежний в «Истории», его можно открыть и продолжить по его прогону.

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Api } from '../api';
import rerunSample from '../mock/mock-rerun.json';
import type { AssistantReply, RunSummary } from '../types';
import { CHATS_KEY } from '../chats';
import { Assistant, PANEL_W, START_SUGGESTIONS, SUGGESTIONS, answerLines } from './Assistant';
import { findPlace, splitPlaces } from '../uiPlaces';

const run = rerunSample as unknown as RunSummary;
const reply: AssistantReply = {
  answer: 'МК.docx в формате PDF: файл ниже.',
  queries: [{ sql: 'SELECT file_name FROM documents', columns: ['file_name'], rows: [['МК.docx']], row_count: 1, truncated: false }],
  files: [{ name: 'МК.pdf', url: '/runs/r/out/export/%D0%9C%D0%9A.pdf', format: 'pdf' }],
  mode: 'offline', blocked: false, unverified: [],
};

/** Вопрос через поле ввода. */
function askText(text: string) {
  fireEvent.change(screen.getByTestId('assistant-input'), { target: { value: text } });
  fireEvent.click(screen.getByTestId('assistant-send'));
}

describe('Assistant', () => {
  afterEach(() => {
    cleanup();
    localStorage.removeItem(CHATS_KEY);
  });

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

  it('новый чат: прежний остаётся в истории, открывается и продолжается со своей историей', async () => {
    const ask = vi.fn().mockResolvedValue(reply);
    render(<Assistant api={{ ask } as unknown as Api} run={run} />);
    fireEvent.click(screen.getByTestId('assistant-open'));
    askText('Первый вопрос');
    await waitFor(() => expect(screen.getAllByTestId('assistant-assistant')).toHaveLength(1));

    fireEvent.click(screen.getByTestId('assistant-new'));
    expect(screen.queryByTestId('assistant-user')).toBeNull();
    expect(screen.getByText(SUGGESTIONS[0])).toBeTruthy();
    askText('Второй вопрос');
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(2));
    expect(ask.mock.calls[1][1]).toEqual([{ role: 'user', content: 'Второй вопрос' }]);
    await waitFor(() => expect(screen.getAllByTestId('assistant-assistant')).toHaveLength(1));

    fireEvent.click(screen.getByTestId('assistant-history-open'));
    const titles = [...screen.getByTestId('assistant-history').querySelectorAll('.as-chat-t')].map((n) => n.textContent);
    expect(titles).toEqual(['Второй вопрос', 'Первый вопрос']);
    fireEvent.click(screen.getByText('Первый вопрос'));
    expect(screen.getByTestId('assistant-user').textContent).toBe('Первый вопрос');
    expect(screen.getByTestId('assistant-assistant').textContent).toContain('файл ниже');

    askText('Третий вопрос');
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(3));
    expect(ask.mock.calls[2][1].map((m: { content: string }) => m.content)).toEqual(
      ['Первый вопрос', reply.answer, 'Третий вопрос'],
    );
  });

  it('история сохраняется в браузере и переживает перезагрузку; чат можно удалить', async () => {
    const ask = vi.fn().mockResolvedValue(reply);
    render(<Assistant api={{ ask } as unknown as Api} run={run} />);
    fireEvent.click(screen.getByTestId('assistant-open'));
    askText('Сохрани меня');
    await waitFor(() => expect(screen.getByTestId('assistant-assistant')).toBeTruthy());
    cleanup();

    render(<Assistant api={{ ask } as unknown as Api} run={run} />);
    fireEvent.click(screen.getByTestId('assistant-open'));
    fireEvent.click(screen.getByTestId('assistant-history-open'));
    expect(screen.getByText('Сохрани меня')).toBeTruthy();
    askText('Вопрос из истории');
    await waitFor(() => expect(screen.queryByTestId('assistant-history')).toBeNull());
    expect(screen.getByTestId('assistant-user').textContent).toBe('Вопрос из истории');
    await waitFor(() => expect(screen.getByTestId('assistant-assistant')).toBeTruthy());
    fireEvent.click(screen.getByTestId('assistant-history-open'));
    fireEvent.click(screen.getByLabelText('Удалить чат «Сохрани меня»'));
    expect(screen.queryByText('Сохрани меня')).toBeNull();
    expect(JSON.parse(localStorage.getItem(CHATS_KEY) ?? '[]').map((c: { title: string }) => c.title)).toEqual(['Вопрос из истории']);
  });

  it('смена прогона начинает новый чат; старый чат продолжается по своему прогону', async () => {
    const ask = vi.fn().mockResolvedValue(reply);
    const other = { ...run, id: '20261205T120000-0000abcd' } as RunSummary;
    const { rerender } = render(<Assistant api={{ ask } as unknown as Api} run={run} />);
    fireEvent.click(screen.getByTestId('assistant-open'));
    askText('Про первый прогон');
    await waitFor(() => expect(screen.getByTestId('assistant-assistant')).toBeTruthy());

    rerender(<Assistant api={{ ask } as unknown as Api} run={other} />);
    expect(screen.queryByTestId('assistant-user')).toBeNull();
    fireEvent.click(screen.getByTestId('assistant-history-open'));
    expect(screen.getByTestId('assistant-history').textContent).toContain('другой прогон');
    fireEvent.click(screen.getByText('Про первый прогон'));
    expect(screen.getByTestId('assistant-other-run').textContent).toContain('Чат по другому прогону');
    askText('Ещё вопрос');
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(2));
    expect(ask.mock.calls[1][0]).toBe(run.id);
  });

  it('без прогона помощник подсказывает по окну: вопрос уходит с пустым прогоном', async () => {
    const ask = vi.fn(async () => ({ ...reply, answer: 'Выберите деталь в списке «Комплект» и нажмите «Рассчитать».', queries: [], files: [] }));
    render(<Assistant api={{ ask } as unknown as Api} run={null} />);
    fireEvent.click(screen.getByTestId('assistant-open'));
    expect(screen.getByText(/Расчёта пока нет/)).toBeTruthy();
    fireEvent.click(screen.getByText(START_SUGGESTIONS[0]));
    await waitFor(() => expect(screen.getByTestId('assistant-assistant')).toBeTruthy());
    expect(ask).toHaveBeenCalledWith('', [{ role: 'user', content: START_SUGGESTIONS[0] }]);
  });

  it('надписи окна в ответе — со значком; щелчок открывает вкладку и подсвечивает место', async () => {
    const opened = vi.fn();
    const tab = document.createElement('button');
    tab.dataset.testid = 'tab-changes';
    tab.addEventListener('click', opened);
    document.body.append(tab);
    const ask = vi.fn(async () => ({ ...reply, answer: 'Вкладка «Изменения» под моделью, раздел «Условия пересчёта». Правило «U03» ни при чём.', queries: [], files: [] }));
    render(<Assistant api={{ ask } as unknown as Api} run={run} />);
    fireEvent.click(screen.getByTestId('assistant-open'));
    askText('Где пересчитать?');
    await waitFor(() => expect(screen.getAllByTestId('assistant-place')).toHaveLength(2));
    const [place] = screen.getAllByTestId('assistant-place');
    expect(place.textContent).toBe('Изменения');
    expect(place.querySelector('svg')).toBeTruthy();
    // Незнакомое в «ёлочках» остаётся текстом
    expect(screen.getByTestId('assistant-assistant').textContent).toContain('«U03»');
    fireEvent.click(place);
    expect(opened).toHaveBeenCalledTimes(1);
    expect(tab.dataset.spot).toBe('on');
    tab.remove();
  });

  it('место окна узнаётся и в падеже; короткие и чужие слова — нет', () => {
    expect(findPlace('Изменениях')?.name).toBe('Изменения');
    expect(findPlace('поиск по коду')?.name).toBe('Поиск по коду');
    expect(findPlace('Документы')?.name).toBe('Документы');
    expect(findPlace('Виды')).toBeNull();
    expect(findPlace('Дай МК в PDF')).toBeNull();
    expect(splitPlaces('Нажмите «Рассчитать» вверху.').map((x) => (typeof x === 'string' ? x : x.place.name)))
      .toEqual(['Нажмите ', 'Рассчитать', ' вверху.']);
  });

  it('в потоке окна (docked): открыт сразу, без кнопки в углу и ручки ширины; «Закрыть» и Esc зовут onClose', async () => {
    const ask = vi.fn().mockResolvedValue(reply);
    const onClose = vi.fn();
    const { container } = render(<Assistant api={{ ask } as unknown as Api} run={run} docked onClose={onClose} />);
    expect(screen.queryByTestId('assistant-open')).toBeNull();
    const panel = screen.getByTestId('assistant');
    expect(panel.className).toBe('assistant docked');
    expect(panel.style.getPropertyValue('--as-w')).toBe('');
    expect(container.querySelector('.as-grip')).toBeNull();
    expect(screen.queryByRole('separator')).toBeNull();
    expect(document.activeElement).toBe(screen.getByTestId('assistant-input'));

    askText('Какой риск отказа?');
    await waitFor(() => expect(screen.getByTestId('assistant-assistant').textContent).toContain('файл ниже'));
    expect(ask).toHaveBeenCalledWith(run.id, [{ role: 'user', content: 'Какой риск отказа?' }]);

    fireEvent.click(screen.getByLabelText('Закрыть помощника'));
    expect(onClose).toHaveBeenCalledTimes(1);
    // Панель остаётся на месте: скрывает её каркас окна
    expect(screen.getByTestId('assistant')).toBeTruthy();
    fireEvent.keyDown(screen.getByTestId('assistant-input'), { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it('в потоке окна без onClose кнопки закрытия нет', () => {
    render(<Assistant api={{ ask: vi.fn() } as unknown as Api} run={run} docked />);
    expect(screen.getByTestId('assistant')).toBeTruthy();
    expect(screen.queryByLabelText('Закрыть помощника')).toBeNull();
  });
});

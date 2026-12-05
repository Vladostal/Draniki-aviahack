// Документ в окне: если сервер не ответил (например, перезапускался), загрузка повторяется сама, затем — по кнопке.

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DocPane } from './DocPane';

const PAGE = '<html><body><h2 id="ОК-010">ОК-010</h2><p>текст карты</p></body></html>';
const answer = { ok: true, text: async () => PAGE };
const state = () => screen.getByTestId('doc-pane').dataset.state;

describe('DocPane: загрузка документа', () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('сервер не ответил один раз — вторая попытка идёт сама, документ показан', async () => {
    const fetchMock = vi.fn().mockRejectedValueOnce(new Error('нет связи')).mockResolvedValue(answer);
    vi.stubGlobal('fetch', fetchMock);
    render(<DocPane url="/kit.html" anchor={null} title="Комплект ТД" />);
    await waitFor(() => expect(state()).toBe('ready'), { timeout: 3000 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('сервер не отвечает — кнопка «Повторить» загружает документ заново', async () => {
    const fetchMock = vi.fn().mockRejectedValue(new Error('нет связи'));
    vi.stubGlobal('fetch', fetchMock);
    render(<DocPane url="/kit.html" anchor={null} title="Комплект ТД" />);
    await waitFor(() => expect(state()).toBe('failed'), { timeout: 3000 });
    fetchMock.mockResolvedValue(answer);
    fireEvent.click(screen.getByTestId('doc-retry'));
    await waitFor(() => expect(state()).toBe('ready'), { timeout: 3000 });
  });
});

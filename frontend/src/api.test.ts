// Тесты клиента API: тексты ошибок сервера, сеть недоступна, таймаут, ответ не в JSON;
// режим ?mock отдаёт события по реальным временам образцов.

import { afterEach, describe, expect, it, vi } from 'vitest';
import { createMockApi, http, HttpError, mockTimeline } from './api';
import type { RunSummary } from './types';

/** Ответ fetch с JSON-телом. */
const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });

/** Ошибка HttpError, которую бросает запрос; если запрос не упал — тест падает. */
async function failure(promise: Promise<unknown>): Promise<HttpError> {
  try {
    await promise;
  } catch (e) {
    expect(e).toBeInstanceOf(HttpError);
    return e as HttpError;
  }
  throw new Error('запрос не упал');
}

describe('http', () => {
  afterEach(() => { vi.restoreAllMocks(); });

  it('возвращает разобранный JSON', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(json([{ id: 'R1' }]));
    await expect(http('GET', '/api/runs')).resolves.toEqual([{ id: 'R1' }]);
  });

  it('4xx с {error} — текст сервера и код', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(json({ error: 'x' }, 409));
    const e = await failure(http('POST', '/api/run', {}));
    expect(e.message).toBe('x');
    expect(e.status).toBe(409);
  });

  it('5xx без JSON — «Сервер ответил 500»', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('oops', { status: 500 }));
    const e = await failure(http('GET', '/api/runs'));
    expect(e.message).toBe('Сервер ответил 500');
    expect(e.status).toBe(500);
  });

  it('сеть недоступна — статус 0', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'));
    const e = await failure(http('GET', '/api/runs'));
    expect(e.message).toBe('Failed to fetch');
    expect(e.status).toBe(0);
  });

  it('200 не в JSON (index.html вместо API) — ошибка, а не null', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('<html></html>', { status: 200 }));
    const e = await failure(http('GET', '/api/runs'));
    expect(e.message).toBe('Ответ сервера не JSON');
  });

  it('зависший сервер — запрос прерывается по таймауту со статусом 0', async () => {
    // fetch ждёт, пока не сработает signal (как настоящий fetch на замороженном сервере)
    const spy = vi.spyOn(globalThis, 'fetch').mockImplementation((_url, init) => new Promise((_resolve, reject) => {
      init?.signal?.addEventListener('abort', () => reject(init.signal?.reason));
    }));
    const e = await failure(http('GET', '/api/jobs/j1', undefined, 50));
    expect(e.status).toBe(0);
    expect(e.message).toBe('нет ответа за 0,05 с');
    expect(spy.mock.calls[0][1]?.signal).toBeTruthy();
  });
});

describe('режим ?mock', () => {
  afterEach(() => { vi.useRealTimers(); });

  it('mockTimeline: реальные относительные времена журнала образца', async () => {
    const { default: base } = await import('./mock/mock-base.json');
    const { events, total } = mockTimeline(base as unknown as RunSummary);
    expect(events[0].at).toBe(0);
    expect(events.map((e) => e.at)).toEqual([...events.map((e) => e.at)].sort((a, b) => a - b));
    expect(events.at(-1)!.at).toBeCloseTo(1572, -1);
    expect(total).toBeGreaterThan(events.at(-1)!.at);
  });

  it('getJob отдаёт события постепенно, со сводками агентов', async () => {
    vi.useFakeTimers({ toFake: ['performance', 'Date'] });
    const api = createMockApi('1');
    const { job_id: id } = await api.postRun({ kit: 'Команда_3', as_of: null });
    const first = await api.getJob(id);
    expect(first.events.map((e) => e.kind)).toEqual(['started', 'started', 'started']);
    vi.advanceTimersByTime(800);
    const mid = await api.getJob(id);
    expect(mid.state).toBe('running');
    expect(mid.events.find((e) => e.agent === 'A1' && e.kind === 'output')?.summary).toMatch(/^правил: /);
    vi.advanceTimersByTime(2000);
    const done = await api.getJob(id);
    expect(done.state).toBe('done');
    expect(done.events).toHaveLength(12);
    expect((await api.getRun(done.run_id!)).events).toHaveLength(12);
  });

  it('?mock=replan: расчёт с возвратом OP50 из A4 в A3', async () => {
    vi.useFakeTimers({ toFake: ['performance', 'Date'] });
    const api = createMockApi('replan');
    const { job_id: id } = await api.postRun({ kit: 'Команда_3', as_of: null });
    vi.advanceTimersByTime(5000);
    const done = await api.getJob(id);
    const replan = done.events.find((e) => e.kind === 'replan');
    expect(replan?.refusals?.[0]).toEqual({ op: 'OP50', machine: 'M03', reason_code: 'HOLDER_NOT_FOR_MACHINE' });
    expect((await api.getRuns())[0].id).toBe(done.run_id);
  });
});

// Тесты каркаса: дымовой прогон в режиме ?mock=1 и логика расчёта на поддельном сервере
// (fetch подменён): остановка сцены при ошибках, гонка «Открыть» и «Рассчитать», битый адрес,
// прокрутка к сравнению, остановка опроса после размонтирования.

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App';
import baseSample from './mock/mock-base.json';
import rerunSample from './mock/mock-rerun.json';
import type { Job, Kit, RunListItem, RunSummary } from './types';

const base = baseSample as unknown as RunSummary;
const rerun = rerunSample as unknown as RunSummary;

const sleep = (ms: number) => new Promise<void>((resolve) => { setTimeout(resolve, ms); });

/** Ответ поддельного сервера. */
const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });

const KITS: Kit[] = [{ id: 'Команда_3', label: 'Команда_3', path: '/data/Команда_3', part: 'NP-03' }];

/** Строка истории по сводке прогона (без diff, чтобы секция сравнения была скрыта). */
const listItem = (r: RunSummary, id = r.id): RunListItem => ({
  id, created: r.agents[0]?.started ?? null, part: r.part, status: r.status, base: null, changes: [], duration_s: r.duration_s,
});

/** Состояние задачи j1. */
const job = (state: Job['state'], extra: Partial<Job> = {}): Job => ({
  job_id: 'j1', kind: 'run', state, run_id: null, events: [], elapsed_s: 0, error: null, stderr_tail: '', ...extra,
});

type Route = (path: string) => Response | undefined | Promise<Response | undefined>;

/** Подменяет fetch: сначала route теста, затем ответы по умолчанию (комплект, пустая история). */
function server(route: Route) {
  const calls: string[] = [];
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const path = decodeURIComponent(String(input));
    const method = init?.method ?? 'GET';
    calls.push(`${method} ${path}`);
    const own = await route(path);
    if (own) return own;
    if (path === '/api/kits') return json(KITS);
    if (path === '/api/runs') return json([]);
    if (method === 'POST' && path === '/api/run') return json({ job_id: 'j1' }, 202);
    return json({ error: `нет маршрута ${path}` }, 404);
  });
  return calls;
}

const stage = (c: HTMLElement) => (c.querySelector('#hero') as HTMLElement).dataset.state;
const runButton = () => screen.getByTestId('run-button') as HTMLButtonElement;
const bannerText = () => screen.getByTestId('banner').textContent ?? '';

beforeEach(() => {
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('App в режиме образцов', () => {
  it('открывает перезапуск образца и показывает все блоки', async () => {
    window.history.replaceState(null, '', '/v/app/?mock=1');
    const { container } = render(<App />);
    expect(await screen.findByTestId('diff-view')).toBeTruthy();
    for (const id of ['topbar', 'agent-A1', 'route-table', 'op-detail', 'forecast', 'machines', 'questions-list',
      'docs-list', 'history-list']) {
      expect(screen.getByTestId(id)).toBeTruthy();
    }
    expect(stage(container)).toBe('done');
    // Четыре вкладки вместо шести: прогноз лежит на «Маршруте», история на «Изменениях»
    const tabIds = [...screen.getByTestId('screen-tabs').querySelectorAll('button')].map((b) => b.dataset.testid);
    expect(tabIds).toEqual(['tab-run', 'tab-route', 'tab-changes', 'tab-docs']);
    const screenOf = (sel: string) => container.querySelector(sel)?.closest('.screen') as HTMLElement;
    // Экраны: виден один; вкладка «Маршрут» показывает маршрут с прогнозом и прячет расчёт
    expect(screenOf('#route-block').hidden).toBe(true);
    fireEvent.click(screen.getByTestId('tab-route'));
    expect(screenOf('#route-block').hidden).toBe(false);
    expect(screenOf('#forecast-block')).toBe(screenOf('#route-block'));
    expect((container.querySelector('#forecast-block') as HTMLElement).hidden).toBe(false);
    expect((container.querySelector('#hero') as HTMLElement).hidden).toBe(true);
    expect(container.querySelector('main #hero')).toBeTruthy();
    // «Изменения»: результат, условия и история на одном экране, результат первым
    fireEvent.click(screen.getByTestId('tab-changes'));
    const changes = screenOf('#diff-block');
    expect(changes.hidden).toBe(false);
    expect([...changes.children].map((el) => el.id)).toEqual(['diff-block', 'cond-block', 'history-block']);
    expect(screenOf('#history-block')).toBe(changes);
  });

  it('?mock=fail: расчёт падает на A4, сцена остановлена, кнопка снова активна', async () => {
    window.history.replaceState(null, '', '/v/app/?mock=fail');
    const { container } = render(<App />);
    await waitFor(() => expect(stage(container)).toBe('done'));
    fireEvent.click(runButton());
    await waitFor(() => expect(stage(container)).toBe('running'));
    expect(runButton().disabled).toBe(true);
    await waitFor(() => expect(stage(container)).toBe('failed'), { timeout: 10_000 });
    expect(runButton().disabled).toBe(false);
    expect(bannerText()).toContain('A4');
  }, 15_000);
});

describe('App на поддельном сервере', () => {
  beforeEach(() => { window.history.replaceState(null, '', '/v/app/'); });

  it('done с run_id, но прогон не загрузился: сцена остановлена, таймер стоит', async () => {
    server((path) => {
      if (path === '/api/jobs/j1') return json(job('done', { run_id: 'R1' }));
      if (path === '/api/runs/R1') return new Response('oops', { status: 500 });
      return undefined;
    });
    const { container } = render(<App />);
    await waitFor(() => expect(stage(container)).toBe('empty'));
    fireEvent.click(runButton());
    await waitFor(() => expect(stage(container)).toBe('failed'));
    expect(runButton().disabled).toBe(false);
    expect(bannerText()).toContain('результат не загрузился');
    const timer = screen.getByTestId('timer').textContent;
    await act(() => sleep(300));
    expect(screen.getByTestId('timer').textContent).toBe(timer);
  });

  it('ошибка расчёта остаётся в баннере, даже если история потом недоступна', async () => {
    let historyCalls = 0;
    server((path) => {
      if (path === '/api/runs') {
        historyCalls += 1;
        return historyCalls === 1 ? json([]) : Promise.reject(new TypeError('Failed to fetch'));
      }
      if (path === '/api/jobs/j1') return json(job('failed', { error: 'A4: нет станка', stderr_tail: 'Traceback' }));
      return undefined;
    });
    const { container } = render(<App />);
    await waitFor(() => expect(stage(container)).toBe('empty'));
    fireEvent.click(runButton());
    await waitFor(() => expect(stage(container)).toBe('failed'));
    await waitFor(() => expect(historyCalls).toBe(2));
    expect(bannerText()).toContain('A4: нет станка');
    expect(bannerText()).not.toContain('История недоступна');
    expect(screen.getByText('Подробности')).toBeTruthy();
  });

  it('задача не найдена (404): расчёт останавливается сразу, без повторов', async () => {
    const calls = server((path) => (
      path === '/api/jobs/j1' ? json({ error: 'Задача j1 не найдена' }, 404) : undefined
    ));
    const { container } = render(<App />);
    await waitFor(() => expect(stage(container)).toBe('empty'));
    fireEvent.click(runButton());
    await waitFor(() => expect(stage(container)).toBe('failed'));
    expect(bannerText()).toContain('Задача j1 не найдена');
    expect(bannerText()).not.toContain('Сервер не отвечает');
    expect(calls.filter((c) => c.endsWith('/api/jobs/j1'))).toHaveLength(1);
  });

  it('сервер недоступен при опросе: после шести промахов расчёт остановлен', async () => {
    server((path) => (path === '/api/jobs/j1' ? Promise.reject(new TypeError('Failed to fetch')) : undefined));
    const { container } = render(<App />);
    await waitFor(() => expect(stage(container)).toBe('empty'));
    fireEvent.click(runButton());
    await waitFor(() => expect(stage(container)).toBe('failed'), { timeout: 5000 });
    expect(bannerText()).toContain('Сервер не отвечает: Failed to fetch');
    expect(runButton().disabled).toBe(false);
  });

  it('прогон, открытый до «Рассчитать», не подменяет живой расчёт', async () => {
    const calls = server(async (path) => {
      if (path === '/api/runs') return json([listItem(base)]);
      if (path === `/api/runs/${base.id}`) { await sleep(500); return json(base); }
      if (path === '/api/jobs/j1') return json(job('running'));
      return undefined;
    });
    const { container } = render(<App />);
    await waitFor(() => expect(calls).toContain(`GET /api/runs/${base.id}`));
    fireEvent.click(runButton());
    await waitFor(() => expect(stage(container)).toBe('running'));
    await act(() => sleep(700));
    expect(stage(container)).toBe('running');
    expect(runButton().disabled).toBe(true);
  });

  it('битый #run= не вешает страницу: открывается последний прогон', async () => {
    window.history.replaceState(null, '', '/v/app/#run=%E0%A4%A');
    server((path) => {
      if (path === '/api/runs') return json([listItem(base)]);
      if (path === `/api/runs/${base.id}`) return json(base);
      return undefined;
    });
    const { container } = render(<App />);
    await waitFor(() => expect(stage(container)).toBe('done'));
  });

  it('экран из адреса сохраняется в адресе, клавиша 1 переключает на «Расчёт»', async () => {
    window.history.replaceState(null, '', `/v/app/#run=${encodeURIComponent(base.id)}&screen=docs`);
    server((path) => {
      if (path === '/api/runs') return json([listItem(base)]);
      if (path === `/api/runs/${base.id}`) return json(base);
      return undefined;
    });
    const { container } = render(<App />);
    await waitFor(() => expect(stage(container)).toBe('done'));
    expect(container.querySelector('main')?.dataset.screen).toBe('docs');
    expect(location.hash).toContain('screen=docs');
    fireEvent.keyDown(window, { key: '1' });
    expect(container.querySelector('main')?.dataset.screen).toBe('run');
    expect(location.hash).toContain('screen=run');
    // Вкладок четыре: клавиша 4 ведёт на «Документы», 5 ничего не меняет
    fireEvent.keyDown(window, { key: '4' });
    expect(container.querySelector('main')?.dataset.screen).toBe('docs');
    fireEvent.keyDown(window, { key: '5' });
    expect(container.querySelector('main')?.dataset.screen).toBe('docs');
    fireEvent.keyDown(window, { key: 'ArrowLeft' });
    expect(container.querySelector('main')?.dataset.screen).toBe('changes');
  });

  it('старые адреса screen=forecast и screen=history ведут на «Маршрут» и «Изменения»', async () => {
    window.history.replaceState(null, '', `/v/app/#run=${encodeURIComponent(base.id)}&screen=forecast`);
    server((path) => {
      if (path === '/api/runs') return json([listItem(base)]);
      if (path === `/api/runs/${base.id}`) return json(base);
      return undefined;
    });
    const { container } = render(<App />);
    await waitFor(() => expect(stage(container)).toBe('done'));
    expect(container.querySelector('main')?.dataset.screen).toBe('route');
    expect(location.hash).toContain('screen=route');
    act(() => {
      window.history.replaceState(null, '', `/v/app/#run=${encodeURIComponent(base.id)}&screen=history`);
      window.dispatchEvent(new HashChangeEvent('hashchange'));
    });
    expect(container.querySelector('main')?.dataset.screen).toBe('changes');
    expect(location.hash).toContain('screen=changes');
  });

  it('неверный прогон в адресе: открывается последний, экран не пустой', async () => {
    window.history.replaceState(null, '', '/v/app/#run=nope&screen=route');
    server((path) => {
      if (path === '/api/runs') return json([listItem(base)]);
      if (path === `/api/runs/${base.id}`) return json(base);
      return undefined;
    });
    const { container } = render(<App />);
    await waitFor(() => expect(stage(container)).toBe('done'));
    expect(container.querySelector('main')?.dataset.screen).toBe('route');
    expect((container.querySelector('#route-block') as HTMLElement).hidden).toBe(false);
    expect(location.hash).toContain(`run=${encodeURIComponent(base.id)}`);
  });

  it('недоступная вкладка из адреса (нет прогонов) уводит на «Расчёт»', async () => {
    window.history.replaceState(null, '', '/v/app/#screen=route');
    server(() => undefined);
    const { container } = render(<App />);
    await waitFor(() => expect(stage(container)).toBe('empty'));
    await waitFor(() => expect(container.querySelector('main')?.dataset.screen).toBe('run'));
  });

  it('сравнение двух прогонов открывает экран «Изменения» с результатом', async () => {
    const plain = { ...base, diff: null } as RunSummary;
    server((path) => {
      if (path === '/api/runs') return json([listItem(rerun), listItem(base)]);
      if (path.startsWith('/api/runs/') && path.includes('/compare/')) return json(rerun.diff);
      if (path.startsWith('/api/runs/')) return json(plain);
      return undefined;
    });
    const { container } = render(<App />);
    await waitFor(() => expect(stage(container)).toBe('done'));
    expect((container.querySelector('#diff-block') as HTMLElement).hidden).toBe(true);
    // История лежит внизу «Изменений»
    fireEvent.click(screen.getByTestId('tab-changes'));
    for (const btn of screen.getAllByRole('button', { name: /Выбрать для сравнения/ })) fireEvent.click(btn);
    fireEvent.click(screen.getByTestId('compare-button'));
    await waitFor(() => expect(container.querySelector('main')?.dataset.screen).toBe('changes'));
    expect((container.querySelector('#diff-block') as HTMLElement).hidden).toBe(false);
    // Результат сравнения стоит над историей: экран прокручивается к нему
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
  });

  it('после размонтирования опрос задачи прекращается', async () => {
    const calls = server((path) => (path === '/api/jobs/j1' ? json(job('running')) : undefined));
    const { container, unmount } = render(<App />);
    await waitFor(() => expect(stage(container)).toBe('empty'));
    fireEvent.click(runButton());
    await waitFor(() => expect(calls.filter((c) => c.endsWith('/api/jobs/j1')).length).toBeGreaterThan(0));
    unmount();
    const polled = calls.filter((c) => c.endsWith('/api/jobs/j1')).length;
    await sleep(800);
    expect(calls.filter((c) => c.endsWith('/api/jobs/j1')).length).toBeLessThanOrEqual(polled + 1);
  });
});

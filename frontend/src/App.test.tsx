// Окно целиком на образцах (?mock): один выбранный объект связывает навигатор, таблицы и «Свойства»;
// сценарии проверки открывают доказательство; расчёт и перезапуск идут в том же окне.

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import App from './App';

const dockTab = (id: string) => within(screen.getByTestId('dock-tabs')).getByTestId(`tab-${id}`);
const ready = async () => {
  await waitFor(() => expect(screen.getByTestId('navigator')).toBeTruthy(), { timeout: 4000 });
  await waitFor(() => expect(screen.getByTestId('route-tab')).toBeTruthy(), { timeout: 4000 });
};

describe('App: одно окно', () => {
  beforeEach(() => {
    localStorage.clear();
    window.history.replaceState(null, '', '/?mock=1');
    delete document.documentElement.dataset.theme;
    document.documentElement.style.zoom = '';
  });
  afterEach(() => cleanup());

  it('открывает последний прогон: навигатор, маршрут, свойства, строка состояния с агентами', async () => {
    render(<App />);
    await ready();
    // Последний прогон образцов — перезапуск: окно сразу выбирает перенесённую операцию
    expect(screen.getByTestId('inspector').dataset.kind).toBe('op');
    expect(screen.getByTestId('statusbar').textContent).toContain('Деталь');
    expect(screen.getByTestId('agent-chain').textContent).toContain('готово 6 из 6');
    expect(dockTab('route').getAttribute('aria-selected')).toBe('true');
  });

  it('выбор операции в таблице показывает её в «Свойствах» и отмечает в навигаторе', async () => {
    render(<App />);
    await ready();
    const row = screen.getByTestId('route-tab').querySelector<HTMLElement>('tbody tr')!;
    fireEvent.click(row);
    expect(row.getAttribute('aria-selected')).toBe('true');
    expect(screen.getByTestId('inspector').dataset.kind).toBe('op');
    const picked = screen.getByTestId('navigator').querySelector('[aria-selected="true"]');
    expect(picked?.textContent).toContain(row.querySelector('td')!.textContent);
  });

  it('вкладки таблиц переключаются щелчком и цифрами; Esc возвращает выбор к детали', async () => {
    render(<App />);
    await ready();
    fireEvent.click(dockTab('reqs'));
    expect(screen.getByTestId('reqs-tab')).toBeTruthy();
    fireEvent.keyDown(window, { key: '4' });
    expect(screen.getByTestId('machines-tab')).toBeTruthy();
    fireEvent.click(screen.getByTestId('machines-tab').querySelector<HTMLElement>('tbody tr')!);
    expect(screen.getByTestId('inspector').dataset.kind).toBe('machine');
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.getByTestId('inspector').dataset.kind).toBe('part');
  });

  it('«Модель» и «Вибрации» закрываются крестиком и открываются снова: модель — выбором объекта, вибрации — из навигатора', async () => {
    render(<App />);
    await ready();
    const center = () => within(screen.getByTestId('center-tabs'));
    fireEvent.click(center().getByTestId('tab-close-model'));
    expect(center().queryByTestId('tab-model')).toBeNull();
    expect(center().getByTestId('tab-vibro').getAttribute('aria-selected')).toBe('true');
    fireEvent.click(center().getByTestId('tab-close-vibro'));
    expect(screen.getByTestId('center-empty')).toBeTruthy();
    const vibroRow = [...screen.getByTestId('navigator').querySelectorAll<HTMLElement>('[role="treeitem"]')]
      .find((b) => b.textContent?.includes('Вибрации шпинделя'));
    fireEvent.click(vibroRow!);
    expect(center().getByTestId('tab-vibro').getAttribute('aria-selected')).toBe('true');
    const partRow = screen.getByTestId('navigator').querySelector<HTMLElement>('[role="treeitem"]');
    fireEvent.click(partRow!);
    expect(center().getByTestId('tab-model').getAttribute('aria-selected')).toBe('true');
  });

  it('документы открываются вкладками рядом с моделью и закрываются крестиком, как файлы в редакторе', async () => {
    render(<App />);
    await ready();
    const center = within(screen.getByTestId('center-tabs'));
    const closers = () => screen.getByTestId('center-tabs').querySelectorAll<HTMLElement>('[data-testid^="tab-close-doc:"]');
    // Документы открываются из дерева: «Документы» → «Комплект ТД» (первая вкладка) → его раздел (вторая)
    const tree = screen.getByTestId('navigator');
    fireEvent.click(within(tree).getByRole('treeitem', { name: /^Документы/ }));
    fireEvent.click(within(tree).getByRole('treeitem', { name: /^Комплект ТД/ }));
    const open = [...tree.querySelectorAll<HTMLElement>('[role="treeitem"][title^="Раздел комплекта ТД"]')];
    expect(open.length).toBeGreaterThan(1);
    fireEvent.click(open[0]);
    // Повторное открытие второй вкладки не добавляет
    fireEvent.click(open[0]);
    expect(closers().length).toBe(2);
    const tabs = () => [...screen.getByTestId('center-tabs').querySelectorAll<HTMLElement>('[data-testid^="tab-doc:"]')];
    expect(tabs()[1].getAttribute('aria-selected')).toBe('true');
    expect(center.getByTestId('docs-close-all')).toBeTruthy();
    // Закрыта показанная вкладка — открыта соседняя; закрыта последняя — снова модель
    fireEvent.click(closers()[1]);
    expect(tabs().length).toBe(1);
    expect(tabs()[0].getAttribute('aria-selected')).toBe('true');
    fireEvent.click(closers()[0]);
    expect(tabs().length).toBe(0);
    expect(center.getByTestId('tab-model').getAttribute('aria-selected')).toBe('true');
    expect(screen.getByTestId('inspector').dataset.kind).toBe('part');
  });

  it('поиск по коду (Ctrl+K) выбирает объект', async () => {
    render(<App />);
    await ready();
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
    const input = screen.getByTestId('palette-input');
    fireEvent.change(input, { target: { value: 'M02' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(screen.queryByTestId('palette')).toBeNull();
    expect(screen.getByTestId('inspector').dataset.kind).toBe('machine');
  });

  it('меню «Вид»: тема и масштаб меняются и запоминаются, Esc закрывает меню', async () => {
    render(<App />);
    await ready();
    fireEvent.click(screen.getByTestId('view-menu-open'));
    fireEvent.click(screen.getByTestId('theme-dark'));
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(localStorage.getItem('cncplan-theme')).toBe('dark');
    fireEvent.click(screen.getByTestId('scale-up'));
    fireEvent.click(screen.getByTestId('scale-up'));
    expect(screen.getByTestId('scale-value').textContent).toBe('120 %');
    expect(document.documentElement.style.zoom).toBe('1.2');
    expect(localStorage.getItem('cncplan-scale')).toBe('120');
    fireEvent.click(screen.getByTestId('scale-reset'));
    expect(document.documentElement.style.zoom).toBe('');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByTestId('view-menu')).toBeNull();
  });

  it('перезапуск с выключенным станком: журнал во время расчёта, затем «Изменения» с результатом', async () => {
    render(<App />);
    await ready();
    fireEvent.click(dockTab('changes'));
    const toggle = await waitFor(() => screen.getAllByTestId(/^machine-toggle-/).find((el) => (el as HTMLInputElement).checked)!);
    fireEvent.click(toggle);
    fireEvent.click(screen.getByTestId('rerun-button'));
    await waitFor(() => expect(screen.getByTestId('log-tab')).toBeTruthy(), { timeout: 4000 });
    await waitFor(() => expect(screen.getByTestId('diff-view')).toBeTruthy(), { timeout: 15000 });
    expect(dockTab('changes').getAttribute('aria-selected')).toBe('true');
    expect(screen.getByTestId('banner').hasAttribute('hidden')).toBe(true);
  }, 20000);
});

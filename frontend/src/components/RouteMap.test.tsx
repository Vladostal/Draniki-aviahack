// Тесты маршрута и выбранной операции на образце перезапуска (M02 выключен, 8 операций ушли на M01)
// и на его копии с заблокированной позицией (как в прогоне с удалённой строкой A06_01).

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import rerunSample from '../mock/mock-rerun.json';
import type { Question, RouteOp, RunSummary } from '../types';
import { RouteMap } from './RouteMap';
import { OpDetail } from './OpDetail';

const run = rerunSample as unknown as RunSummary;

/** Тексты отдельных элементов строки фактов (ui.Facts), пробелы нормализованы. */
const facts = (el: Element | null | undefined) => [...(el?.querySelectorAll(':scope > .fact') ?? [])]
  .map((f) => f.textContent?.replace(/\s+/g, ' ').trim());

/** Заблокированная позиция без кода, станка и времени (как поз. 060 при удалённой строке A06_01.T05). */
const blockedOp: RouteOp = {
  ...run.route!.ops[5], op_code: null, seq: '060', name: '', status: 'blocked', machine_id: null, t_batch: null,
  risk_effect: null, reason_code: 'RESOURCE_MISSING', candidates: [],
};
const blockedRun: RunSummary = {
  ...run, route: { ...run.route!, batch_size: 50, total_planned_minutes: 1007, ops: run.route!.ops.map((o, i) => (i === 5 ? blockedOp : o)) },
};
const question: Question = {
  qid: 'A3-unsupported:F005', origin_agent: 'A3', severity: 'blocker', affected_ops: ['060'],
  text: '060 Элемент H04: нет строки справочника.', default_assumed: null,
  what_to_clarify: 'Вернуть строки справочников или указать замену: в A06_01 нет оснастки T05 (переход P60A, OP60).',
};

describe('RouteMap', () => {
  afterEach(cleanup);

  it('дорожки станков, призраки выключенного M02 и строка под заголовком', () => {
    const { container } = render(<RouteMap run={run} selectedOp="OP10" onSelectOp={() => {}} />);
    const ids = [...container.querySelectorAll('.r-lane-id')].map((t) => t.textContent);
    expect(ids).toEqual(['M01', 'M02', 'M03', 'Q01', 'LOG01']);
    expect(container.querySelectorAll('.r-lane.off')).toHaveLength(1);
    expect(container.querySelector('.r-off')?.textContent).toBe('выключен');
    expect(container.querySelectorAll('.r-ghost')).toHaveLength(8);
    expect(container.querySelectorAll('.r-g')).toHaveLength(10);
    // Заголовка нет (вкладка подчёркнута в шапке): строка-итог отдельными фактами, без «;» и запятых
    expect(container.querySelector('h2')).toBeNull();
    expect(facts(container.querySelector('#route-line'))).toEqual(['10 операций', '3 рабочих места', 'Партия 24 шт', '545,6 мин на партию']);
    // Самый длинный столбик (OP80, 124 мин) выделен, подпись — с десятичной запятой
    const hi = container.querySelectorAll('.r-bar.hi');
    expect(hi).toHaveLength(1);
    expect(screen.getByTestId('route-op-OP10').textContent).toContain('91,6');
    expect(screen.getByTestId('route-op-OP10').getAttribute('aria-pressed')).toBe('true');
    expect(container.querySelector('.r-sel')).toBeTruthy();
    expect(container.querySelector('.r-col-hi')).toBeTruthy();
    expect(container.querySelector('.r-path.draw')?.getAttribute('d')).toMatch(/^M [\d.]+ [\d.]+ C /);
  });

  it('операция выбирается щелчком, Enter и Пробелом', () => {
    const onSelect = vi.fn();
    render(<RouteMap run={run} selectedOp={null} onSelectOp={onSelect} />);
    fireEvent.click(screen.getByTestId('route-op-OP20'));
    fireEvent.keyDown(screen.getByTestId('route-op-OP30'), { key: 'Enter' });
    fireEvent.keyDown(screen.getByTestId('route-op-OP40'), { key: ' ' });
    fireEvent.keyDown(screen.getByTestId('route-op-OP50'), { key: 'a' });
    expect(onSelect.mock.calls.map((c) => c[0])).toEqual(['OP20', 'OP30', 'OP40']);
  });

  it('←/→ на узле выбирают соседнюю операцию, переводят фокус и не переключают экран', () => {
    const onSelect = vi.fn();
    const onWindowKey = vi.fn();
    window.addEventListener('keydown', onWindowKey);
    render(<RouteMap run={run} selectedOp="OP20" onSelectOp={onSelect} />);
    fireEvent.keyDown(screen.getByTestId('route-op-OP20'), { key: 'ArrowRight' });
    expect(document.activeElement).toBe(screen.getByTestId('route-op-OP25'));
    fireEvent.keyDown(screen.getByTestId('route-op-OP10'), { key: 'ArrowLeft' });
    window.removeEventListener('keydown', onWindowKey);
    // У первой операции ← остаётся на ней же; до обработчика экранов на window событие не доходит
    expect(onSelect.mock.calls.map((c) => c[0])).toEqual(['OP25', 'OP10']);
    expect(onWindowKey).not.toHaveBeenCalled();
  });

  it('заблокированная позиция: без столбика, на дорожке «нет», в строке-итоге отдельно', () => {
    const { container } = render(<RouteMap run={blockedRun} selectedOp={null} onSelectOp={() => {}} />);
    const g = screen.getByTestId('route-op-seq-060');
    expect(g.querySelector('.r-bar')).toBeNull();
    expect(g.querySelector('.r-val')).toBeNull();
    expect(container.querySelectorAll('.r-bar')).toHaveLength(9);
    expect(container.querySelector('.r-lane-id.none')?.textContent).toBe('нет');
    expect(facts(container.querySelector('#route-line')))
      // Партия с заблокированной операцией не будет изготовлена: сумму назначенных операций за время партии не выдаём
      .toEqual(['9 операций', '3 рабочих места', '1 операция не назначена', 'Партия 50 шт', 'Время на партию не определено']);
  });
});

describe('RouteMap compact', () => {
  afterEach(cleanup);

  it('компактная схема ниже полной, узлы и подписи станков те же', () => {
    const height = (el: Element) => Number(el.querySelector('svg')?.getAttribute('viewBox')?.split(' ')[3]);
    const full = render(<RouteMap run={run} selectedOp="OP10" onSelectOp={() => {}} />).container;
    const fullH = height(full);
    const fullNodes = full.querySelectorAll('.r-node').length;
    cleanup();
    const compact = render(<RouteMap run={run} selectedOp="OP10" onSelectOp={() => {}} compact />).container;
    expect(height(compact)).toBeLessThan(fullH * 0.8);
    expect(compact.querySelectorAll('.r-node').length).toBe(fullNodes);
    expect(compact.querySelector('#route')?.className).toContain('compact');
    expect(compact.querySelector('#route-line')).toBeNull();
    expect([...compact.querySelectorAll('.r-lane-id')].map((t) => t.textContent)).toContain('M01');
  });
});

describe('OpDetail', () => {
  afterEach(cleanup);

  it('кандидаты: выбранный первым с риском, исключённый — одним словом, недопущенные A05 — строкой', () => {
    const op = run.route!.ops[0];
    const { container } = render(<OpDetail op={op} />);
    expect(container.querySelector('.od-code')?.textContent).toBe('OP10');
    const cands = [...container.querySelectorAll('.cand')].map((c) => c.className);
    expect(cands).toEqual(['cand chosen', 'cand rejected']);
    // Уровень и оценка риска — отдельными строками
    expect([...container.querySelectorAll('.cand.chosen .cand-d')].map((p) => p.textContent)).toEqual(['Низкий риск', '3,0 × 10⁻⁷']);
    // Выключенный станок: без риска и без сырого «A05_01.available = no»
    expect([...container.querySelectorAll('.cand.rejected .cand-d')].map((p) => p.textContent)).toEqual(['выключен']);
    expect(facts(container.querySelector('.cands-skip'))).toEqual(['Не допущены справочником A05', 'LOG01', 'M03', 'Q01']);
    // «Замены нет: M01 (…); исключены: M02 — …» → одна короткая строка, исключённые видны карточками
    expect([...screen.getByTestId('risk-effect').querySelectorAll('.od-why')].map((p) => p.textContent))
      .toEqual(['Единственный допустимый станок M01']);
    expect(facts(container.querySelector('.od-meta'))).toEqual(['M01', '91,6 мин на партию']);
  });

  it('единственный допущенный станок без пояснения A3 — словами, без строки «допустим»', () => {
    const op = run.route!.ops.find((o) => o.op_code === 'OP80')!;
    const { container } = render(<OpDetail op={{ ...op, risk_effect: null }} />);
    expect(screen.getByTestId('risk-effect').textContent).toBe('A05 допускает для OP80 только этот станок');
    expect(container.querySelector('.cand.chosen .cand-d')).toBeNull();
    expect(container.textContent).not.toContain('не записано');
  });

  it('без операции — пустой блок; заблокированная — что уточнить из вопроса, без сырого кода', () => {
    const { container, rerender } = render(<OpDetail op={null} />);
    expect(screen.getByTestId('op-detail').childElementCount).toBe(0);
    rerender(<OpDetail op={blockedOp} questions={[question]} />);
    expect(container.querySelector('.od-code')?.textContent).toBe('поз. 060');
    expect(container.querySelector('.od-name')?.textContent).toBe('Операция не назначена');
    expect(facts(container.querySelector('.od-meta'))).toEqual(['Нет станка', 'Заблокирована', 'Нет строки справочника']);
    expect([...screen.getByTestId('risk-effect').querySelectorAll('.od-why')].map((p) => p.textContent))
      .toEqual(['Вернуть строки справочников или указать замену', 'В A06_01 нет оснастки T05 (переход P60A, OP60)']);
    expect(container.textContent).not.toContain('RESOURCE_MISSING');
    expect(container.querySelector('[data-testid="candidates"]')).toBeNull();
    // Название от A3 с причиной через «: » — название и причина отдельно
    rerender(<OpDetail op={{ ...blockedOp, name: 'Элемент H04 (сквозное отверстие): нет строки справочника' }} />);
    expect(container.querySelector('.od-name')?.textContent).toBe('Элемент H04 (сквозное отверстие)');
    expect(facts(container.querySelector('.od-meta'))).toEqual(['Нет станка', 'Заблокирована', 'Нет строки справочника']);
  });
});

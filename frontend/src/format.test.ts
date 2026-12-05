// Тесты форматтеров: десятичная запятая, риск со степенью, русские формы, состояния агентов, дорожки маршрута.

import { describe, expect, it } from 'vitest';
import {
  agentName, agentSub, announceAgents, arrowParts, cap, collectChanges, docFileLabel, docKindClass, docLabel, factorValue,
  fieldValue, fixed, ghostMoves, moment, num, questionParts, reasonRu, sortDocs,
  opKey, opLabel, opShort, pendingFromRun, plural, risk, riskParts, routeLanes, ruText, runTime, seconds,
  sortCandidates, statesFromEvents, statesFromRun, textLines, toggleMachine,
} from './format';
import rerunSample from './mock/mock-rerun.json';
import type { JobEvent, RunSummary } from './types';

const rerun = rerunSample as unknown as RunSummary;
/** Неразрывный пробел-разделитель тысяч в ru-RU заменяем обычным, чтобы сравнивать строки. */
const plain = (s: string) => s.replace(/[  ]/g, ' ');

describe('числа', () => {
  it('десятичная запятая и прочерк для пустого', () => {
    expect(num(1.5)).toBe('1,5');
    expect(num(545.64, 1)).toBe('545,6');
    expect(plain(num(1234.5))).toBe('1 234,5');
    expect(num(null)).toBe('–');
    expect(num(undefined)).toBe('–');
    expect(fixed(1, 2)).toBe('1,00');
    expect(fixed(0.1461, 2)).toBe('0,15');
  });

  it('разделитель тысяч везде один: неразрывный пробел U+00A0 (в Onest нет узкого U+202F), минус — «−»', () => {
    for (const s of [num(1007, 0), num(12345.6), fixed(1234, 1), seconds(1234.5)]) {
      expect(s).not.toMatch(/[\u202f\u2009\u2007 ]/);
      expect(s).toMatch(/\d\u00a0\d/);
    }
    expect(num(1007, 0)).toBe('1\u00a0007');
    expect(num(999, 0)).toBe('999');
    expect(num(-12.5)).toBe('−12,5');
  });

  it('секунды', () => {
    expect(seconds(1.57)).toBe('1,57');
    expect(seconds(12.345)).toBe('12,3');
    expect(seconds(0.003)).toBe('<0,01');
    expect(seconds(null)).toBe('–');
  });

  it('риск: степень десяти меньше 0,001', () => {
    expect(risk(3e-7)).toBe('3,0 × 10⁻⁷');
    expect(risk(1.3e-7)).toBe('1,3 × 10⁻⁷');
    expect(riskParts(3e-7)).toEqual({ mantissa: '3,0', exponent: '−7' });
    expect(risk(0.05)).toBe('0,05');
    expect(risk(0.1234)).toBe('0,123');
    expect(risk(0)).toBe('0');
    expect(risk(null)).toBe('–');
    expect(riskParts(0.5)).toEqual({ mantissa: '0,5', exponent: null });
  });

  it('значение признака', () => {
    expect(factorValue(0.12345)).toBe('0,123');
    expect(factorValue(42.37)).toBe('42,4');
    expect(factorValue(512.6)).toBe('513');
    expect(factorValue(null)).toBe('–');
  });

  it('значение признака с единицей по ключу', () => {
    expect(factorValue(0.625, 'share_run_24h')).toBe('63 %');
    expect(factorValue(2.98, 'vib_max_24h')).toBe('2,98 мм/с');
    expect(factorValue(34.995, 'load_mean_24h')).toBe('35 %');
    expect(factorValue(336, 'hours_since_maint')).toBe('336 ч');
    expect(factorValue(1.2, 'vib_ratio_7d')).toBe('1,2');
    expect(factorValue(3, 'warn_sum_24h')).toBe('3');
  });
});

describe('текст бэкенда', () => {
  it('длинное тире на экране заменено коротким', () => {
    expect(ruText('FX01 — Тиски; для остальных — середина')).toBe('FX01 – Тиски; для остальных – середина');
    expect(ruText('чистовая: n — 2/3, F — 1/3 диапазона')).toBe('чистовая: n – 2/3, F – 1/3 диапазона');
  });

  it('e-нотация, запятая и уровни по-русски', () => {
    expect(ruText('M01 2.1e-07 (low)')).toBe('M01 2,1 × 10⁻⁷ (низкий)');
    expect(ruText('Ø6.6 мм, риск 0.05 medium')).toBe('Ø6,6 мм, риск 0,05 средний');
    expect(ruText('Ra_макс 1.6. Диаметр 10.0;')).toBe('Ra_макс 1,6. Диаметр 10,0;');
  });

  it('даты и ключи справочников не трогает', () => {
    expect(ruText('прогноз 28.11.2026 09:00')).toBe('прогноз 28.11.2026 09:00');
    expect(ruText('A05_01.M02.available')).toBe('A05_01.M02.available');
    expect(ruText(null)).toBe('');
  });

  it('textLines: текст бэкенда короткими строками по «; » и «: » вне скобок', () => {
    expect(textLines('Элемент H04: нет строки справочника.')).toEqual(['Элемент H04', 'Нет строки справочника']);
    expect(textLines('Причина: в A06_01 нет оснастки T05; требуется Ø10 [10; 10.015].'))
      .toEqual(['Причина', 'В A06_01 нет оснастки T05', 'Требуется Ø10 [10; 10,015]']);
    expect(textLines('выбран M01 (U04: на одном месте): оценка A6 M03 2.0e-07 меньше'))
      .toEqual(['Выбран M01 (U04: на одном месте)', 'Оценка A6 M03 2,0 × 10⁻⁷ меньше']);
    expect(textLines('Прогноз на 28.11.2026 09:00')).toEqual(['Прогноз на 28.11.2026 09:00']);
    expect(textLines('Нет оснастки Ø10. Требования A02: RQ-25.')).toEqual(['Нет оснастки Ø10', 'Требования A02', 'RQ-25']);
    expect(textLines(null)).toEqual([]);
    expect(cap('есть блокировки')).toBe('Есть блокировки');
    expect(cap('')).toBe('');
  });

  it('стрелка «было → стало» делит подпись', () => {
    expect(arrowParts('A05_01 M02.available: «yes» → «no»')).toEqual(['A05_01 M02.available: «yes»', '«no»']);
  });

  it('значение поля diff', () => {
    expect(fieldValue('t_batch', 91.6)).toBe('91,6');
    expect(fieldValue('status', 'blocked')).toBe('заблокирована');
    expect(fieldValue('requirement_ids', ['RQ-1', 'RQ-2'])).toBe('RQ-1 RQ-2');
    expect(fieldValue('requirement_ids', [])).toBe('–');
    expect(fieldValue('reason_code', null)).toBe('–');
  });

  it('русские формы', () => {
    const f = ['операция', 'операции', 'операций'] as const;
    expect([1, 2, 4, 5, 11, 12, 14, 21, 22, 25, 101, 112].map((n) => plural(n, f))).toEqual([
      'операция', 'операции', 'операции', 'операций', 'операций', 'операций', 'операций',
      'операция', 'операции', 'операций', 'операция', 'операций',
    ]);
  });

  it('моменты и время прогона', () => {
    expect(moment('2026-11-28T09:00:00+03:00')).toBe('28.11.2026 09:00');
    expect(moment(null)).toBe('–');
    expect(runTime({ id: '20261205T051539-c926cb50', created: null })).toBe('05.12 08:15:39');
    expect(runTime({ id: 'x', created: '2026-12-05T05:54:24+00:00' })).toBe('05.12 08:54:24');
  });
});

describe('операции', () => {
  it('ключи и подписи операции', () => {
    expect(opKey({ op_code: 'OP10', seq: '010' })).toBe('OP10');
    expect(opKey({ op_code: null, seq: '060' })).toBe('seq-060');
    expect(opLabel({ op_code: null, seq: '060' })).toBe('поз. 060');
    expect(opShort({ op_code: 'OP25', seq: '030' })).toBe('25');
  });

  it('кандидаты: выбран, допустим, выключенный станок, остальные', () => {
    const op = rerun.route!.ops.find((o) => o.op_code === 'OP40')!;
    expect(sortCandidates(op.candidates).map((c) => c.machine)).toEqual(['M01', 'M03', 'M02', 'LOG01', 'Q01']);
  });
});

describe('маршрут на образце перезапуска', () => {
  it('призрачные ходы: восемь операций ушли с M02 на M01', () => {
    const moves = ghostMoves(rerun);
    expect(moves).toHaveLength(8);
    expect(moves[0]).toEqual({ key: 'OP10', before: 'M02', after: 'M01' });
    expect(moves.every((m) => m.before === 'M02' && m.after === 'M01')).toBe(true);
  });

  it('дорожки в порядке A05_01, выключенный M02 остаётся', () => {
    expect(routeLanes(rerun)).toEqual(['M01', 'M02', 'M03', 'Q01', 'LOG01']);
  });

  it('дорожка «нет станка» для заблокированной операции', () => {
    const run = structuredClone(rerun);
    run.route!.ops[5] = { ...run.route!.ops[5], machine_id: null, status: 'blocked', candidates: [] };
    expect(routeLanes(run).at(-1)).toBeNull();
  });

  it('без diff призраков нет', () => {
    expect(ghostMoves({ diff: null })).toEqual([]);
  });
});

describe('состояния агентов', () => {
  const ts = (ms: number) => new Date(Date.UTC(2026, 11, 5, 5, 0, 0) + ms).toISOString();
  const events: JobEvent[] = [
    { ts: ts(0), agent: 'A1', kind: 'started' },
    { ts: ts(0), agent: 'A2', kind: 'started' },
    { ts: ts(0), agent: 'A6', kind: 'started' },
    { ts: ts(100), agent: 'A1', kind: 'output' },
    { ts: ts(120), agent: 'A2', kind: 'cache_hit' },
    { ts: ts(150), agent: 'A6', kind: 'output' },
    { ts: ts(200), agent: 'A3', kind: 'started', iteration: 1 },
    { ts: ts(210), agent: 'A3', kind: 'output' },
    { ts: ts(220), agent: 'A4', kind: 'started', iteration: 1 },
    { ts: ts(260), agent: 'A4', kind: 'replan', iteration: 1 },
    { ts: ts(270), agent: 'A3', kind: 'started', iteration: 2 },
    { ts: ts(280), agent: 'A3', kind: 'output' },
    { ts: ts(290), agent: 'A4', kind: 'started', iteration: 2 },
  ];

  it('итерации A3/A4 и петля', () => {
    const { st, loop } = statesFromEvents(events);
    expect(loop).toBe(true);
    expect(st.A1.st).toBe('done');
    expect(st.A2.st).toBe('cached');
    expect(st.A3).toMatchObject({ st: 'done', iter: 2 });
    expect(st.A4).toMatchObject({ st: 'running', iter: 2 });
    expect(st.A5.st).toBe('idle');
    expect(agentSub(st.A4)).toBe('итерация 2');
    expect(agentSub(st.A1)).toBe('0,10 с');
    expect(agentSub(st.A5)).toBe('ожидает');
  });

  it('петля по событию replan до второй итерации', () => {
    const { st, loop } = statesFromEvents(events.slice(0, 10));
    expect(loop).toBe(true);
    expect(st.A4.st).toBe('replan');
    expect(agentSub(st.A4)).toBe('вернул в A3');
  });

  it('пустой список — все ожидают', () => {
    const { st, loop } = statesFromEvents([]);
    expect(loop).toBe(false);
    expect(Object.values(st).every((s) => s.st === 'idle')).toBe(true);
  });

  it('готовый перезапуск: кэш, пересчёт, итерации из живого прогона', () => {
    // Старый сервер не замерял время пересчёта A1: seconds = null
    const agents = rerun.agents.map((a) => (a.agent === 'A1' ? { ...a, finished: null, seconds: null } : a));
    const { st, loop } = statesFromRun({ agents }, { A3: 2, A4: 2 });
    expect(st.A2.st).toBe('cached');
    expect(st.A1).toMatchObject({ st: 'done', recomputed: true });
    expect(agentSub(st.A1)).toBe('пересчитан');
    expect(st.A3.iter).toBe(2);
    expect(loop).toBe(true);
  });

  it('диктор объявляет только изменившихся агентов', () => {
    const first = announceAgents(statesFromEvents(events.slice(0, 3)), {});
    expect(first.text).toBe('A1 Нормативы: считает. A2 Геометрия: считает. A6 Риск ML: считает');
    const again = announceAgents(statesFromEvents(events.slice(0, 4)), first.words);
    expect(again.text).toBe('A1 Нормативы: готово');
  });
});

describe('коды и вопросы бэкенда по-русски', () => {
  it('выключенный станок без имени поля и английского «no»', () => {
    expect(ruText('M02: недоступен (A05_01.available = no)')).toBe('M02: выключен в A05_01');
  });

  it('причины по-русски, неизвестный код не показываем', () => {
    expect(reasonRu('RESOURCE_MISSING')).toBe('нет строки справочника');
    expect(reasonRu('NOT_ALLOWED_A05_02')).toBe('не предусмотрен справочником A05');
    expect(reasonRu('SOMETHING_NEW')).toBeNull();
    expect(reasonRu(null)).toBeNull();
    expect(fieldValue('reason_code', 'NOT_AVAILABLE')).toBe('станок выключен');
    expect(agentName('A3')).toBe('Маршрут');
  });

  it('вопрос технологу: без префикса уровня, суть отдельно, десятичная запятая', () => {
    const q = questionParts('[blocker] 060 Элемент H04 Ø10 [10; 10.015] не обработан. Причина: нет T05 в A06_01. Ø6.6');
    expect(q.severity).toBe('blocker');
    expect(q.head).toBe('060 Элемент H04 Ø10 [10; 10,015] не обработан');
    expect(q.rest).toBe('Причина: нет T05 в A06_01. Ø6,6');
    expect(questionParts('Режимы по середине диапазона.')).toEqual({ severity: null, head: 'Режимы по середине диапазона', rest: '' });
  });
});

describe('черновик изменений', () => {
  it('станок, партия, момент прогноза и удаление строки', () => {
    let pending = pendingFromRun(rerun);
    expect(pending.batch).toBe(String(rerun.route!.batch_size));
    pending = toggleMachine({ id: 'M01', available: true }, pending);
    pending = { ...pending, batch: '50', asOf: '29.11.2026 09:00', drop: 'A06_01.T05' };
    const c = collectChanges(rerun, pending);
    expect(c.set).toEqual(['A05_01.M01.available=no', 'order.batch_size=50']);
    expect(c.drop).toEqual(['A06_01.T05']);
    expect(c.asOf).toBe('2026-11-29T09:00:00+03:00');
    expect(c.labels).toEqual(['M01 выключен', 'партия 50 шт', 'прогноз 29.11.2026 09:00', 'удалить A06_01.T05']);
    expect(c.errors).toEqual([]);
  });

  it('повторное переключение снимает изменение', () => {
    const once = toggleMachine({ id: 'M02', available: false }, pendingFromRun(rerun));
    expect(once.machines).toEqual({ M02: true });
    expect(toggleMachine({ id: 'M02', available: false }, once).machines).toEqual({});
  });

  it('несуществующая дата и «9:00» вместо «09:00»', () => {
    for (const asOf of ['31.02.2026 09:00', '28.11.2026 25:00', '28.13.2026 09:00', '28.11.2026 09:60']) {
      const c = collectChanges(rerun, { machines: {}, batch: '', asOf, drop: '' });
      expect(c.invalid.asOf).toBe(true);
      expect(c.errors).toEqual(['Такой даты или времени нет']);
    }
    const same = moment(rerun.as_of).replace(/ 0(\d):/, ' $1:');
    expect(collectChanges(rerun, { machines: {}, batch: '', asOf: same, drop: '' }).labels).toEqual([]);
  });

  it('ошибки ввода', () => {
    const c = collectChanges(rerun, { machines: {}, batch: '0', asOf: '29-11-2026', drop: 'T05' });
    expect(c.invalid).toEqual({ batch: true, asOf: true, drop: true });
    expect(c.errors).toHaveLength(3);
    expect(c.labels).toEqual([]);
  });
});

describe('документы', () => {
  const doc = (kind: string, name: string, card_id: string | null) => ({ kind, name, card_id, url: `/runs/x/out/${name}` });

  it('заглушка заблокированной карты отмечена словом и классом', () => {
    const stub = doc('ОК-заглушка', 'ОК-060_ЗАБЛОКИРОВАНО.docx', 'ОК-060');
    expect(docLabel(stub)).toBe('ОК-060 заблокирована');
    expect(docKindClass(stub)).toBe('k-blocked');
    expect(docLabel(doc('ОК', 'ОК-070_OP75.docx', 'ОК-070'))).toBe('ОК-070');
    expect(docLabel(doc('КЭ', 'KE-070_OP60.pdf', 'ОК-070'))).toBe('КЭ к ОК-070');
    expect(docFileLabel('ОК-060_ЗАБЛОКИРОВАНО.docx')).toBe('ОК-060 заблокирована');
    expect(docFileLabel('Сводка_прогноза_A07_02.docx')).toBe('Сводка прогноза A07_02');
    expect(docKindClass(doc('A07_02', 'Сводка_прогноза_A07_02.docx', null))).toBe('');
  });

  it('карты по номеру, документы без номера на месте', () => {
    const list = [doc('HTML', 'Комплект.html', null), doc('ОК', 'b', 'ОК-070'), doc('ОК-заглушка', 'a', 'ОК-060'), doc('МК', 'm', 'МК')];
    expect(sortDocs(list).map((d) => d.card_id ?? d.kind)).toEqual(['HTML', 'МК', 'ОК-060', 'ОК-070']);
  });
});

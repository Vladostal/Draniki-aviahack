// Подписи рёбер графа: пересказ сводок агентов словами и множественное число.

import { describe, expect, it } from 'vitest';
import { edgeLabel, labelText, parseFacts, plural, refusalLabel } from './labels';

const FORMS = ['правило', 'правила', 'правил'] as const;

describe('graph/labels', () => {
  it('plural: 1, 2–4, 5–20, 21, 111', () => {
    expect([1, 2, 4, 5, 11, 14, 16, 21, 22, 111].map((n) => plural(n, FORMS))).toEqual([
      'правило', 'правила', 'правила', 'правил', 'правил', 'правил', 'правил', 'правило', 'правила', 'правил',
    ]);
  });

  it('parseFacts: пары «ключ: число»', () => {
    expect(parseFacts('операций: 10, заблокировано: 0, итерация: 1')).toEqual({ операций: 10, заблокировано: 0, итерация: 1 });
    expect(parseFacts('ОК: 8, отказов: 0')).toEqual({ ОК: 8, отказов: 0 });
  });

  it('сводки агентов словами, одной строкой; отдельные факты — кусками с отступом', () => {
    expect(labelText(edgeLabel('A1', 'правил: 16'))).toBe('16 правил');
    expect(labelText(edgeLabel('A2', 'элементов: 6, связей: 6'))).toBe('6 элементов');
    expect(labelText(edgeLabel('A6', 'M01 3.0e-07 (low); M02 1.3e-07 (low); M03 2.0e-07 (low)'))).toBe('риск низкий');
    expect(labelText(edgeLabel('A6', 'M01 3.0e-07 (low); M02 0.4 (high)'))).toBe('риск высокий, M02');
    expect(edgeLabel('A6', 'M01 3.0e-07 (low); M02 0.4 (high)')).toEqual([[{ text: 'риск высокий' }, { text: 'M02', num: true, gap: true }]]);
    expect(labelText(edgeLabel('A3', 'операций: 10, заблокировано: 1, итерация: 2'))).toBe('10 операций, 1 без станка');
    expect(edgeLabel('A3', 'операций: 10, заблокировано: 1')![0].map((p) => p.text).join('|')).toBe('10| операций|1| без станка');
    expect(labelText(edgeLabel('A3', 'операций: 10, заблокировано: 0, итерация: 1'))).toBe('10 операций');
    expect(labelText(edgeLabel('A4', 'ОК: 8, отказов: 0'))).toBe('8 операционных карт');
    expect(labelText(edgeLabel('A5', 'файлов: 14 в out/'))).toBe('14 файлов');
    for (const [a, sum] of [['A2', 'элементов: 6, связей: 6'], ['A3', 'операций: 9, заблокировано: 1'], ['A6', 'M01 1e-7 (low)']] as const) {
      expect(edgeLabel(a, sum)).toHaveLength(1);
    }
  });

  it('числа отдельным куском, незнакомая сводка — как есть, пустая — null', () => {
    expect(edgeLabel('A1', 'правил: 16')).toEqual([[{ text: '16', num: true }, { text: ' правил' }]]);
    expect(labelText(edgeLabel('A1', 'норм 3.5'))).toBe('норм 3,5');
    expect(edgeLabel('A1', null)).toBeNull();
  });

  it('обратное ребро: операция и станок, остальные — числом отдельной строкой', () => {
    expect(labelText(refusalLabel([{ op: 'OP50', machine: 'M03', reason_code: 'HOLDER_NOT_FOR_MACHINE' }])))
      .toBe('OP50 на M03, назад в маршрут');
    expect(labelText(refusalLabel([
      { op: 'OP50', machine: null, reason_code: null }, { op: 'OP60', machine: 'M01', reason_code: null },
    ]))).toBe('OP50, и ещё 1, назад в маршрут');
    expect(refusalLabel([
      { op: 'OP50', machine: null, reason_code: null }, { op: 'OP60', machine: 'M01', reason_code: null },
    ])).toHaveLength(3);
    expect(labelText(refusalLabel([]))).toBe('маршрут, на пересчёт');
  });
});

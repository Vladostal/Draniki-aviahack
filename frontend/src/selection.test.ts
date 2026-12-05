// Выбранный объект и связанное с ним: по данным прогона, без кодов конкретной детали.

import { describe, expect, it } from 'vitest';
import engJson from './mock/mock-engineering.json';
import { focusOf, sameSel, selExists, selKey } from './selection';
import type { Engineering } from './types';

const eng = engJson as unknown as Engineering;
const op = eng.ops.find((o) => o.features.length > 0 && o.transitions.length > 0)!;
const feature = eng.geometry!.features.find((f) => f.requirement_ids.length > 0 && f.ops.length > 0)!;

describe('selection: связи выбранного объекта', () => {
  it('операция подсвечивает свои элементы, требования, станок и оснастку', () => {
    const focus = focusOf({ t: 'op', id: op.seq }, eng);
    expect([...focus.seqs]).toEqual([op.seq]);
    for (const fid of op.features) expect(focus.fids.has(fid)).toBe(true);
    for (const rq of op.requirement_ids) expect(focus.reqs.has(rq)).toBe(true);
    expect(focus.machines.has(op.machine_id!)).toBe(true);
    expect(focus.tools.has(op.transitions[0].tool_id!)).toBe(true);
  });

  it('элемент подсвечивает свои требования и операции, которые его обрабатывают', () => {
    const focus = focusOf({ t: 'feature', id: feature.fid }, eng);
    expect(focus.fids.has(feature.fid)).toBe(true);
    for (const rq of feature.requirement_ids) expect(focus.reqs.has(rq)).toBe(true);
    for (const seq of feature.ops) expect(focus.seqs.has(seq)).toBe(true);
  });

  it('требование ведёт к элементу STEP и операциям; станок — к своим операциям', () => {
    const req = eng.requirements.find((r) => r.fid && r.ops.length)!;
    const byReq = focusOf({ t: 'req', id: req.requirement_id }, eng);
    expect(byReq.fids.has(req.fid!)).toBe(true);
    expect(byReq.seqs.has(req.ops[0])).toBe(true);
    const byMachine = focusOf({ t: 'machine', id: op.machine_id! }, eng);
    expect(byMachine.seqs.has(op.seq)).toBe(true);
  });

  it('без данных прогона и для детали подсветки нет', () => {
    expect(focusOf({ t: 'op', id: op.seq }, null).seqs.size).toBe(0);
    expect(focusOf({ t: 'part' }, eng).fids.size).toBe(0);
  });

  it('ключ документа не зависит от карты внутри него; объект другой детали не существует', () => {
    expect(sameSel({ t: 'doc', url: '/a.html', anchor: 'ОК-010' }, { t: 'doc', url: '/a.html' })).toBe(true);
    expect(selKey({ t: 'tr', op: '040', id: '02' })).toBe('tr:040:02');
    expect(selExists({ t: 'op', id: op.seq }, eng)).toBe(true);
    expect(selExists({ t: 'op', id: '999' }, eng)).toBe(false);
    expect(selExists({ t: 'feature', id: 'F999' }, eng)).toBe(false);
    expect(selExists({ t: 'part' }, eng)).toBe(true);
  });
});

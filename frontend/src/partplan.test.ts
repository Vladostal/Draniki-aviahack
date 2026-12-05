// Ход обработки для 3D-вида: заготовка, снятие элементов по маршруту, инструмент, заблокированный материал.
// Модель — SYNTHETIC: плита 100 × 60 × 20 из заготовки 104 × 64 × 24, карман и два отверстия.

import { describe, expect, it } from 'vitest';
import {
  accessOf, activeAt, haltIndex, kindOf, leftovers, offsetAt, pose, stepDuration, stockLeft, toolAt, totalDuration,
} from './partplan';
import type { ModelFeature, ModelStep, PartModel } from './types';

const mesh = { positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], indices: [0, 1, 2] };
const feature = (fid: string, kind: string, lower: [number, number, number], upper: [number, number, number], access = ['+Z']): ModelFeature => ({
  fid, kind, mesh, bounds: { lower, upper }, access_dirs: access,
});
const step = (seq: string, extra: Partial<ModelStep>): ModelStep => ({
  seq, op_code: `OP${seq}`, name: null, machine_id: 'M1', status: 'planned', features: [], cut: [], axes: [], ...extra,
});

const model: PartModel = {
  sha256: 'x',
  bbox: { x: 100, y: 60, z: 20 },
  blank: { size: { x: 104, y: 64, z: 24 }, origin: [-2, -2, -2] },
  part: mesh,
  features: [
    feature('F001', 'pocket', [30, 20, 15], [70, 40, 20]),
    feature('F002', 'through_hole', [8, 8, 0], [14, 14, 20], ['+Z', '-Z']),
    feature('F003', 'through_hole', [86, 8, 0], [92, 14, 20], ['+Z', '-Z']),
  ],
  notes: [],
  steps: [
    step('010', { axes: ['z'] }),
    step('020', { axes: ['x', 'y'] }),
    step('030', { features: ['F001'], cut: ['F001'] }),
    step('040', { features: ['F002', 'F003'], cut: ['F002', 'F003'] }),
    step('050', { features: ['F003'] }),
    step('060', { machine_id: 'Q01' }),
  ],
};

describe('pose', () => {
  it('до первой операции — заготовка, ничего не снято', () => {
    const p = pose(model, -1);
    expect(p.stock).toEqual({ x: 104, y: 64, z: 24 });
    expect(Object.values(p.removed)).toEqual([0, 0, 0]);
  });

  it('припуск снимается по своей оси, к концу маршрута — габарит детали и все элементы сняты', () => {
    expect(pose(model, 0, 0.5).stock).toEqual({ x: 104, y: 64, z: 22 });
    expect(pose(model, 1, 0).stock).toEqual({ x: 104, y: 64, z: 20 });
    const end = pose(model, model.steps.length);
    expect(end.stock).toEqual(model.bbox);
    expect(end.removed).toEqual({ F001: 1, F002: 1, F003: 1 });
    expect(leftovers(model)).toEqual([]);
  });

  it('элементы одной операции снимаются по очереди', () => {
    const p = pose(model, 3, 0.75);
    expect(p.removed.F001).toBe(1);
    expect(p.removed.F002).toBe(1);
    expect(p.removed.F003).toBeCloseTo(0.5);
    expect(p.active).toEqual(['F002', 'F003']);
  });

  it('модель комплекта без маршрута: заготовка, затем готовая деталь', () => {
    const kit = { ...model, steps: [] };
    expect(pose(kit, -1).stock).toEqual({ x: 104, y: 64, z: 24 });
    const done = pose(kit, 0);
    expect(done.stock).toEqual(model.bbox);
    expect(Object.values(done.removed)).toEqual([1, 1, 1]);
  });

  it('на первой заблокированной операции обработка останавливается: дальше деталь не меняется', () => {
    const blocked: PartModel = {
      ...model,
      steps: model.steps.map((s) => (s.seq === '030' ? { ...s, status: 'blocked', cut: [] } : s)),
    };
    expect(haltIndex(blocked)).toBe(2);
    expect(haltIndex(model)).toBe(-1);
    // Припуск до остановки снят, а карман и отверстия после неё — нет, хотя у отверстий своя операция
    const end = pose(blocked, blocked.steps.length);
    expect(end.stock).toEqual(model.bbox);
    expect(end.removed).toEqual({ F001: 0, F002: 0, F003: 0 });
    expect(pose(blocked, 4, 0.5)).toEqual(end);
    expect(leftovers(blocked)).toEqual(['F001', 'F002', 'F003']);
    expect(toolAt(blocked, 3, 0.5)).toBeNull();
  });

  it('заблокировано торцевание: припуск по всем осям остаётся (дальше маршрут не идёт)', () => {
    const blocked: PartModel = {
      ...model,
      steps: model.steps.map((s) => (s.seq === '010' ? { ...s, status: 'blocked', axes: [] } : s)),
    };
    expect(stockLeft(blocked)).toEqual(['x', 'y', 'z']);
    expect(stockLeft(model)).toEqual([]);
  });
});

describe('вид шага', () => {
  const kinds: PartModel = {
    ...model,
    steps: [
      ...model.steps.slice(0, 5),
      step('060', { kind: 'edges' }),
      step('070', { kind: 'move', machine_id: 'LOG' }),
      step('080', { kind: 'inspect', machine_id: 'Q01' }),
    ],
  };

  it('без kind от сервера — по снимаемому материалу', () => {
    expect(kindOf(model.steps[0])).toBe('cut');
    expect(kindOf(model.steps[4])).toBe('finish');
    expect(kindOf({ ...model.steps[0], status: 'blocked' })).toBe('blocked');
  });

  it('снятие заусенцев: малый инструмент по верхней кромке детали', () => {
    for (const t of [0.1, 0.4, 0.7]) {
      const tool = toolAt(kinds, 5, t)!;
      expect(tool.tip[2]).toBeCloseTo(20);
      const onEdge = [tool.tip[0], 100 - tool.tip[0], tool.tip[1], 60 - tool.tip[1]].some((d) => Math.abs(d) < 1e-6);
      expect(onEdge).toBe(true);
      expect(tool.radius).toBeLessThan(3);
    }
  });

  it('перемещение: деталь приподнимается и возвращается, без инструмента', () => {
    expect(toolAt(kinds, 6, 0.5)).toBeNull();
    expect(offsetAt(kinds, 6, 0.5)[2]).toBeGreaterThan(0);
    expect(offsetAt(kinds, 6, 1)[2]).toBeCloseTo(0);
    expect(offsetAt(kinds, 0, 0.5)).toEqual([0, 0, 0]);
  });

  it('контроль: щуп по очереди у каждого элемента, подсвечен тот, что меряют', () => {
    const seen = [0.1, 0.45, 0.8].map((t) => activeAt(kinds, 7, t)[0]);
    expect(seen).toEqual(['F001', 'F002', 'F003']);
    expect(toolAt(kinds, 7, 0.1)!.radius).toBeLessThan(2);
    expect(stepDuration(kinds.steps[7], kinds)).toBeGreaterThanOrEqual(1400);
  });
});

describe('инструмент', () => {
  it('сверление: по оси отверстия сверху вниз, радиус меньше отверстия', () => {
    const start = toolAt(model, 3, 0)!;
    expect(start.dir).toEqual([0, 0, 1]);
    expect(start.tip[0]).toBeCloseTo(11);
    expect(start.tip[1]).toBeCloseTo(11);
    expect(start.tip[2]).toBeCloseTo(20);
    expect(start.radius).toBeLessThan(3);
    // Вторая половина шага — второе отверстие
    const second = toolAt(model, 3, 0.75)!;
    expect(second.tip[0]).toBeCloseTo(89);
    expect(second.tip[2]).toBeCloseTo(10);
  });

  it('карман: змейкой внутри габарита кармана, глубина растёт', () => {
    for (const t of [0.1, 0.4, 0.8]) {
      const tool = toolAt(model, 2, t)!;
      expect(tool.tip[0]).toBeGreaterThanOrEqual(30);
      expect(tool.tip[0]).toBeLessThanOrEqual(70);
      expect(tool.tip[1]).toBeGreaterThanOrEqual(20);
      expect(tool.tip[1]).toBeLessThanOrEqual(40);
    }
    expect(toolAt(model, 2, 0.9)!.tip[2]).toBeLessThan(toolAt(model, 2, 0.1)!.tip[2]);
  });

  it('торцевание идёт по верху заготовки, операция без геометрии — без инструмента', () => {
    expect(toolAt(model, 0, 0)!.tip[2]).toBeCloseTo(22);
    expect(toolAt(model, 5, 0.5)).toBeNull();
  });

  it('развёртывание проходит по уже снятому отверстию', () => {
    expect(toolAt(model, 4, 0.5)!.tip[0]).toBeCloseTo(89);
  });
});

describe('доступ и длительность', () => {
  it('сторона доступа: +Z предпочтительна, иначе первая', () => {
    expect(accessOf(model.features[1])).toEqual({ axis: 'z', sign: 1 });
    expect(accessOf(feature('F9', 'pocket', [0, 0, 0], [1, 1, 1], ['-Z']))).toEqual({ axis: 'z', sign: -1 });
    expect(accessOf(feature('F9', 'step', [0, 0, 0], [1, 1, 1], ['+X']))).toEqual({ axis: 'x', sign: 1 });
  });

  it('снятие материала дольше прохода по готовому элементу и перемещения', () => {
    const [cut, pass, move] = [stepDuration(model.steps[2]), stepDuration(model.steps[4]), stepDuration(model.steps[5])];
    expect(cut).toBeGreaterThan(pass);
    expect(move).toBeLessThanOrEqual(pass);
    expect(totalDuration(model)).toBe(model.steps.reduce((s, x) => s + stepDuration(x, model), 0));
  });
});

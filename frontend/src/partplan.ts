// Ход обработки детали для 3D-вида: что осталось от заготовки, что снято с элементов и где инструмент
// в каждый момент анимации. Только расчёт, без three.js: сцену рисует components/part/scene.ts.
//
// Шаги — операции маршрута A3 из /api/runs/<id>/model (web/model3d.py): элемент снимается операцией,
// где он в cut; припуск заготовки по оси — операцией, где ось в axes. Вид шага (kind) задаёт анимацию:
// снятие материала, проход по готовому элементу, обход кромок, контроль щупом, перемещение детали.
// На первой заблокированной операции обработка останавливается: дальше деталь не меняется.

import type { Axis, ModelFeature, ModelStep, PartModel, Vec3 } from './types';

/** Оси модели по порядку координат. */
const AXES: readonly Axis[] = ['x', 'y', 'z'];
const AXIS_INDEX: Record<Axis, number> = { x: 0, y: 1, z: 2 };

/** Вид шага: что показывает анимация (см. web/model3d.py step_kind). */
export type StepKind = 'cut' | 'finish' | 'edges' | 'inspect' | 'move' | 'blocked';

/** Вид шага; у старой модели без kind — по снимаемому материалу. */
export function kindOf(step: ModelStep): StepKind {
  if (step.status === 'blocked') return 'blocked';
  if (step.kind) return step.kind;
  if (step.cut.length || step.axes.length) return 'cut';
  return step.features.length ? 'finish' : 'move';
}

/** Номер первой заблокированной операции — на ней обработка останавливается; -1 — маршрут проходит целиком. */
export function haltIndex(model: PartModel): number {
  return model.steps.findIndex((s) => kindOf(s) === 'blocked');
}

/** Элементы, которые щуп обходит при контроле: все, у кого есть снимаемый объём (отверстия, карман, уступ). */
function probed(model: PartModel): ModelFeature[] {
  return model.features.filter((f) => f.mesh);
}

/** Длительность шага, мс: снятие материала дольше, контроль — по элементу на щуп, остальное — коротко. */
export function stepDuration(step: ModelStep, model?: PartModel): number {
  switch (kindOf(step)) {
    case 'cut': return 1600;
    case 'finish': return 900;
    case 'edges': return 1500;
    case 'inspect': return Math.max(1400, (model ? probed(model).length : 4) * 380);
    case 'move': return 900;
    case 'blocked': return 800;
  }
}

/** Состояние детали в момент анимации. */
export interface Pose {
  /** Размер заготовки по осям, мм: от размера заготовки до габарита детали. */
  stock: Record<Axis, number>;
  /** Сколько снято с элемента: 0 — материал на месте, 1 — снят целиком. */
  removed: Record<string, number>;
  /** Элементы текущей операции (подсвечиваются). */
  active: string[];
}

/** Инструмент: вершина, направление от детали к шпинделю и радиус, мм. */
export interface ToolPose {
  tip: Vec3;
  dir: Vec3;
  radius: number;
}

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

/** Размер заготовки по оси; без заготовки в задании — габарит детали. */
function blankSize(model: PartModel, axis: Axis): number {
  return model.blank ? model.blank.size[axis] : model.bbox[axis];
}

/** Доля элемента в шаге с несколькими элементами: они обрабатываются по очереди. */
function share(index: number, count: number, t: number): number {
  return clamp01(t * count - index);
}

/**
 * Состояние после шагов до step и доли t (0…1) шага step.
 * step = -1 — исходная заготовка; step = steps.length — конец маршрута.
 * У модели без шагов (комплект до расчёта) конец — готовая деталь: всё снято.
 */
export function pose(model: PartModel, step: number, t = 1): Pose {
  const steps = model.steps;
  const stock = {} as Record<Axis, number>;
  const removed: Record<string, number> = {};
  if (!steps.length) {
    const done = step >= 0;
    for (const axis of AXES) stock[axis] = done ? model.bbox[axis] : blankSize(model, axis);
    for (const f of model.features) removed[f.fid] = done ? 1 : 0;
    return { stock, removed, active: [] };
  }
  for (const axis of AXES) stock[axis] = blankSize(model, axis);
  for (const f of model.features) removed[f.fid] = 0;
  // После первой заблокированной операции деталь не меняется: дальше обработка не идёт
  const halt = haltIndex(model);
  const limit = halt >= 0 ? halt : steps.length;
  for (let i = 0; i <= Math.min(step, limit - 1); i++) {
    const s = steps[i];
    const k = i < step ? 1 : clamp01(t);
    for (const axis of s.axes) stock[axis] = lerp(blankSize(model, axis), model.bbox[axis], k);
    s.cut.forEach((fid, j) => { removed[fid] = i < step ? 1 : share(j, s.cut.length, k); });
  }
  return { stock, removed, active: step >= 0 && step < limit ? activeAt(model, step, t) : [] };
}

/** Подсвеченные элементы шага: при контроле — тот, у которого сейчас щуп; иначе — элементы операции. */
export function activeAt(model: PartModel, step: number, t: number): string[] {
  const s = model.steps[step];
  if (!s) return [];
  if (kindOf(s) === 'inspect') {
    const list = probed(model);
    return list.length ? [list[Math.min(list.length - 1, Math.floor(clamp01(t) * list.length))].fid] : [];
  }
  return s.features;
}

/** Смещение всей детали, мм: при перемещении она приподнимается и уходит в сторону, затем возвращается. */
export function offsetAt(model: PartModel, step: number, t: number): Vec3 {
  const s = model.steps[step];
  if (!s || kindOf(s) !== 'move') return [0, 0, 0];
  const k = Math.sin(Math.PI * clamp01(t));
  return [model.bbox.x * 0.35 * k, 0, Math.max(model.bbox.z, 10) * 1.2 * k];
}

/** Сторона доступа элемента: «+Z» → ось z и знак +1; без стороны — сверху. */
export function accessOf(feature: ModelFeature): { axis: Axis; sign: 1 | -1 } {
  const dirs = feature.access_dirs;
  const pick = dirs.find((d) => d === '+Z') ?? dirs[0] ?? '+Z';
  const axis = (pick.slice(1).toLowerCase() as Axis) || 'z';
  return { axis: AXES.includes(axis) ? axis : 'z', sign: pick.startsWith('-') ? -1 : 1 };
}

/** Отверстие и подобные элементы — инструмент идёт по оси в центре; плоские элементы — змейкой по площади. */
const ROUND_KINDS = new Set(['through_hole', 'blind_hole', 'counterbore', 'chamfer', 'boss']);

/** Точка змейки по прямоугольнику [a0; a1] × [b0; b1]: rows проходов вдоль a. */
function zigzag(q: number, rows: number, a0: number, a1: number, b0: number, b1: number): [number, number] {
  const n = Math.max(1, rows);
  const pos = clamp01(q) * n;
  const row = Math.min(n - 1, Math.floor(pos));
  const u = pos - row;
  const a = row % 2 === 0 ? lerp(a0, a1, u) : lerp(a1, a0, u);
  const b = n === 1 ? (b0 + b1) / 2 : lerp(b0, b1, row / (n - 1));
  return [a, b];
}

/** Инструмент над элементом: опускается со стороны доступа на глубину, снятую к доле p. */
function featureTool(feature: ModelFeature, p: number): ToolPose {
  const { axis, sign } = accessOf(feature);
  const ai = AXIS_INDEX[axis];
  const [u, v] = AXES.filter((a) => a !== axis).map((a) => AXIS_INDEX[a]);
  const lo = feature.bounds.lower;
  const hi = feature.bounds.upper;
  const width = hi[u] - lo[u];
  const length = hi[v] - lo[v];
  const round = ROUND_KINDS.has(feature.kind);
  const radius = round ? (Math.min(width, length) / 2) * 0.9 : Math.min(8, Math.max(1.5, Math.min(width, length) / 4));
  const tip: Vec3 = [0, 0, 0];
  tip[ai] = sign > 0 ? lerp(hi[ai], lo[ai], p) : lerp(lo[ai], hi[ai], p);
  if (round) {
    tip[u] = (lo[u] + hi[u]) / 2;
    tip[v] = (lo[v] + hi[v]) / 2;
  } else {
    // Проходов столько, чтобы перекрыть ширину инструментом; несколько слоёв по глубине
    const rows = Math.max(1, Math.ceil((length - 2 * radius) / (1.5 * radius)) + 1);
    const layers = 3;
    const q = (p * layers) % 1 || (p >= 1 ? 1 : 0);
    const [a, b] = zigzag(q, rows, lo[u] + radius, hi[u] - radius, lo[v] + radius, hi[v] - radius);
    tip[u] = width > 2 * radius ? a : (lo[u] + hi[u]) / 2;
    tip[v] = length > 2 * radius ? b : (lo[v] + hi[v]) / 2;
  }
  const dir: Vec3 = [0, 0, 0];
  dir[ai] = sign;
  return { tip, dir, radius };
}

/** Центр габарита детали (заготовка стоит вокруг него). */
function center(model: PartModel): Vec3 {
  return [model.bbox.x / 2, model.bbox.y / 2, model.bbox.z / 2];
}

/**
 * Инструмент в доле t шага step или null, если шаг ничего не обрабатывает.
 * Припуск по Z — торцевание змейкой по верху заготовки; по X/Y — обход контура по периметру.
 */
export function toolAt(model: PartModel, step: number, t: number): ToolPose | null {
  const s = model.steps[step];
  if (!s) return null;
  const kind = kindOf(s);
  if (kind === 'blocked' || kind === 'move') return null;
  if (step > haltIndex(model) && haltIndex(model) >= 0) return null;
  const c = center(model);
  const now = pose(model, step, t).stock;
  if (kind === 'edges') {
    // Снятие заусенцев: малый инструмент обходит верхнюю кромку детали по периметру
    const { x: bx, y: by, z: bz } = model.bbox;
    const [x, y] = perimeter(clamp01(t), [[0, 0], [bx, 0], [bx, by], [0, by], [0, 0]]);
    return { tip: [x, y, bz], dir: [0, 0, 1], radius: Math.max(1.5, Math.min(bx, by) / 40) };
  }
  if (kind === 'inspect') {
    // Контроль: щуп по очереди касается каждого элемента со стороны доступа
    const list = probed(model);
    if (!list.length) return null;
    const i = Math.min(list.length - 1, Math.floor(clamp01(t) * list.length));
    const local = clamp01(t * list.length - i);
    const probe = featureTool(list[i], 0.25 * Math.sin(Math.PI * local));
    return { ...probe, radius: 1.2 };
  }
  if (s.axes.length) {
    const top = c[2] + now.z / 2;
    if (s.axes.includes('z')) {
      const radius = Math.max(4, Math.min(now.x, now.y) / 6);
      const rows = Math.max(2, Math.ceil(now.y / (1.6 * radius)));
      const [x, y] = zigzag(t, rows, c[0] - now.x / 2, c[0] + now.x / 2, c[1] - now.y / 2 + radius, c[1] + now.y / 2 - radius);
      return { tip: [x, y, top], dir: [0, 0, 1], radius };
    }
    // Контур: инструмент обходит прямоугольник заготовки снаружи на всю высоту детали
    const radius = Math.max(2, Math.min(model.bbox.x, model.bbox.y) / 14);
    const hx = now.x / 2 + radius;
    const hy = now.y / 2 + radius;
    const perimeter = 4 * (hx + hy);
    let d = clamp01(t) * perimeter;
    const corners: [number, number][] = [[-hx, -hy], [hx, -hy], [hx, hy], [-hx, hy], [-hx, -hy]];
    let x = -hx;
    let y = -hy;
    for (let i = 0; i < 4; i++) {
      const [x0, y0] = corners[i];
      const [x1, y1] = corners[i + 1];
      const len = Math.hypot(x1 - x0, y1 - y0);
      if (d <= len) {
        x = lerp(x0, x1, d / len);
        y = lerp(y0, y1, d / len);
        break;
      }
      d -= len;
      x = x1;
      y = y1;
    }
    return { tip: [c[0] + x, c[1] + y, c[2] - model.bbox.z / 2 - 1], dir: [0, 0, 1], radius };
  }
  const work = s.cut.length ? s.cut : s.features;
  const features = work
    .map((fid) => model.features.find((f) => f.fid === fid))
    .filter((f): f is ModelFeature => Boolean(f));
  if (!features.length) return null;
  const index = Math.min(features.length - 1, Math.floor(clamp01(t) * features.length));
  return featureTool(features[index], share(index, features.length, t));
}

/** Точка на ломаной по доле пути q (0…1). */
function perimeter(q: number, corners: [number, number][]): [number, number] {
  const lengths = corners.slice(1).map(([x, y], i) => Math.hypot(x - corners[i][0], y - corners[i][1]));
  let d = q * lengths.reduce((a, b) => a + b, 0);
  for (let i = 0; i < lengths.length; i++) {
    if (d <= lengths[i]) {
      const k = lengths[i] ? d / lengths[i] : 0;
      return [lerp(corners[i][0], corners[i + 1][0], k), lerp(corners[i][1], corners[i + 1][1], k)];
    }
    d -= lengths[i];
  }
  return corners[corners.length - 1];
}

/** Элементы, которые остались несняты к концу маршрута: их операции заблокированы. */
export function leftovers(model: PartModel): string[] {
  if (!model.steps.length) return [];
  const end = pose(model, model.steps.length);
  return model.features.filter((f) => f.mesh && end.removed[f.fid] < 1).map((f) => f.fid);
}

/** Оси, по которым к концу маршрута остался припуск заготовки: торцевание или контур заблокированы. */
export function stockLeft(model: PartModel): Axis[] {
  if (!model.steps.length || !model.blank) return [];
  const end = pose(model, model.steps.length);
  return AXES.filter((axis) => end.stock[axis] - model.bbox[axis] > 0.01);
}

/** Длительность всего маршрута, мс. */
export function totalDuration(model: PartModel): number {
  return model.steps.reduce((sum, s) => sum + stepDuration(s, model), 0);
}

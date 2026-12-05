// Маршрут: строка-итог отдельными фактами, дорожки станков × операции, столбики минут на партию, траектория детали,
// призрачные ходы перезапуска, выбор операции (щелчок, Enter/Пробел, ←/→ между операциями).
// Источник: clay: index.html 75–79; app.js renderRoute (447–531), routeLanes/ghostMoves — в format.ts.

import { useRef, type KeyboardEvent } from 'react';
import type { Machine, RunSummary } from '../types';
import { ghostMoves, num, opKey, opLabel, opShort, plural, routeLanes, shortType, type GhostMove } from '../format';
import { Facts } from './ui';
import './RouteMap.css';

export interface RouteMapProps {
  run: RunSummary;
  /** Ключ выбранной операции (format.opKey) или null. */
  selectedOp: string | null;
  onSelectOp: (opKey: string) => void;
  /**
   * Компактно (над 3D-моделью на «Маршруте»): дорожки и столбики ниже, тип станка в строку с кодом.
   * Схема, модель и карточка операции помещаются в один экран.
   */
  compact?: boolean;
}

/* Размеры схемы в единицах viewBox: ширина, колонка подписей дорожек, зона столбиков, дорожка, зазор,
   радиусы узла операции, кольца выбранной и призрака. Полная схема и карточка операции под ней помещаются
   в экран 1440×900; компактная оставляет место под 3D-модель. */
const W = 1300;
interface Sizes { labelW: number; barsH: number; laneH: number; gap: number; nodeR: number; selR: number; ghostR: number }
const FULL: Sizes = { labelW: 200, barsH: 100, laneH: 54, gap: 6, nodeR: 22, selR: 27, ghostR: 18 };
const COMPACT: Sizes = { labelW: 270, barsH: 66, laneH: 40, gap: 4, nodeR: 18, selR: 22, ghostR: 15 };

/** Плавная траектория через точки: между соседними узлами — S-образная кривая Безье. */
function trajectory(points: readonly [number, number][]): string {
  return points.map(([x, y], i) => {
    if (i === 0) return `M ${x} ${y}`;
    const [px, py] = points[i - 1];
    const mx = (px + x) / 2;
    return `C ${mx} ${py} ${mx} ${y} ${x} ${y}`;
  }).join(' ');
}

/**
 * Строка-итог над схемой отдельными фактами: «10 операций», «3 рабочих места», «Партия 24 шт», «545,6 мин на партию».
 * Заблокированные позиции считаются отдельно («1 операция не назначена»): у них нет станка и времени.
 */
export function routeFacts(run: Pick<RunSummary, 'route'>): string[] {
  const ops = run.route?.ops || [];
  const placed = ops.filter((o) => o.status !== 'blocked');
  const blocked = ops.length - placed.length;
  const places = new Set(placed.map((o) => o.machine_id).filter(Boolean)).size;
  const batch = run.route?.batch_size;
  const total = run.route?.total_planned_minutes;
  return [
    `${num(placed.length, 0)} ${plural(placed.length, ['операция', 'операции', 'операций'])}`,
    `${num(places, 0)} ${plural(places, ['рабочее место', 'рабочих места', 'рабочих мест'])}`,
    blocked ? `${num(blocked, 0)} ${plural(blocked, ['операция не назначена', 'операции не назначены', 'операций не назначены'])}` : '',
    batch != null ? `Партия ${num(batch, 0)} шт` : '',
    // Заблокированная операция: партия не будет изготовлена — времени партии нет
    blocked ? 'Время на партию не определено' : total != null ? `${num(total, 1)} мин на партию` : '',
  ].filter(Boolean);
}

export function RouteMap({ run, selectedOp, onSelectOp, compact = false }: RouteMapProps) {
  const { labelW: LABEL_W, barsH: BARS_H, laneH: LANE_H, gap: GAP, nodeR: NODE_R, selR: SEL_R, ghostR: GHOST_R } = compact ? COMPACT : FULL;
  /* Основание столбиков и наибольшая высота столбика. */
  const BAR_BASE = BARS_H - (compact ? 10 : 14);
  const BAR_MAX = BARS_H - (compact ? 38 : 50);
  const ops = run.route?.ops || [];
  const machines: Record<string, Machine> = Object.fromEntries((run.machines || []).map((m) => [m.id, m]));
  const lanes = routeLanes(run);
  const n = Math.max(ops.length, 1);
  const colW = (W - LABEL_W) / n;
  const H = BARS_H + lanes.length * (LANE_H + GAP) - GAP;
  const laneY = (id: string | null) => BARS_H + lanes.indexOf(id) * (LANE_H + GAP) + LANE_H / 2;
  const colX = (i: number) => LABEL_W + colW * (i + 0.5);
  const svgRef = useRef<SVGSVGElement>(null);
  const times = ops.map((o) => o.t_batch || 0);
  const maxT = Math.max(...times, 1);
  const hiT = Math.max(...times);
  const moves: Record<string, GhostMove> = Object.fromEntries(ghostMoves(run).map((m) => [m.key, m]));
  const selIndex = ops.findIndex((o) => opKey(o) === selectedOp);

  // Траектория детали; заблокированные операции стоят на дорожке «нет станка» вне траектории
  const path = trajectory(
    ops.flatMap((o, i): [number, number][] => (o.machine_id && o.status !== 'blocked' ? [[colX(i), laneY(o.machine_id)]] : [])),
  );

  const onKey = (i: number) => (e: KeyboardEvent<SVGGElement>) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      onSelectOp(opKey(ops[i]));
      return;
    }
    // ←/→ на узле маршрута — соседняя операция; до глобального переключения экранов событие не доходит
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault();
      e.stopPropagation();
      const j = Math.min(Math.max(i + (e.key === 'ArrowRight' ? 1 : -1), 0), ops.length - 1);
      const key = opKey(ops[j]);
      onSelectOp(key);
      svgRef.current?.querySelector<SVGGElement>(`[data-op="${key}"]`)?.focus();
    }
  };

  return (
    <>
      {/* В компактной схеме (рядом с 3D-моделью) строки итогов нет: числа видны на схеме и в «Расчёте» */}
      {!compact && (
        <div className="block-head">
          <Facts className="block-line route-line" id="route-line" items={routeFacts(run)} />
        </div>
      )}
      <div className={`route${compact ? ' compact' : ''}`} id="route" data-testid="route-table">
        <svg ref={svgRef} viewBox={`-6 -6 ${W + 12} ${H + 12}`} role="group" aria-label="Маршрут по станкам">
          <g className="r-nodes">
            <text className="r-lane-type" x="0" y={BAR_BASE - 4}>мин на партию</text>

            {/* Дорожки станков: выключенный станок зачёркнут, последняя дорожка — «нет станка» */}
            {lanes.map((id) => {
              const y = laneY(id) - LANE_H / 2;
              const m = id ? machines[id] : undefined;
              const off = m?.available === false;
              return (
                <g key={id ?? '–'} className="r-lane-g">
                  <rect className={`r-lane ${off ? 'off' : ''}`} x="0" y={y} width={W} height={LANE_H} rx={LANE_H / 2} />
                  {compact ? (
                    <text x="22" y={y + LANE_H / 2 + 8}>
                      <tspan className={`r-lane-id ${off ? 'off' : ''} ${id ? '' : 'none'}`}>{id || 'нет'}</tspan>
                      <tspan className={off ? 'r-off' : 'r-lane-type'} dx="12">
                        {off ? 'выключен' : m ? shortType(m.equipment_type) : id ? '' : 'станка'}
                      </tspan>
                    </text>
                  ) : (
                    <>
                      <text className={`r-lane-id ${off ? 'off' : ''} ${id ? '' : 'none'}`} x="28" y={y + 25}>{id || 'нет'}</text>
                      {off
                        ? <text className="r-off" x="28" y={y + 45}>выключен</text>
                        : <text className="r-lane-type" x="28" y={y + 45}>{m ? shortType(m.equipment_type) : id ? '' : 'станка'}</text>}
                    </>
                  )}
                </g>
              );
            })}

            {/* Подсветка выбранной операции во всю высоту */}
            {selIndex >= 0 && (
              <rect
                className="r-col-hi" x={colX(selIndex) - colW / 2 + 6} y={BARS_H - 8}
                width={colW - 12} height={H - BARS_H + 16} rx={Math.min(colW / 2 - 6, 30)}
              />
            )}

            {/* Ключ по прогону: траектория рисуется один раз при показе нового прогона */}
            <path key={run.id} className="r-path draw" pathLength={1} d={path} />

            {/* Призраки: где операция стояла до перезапуска */}
            {ops.map((o, i) => {
              const mv = o.op_code ? moves[o.op_code] : undefined;
              if (!mv || !lanes.includes(mv.before)) return null;
              const gx = colX(i);
              const gy = laneY(mv.before);
              const ny = laneY(o.machine_id ?? null);
              const dir = ny > gy ? 1 : -1;
              return (
                <g key={`ghost-${opKey(o)}`} className="r-ghost-g">
                  <path className="r-move" d={`M ${gx} ${gy + dir * (GHOST_R + 4)} L ${gx} ${ny - dir * (NODE_R + 4)}`} />
                  <circle className="r-ghost" cx={gx} cy={gy} r={GHOST_R} />
                  <text className="r-ghost-t" x={gx} y={gy + 6} textAnchor="middle">{opShort(o)}</text>
                </g>
              );
            })}

            {/* Колонки операций: столбик времени, узел на дорожке станка, зона щелчка */}
            {ops.map((o, i) => {
              const key = opKey(o);
              const selected = key === selectedOp;
              const x = colX(i);
              const y = laneY(o.machine_id ?? null);
              const h = Math.max(6, ((o.t_batch || 0) / maxT) * BAR_MAX);
              const bw = Math.min(36, colW * 0.42);
              return (
                <g
                  key={key} className="r-g" tabIndex={0} role="button" data-op={key} data-testid={`route-op-${key}`}
                  aria-label={`${opLabel(o)} ${o.name || ''}, ${o.machine_id || 'нет станка'}`} aria-pressed={selected}
                  onClick={() => onSelectOp(key)} onKeyDown={onKey(i)}
                >
                  <rect className="r-col" x={x - colW / 2} y="0" width={colW} height={H} rx="24" />
                  {/* Без времени (заблокированная позиция) столбик не рисуется: заглушка выглядела бы как малое время */}
                  {o.t_batch != null && (
                    <>
                      <text className="r-val" x={x} y={BAR_BASE - h - 8} textAnchor="middle">{num(o.t_batch, 1)}</text>
                      <rect
                        className={`r-bar ${o.t_batch === hiT ? 'hi' : ''}`} x={x - bw / 2} y={BAR_BASE - h}
                        width={bw} height={h} rx={Math.min(8, bw / 2)}
                      />
                    </>
                  )}
                  {selected && <circle className="r-sel" cx={x} cy={y} r={SEL_R} />}
                  <circle className={`r-node ${o.status}`} cx={x} cy={y} r={NODE_R} />
                  <text className="r-node-t" x={x} y={y + 6} textAnchor="middle">{opShort(o)}</text>
                </g>
              );
            })}
          </g>
        </svg>
      </div>
    </>
  );
}

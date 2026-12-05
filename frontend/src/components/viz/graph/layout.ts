// Геометрия графа передачи в единицах viewBox (640 × 650): узлы агентов, рёбра-трубы и места подписей.
// Сверху три независимых агента (A1, A2, A6), их трубы сходятся в A3; дальше вниз A3 → A4 → A5,
// обратная дуга A4 → A3 слева (только если возврат был). Подписи рёбер — одна строка: на трубах
// (с подложкой цвета фона) или справа.

import type { AgentId } from '../../../types';

export const VIEW_W = 640;
export const VIEW_H = 650;
/** Радиус круга-номера агента. */
export const NODE_R = 38;

/** Где подпись имени агента относительно круга. */
export type NameSide = 'top' | 'right';

export interface NodeGeom {
  x: number;
  y: number;
  side: NameSide;
}

export const NODES: Record<AgentId, NodeGeom> = {
  A1: { x: 100, y: 96, side: 'top' },
  A2: { x: 320, y: 96, side: 'top' },
  A6: { x: 540, y: 96, side: 'top' },
  A3: { x: 320, y: 300, side: 'right' },
  A4: { x: 320, y: 450, side: 'right' },
  A5: { x: 320, y: 600, side: 'right' },
};

/** Ребро: от кого, к кому, путь трубы и якорь подписи (text-anchor и координата первой строки). */
export interface EdgeGeom {
  id: string;
  from: AgentId;
  to: AgentId;
  d: string;
  label: { x: number; y: number; anchor: 'start' | 'middle' | 'end' };
  /** Подпись стоит на трубе: нужна подложка цвета фона. */
  onPipe: boolean;
  back?: boolean;
}

const r = NODE_R;
const { A1, A2, A6, A3, A4, A5 } = NODES;

export const EDGES: readonly EdgeGeom[] = [
  {
    id: 'A1-A3', from: 'A1', to: 'A3', onPipe: true,
    d: `M ${A1.x} ${A1.y + r} C ${A1.x} 226, ${A3.x - 20} 200, ${A3.x - 18} ${A3.y - r}`,
    label: { x: A1.x, y: 172, anchor: 'middle' },
  },
  {
    id: 'A2-A3', from: 'A2', to: 'A3', onPipe: true,
    d: `M ${A2.x} ${A2.y + r} V ${A3.y - r}`,
    label: { x: A2.x, y: 172, anchor: 'middle' },
  },
  {
    id: 'A6-A3', from: 'A6', to: 'A3', onPipe: true,
    d: `M ${A6.x} ${A6.y + r} C ${A6.x} 226, ${A3.x + 20} 200, ${A3.x + 18} ${A3.y - r}`,
    label: { x: A6.x, y: 172, anchor: 'middle' },
  },
  {
    id: 'A3-A4', from: 'A3', to: 'A4', onPipe: false,
    d: `M ${A3.x} ${A3.y + r} V ${A4.y - r}`,
    label: { x: A3.x + 24, y: 382, anchor: 'start' },
  },
  {
    id: 'A4-A5', from: 'A4', to: 'A5', onPipe: false,
    d: `M ${A4.x} ${A4.y + r} V ${A5.y - r}`,
    label: { x: A4.x + 24, y: 532, anchor: 'start' },
  },
  {
    id: 'A4-A3', from: 'A4', to: 'A3', onPipe: false, back: true,
    // Дуга слева: выходит из левого бока A4 и входит в левый бок A3 (зазор под наконечник)
    d: `M ${A4.x - r} ${A4.y} C ${A4.x - 130} ${A4.y}, ${A3.x - 130} ${A3.y}, ${A3.x - r - 10} ${A3.y}`,
    label: { x: 182, y: 368, anchor: 'end' },
  },
];

/** Шаг между строками подписи (единицы viewBox ≈ px на экране 1440); строк больше одной только у дуги возврата. */
export const LABEL_LINE = 24;

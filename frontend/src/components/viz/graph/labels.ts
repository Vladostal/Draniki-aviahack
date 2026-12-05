// Подписи рёбер графа передачи: сводку агента (runner.agent_facts) пересказываем словами,
// которые читаются с проектора: «правил: 16» → «16 правил». Число отдельным куском — его рисуем
// шрифтом заголовков. Отдельные факты одной строки разделяет отступ (gap), а не «,» или «:».
// Незнакомый формат сводки показываем как есть (factsRu), а не теряем.

import { factsRu } from '../../../agentflow';
import { LEVEL_RU, num } from '../../../format';
import type { AgentId, Refusal, RiskLevel } from '../../../types';

/** Кусок строки подписи: num — число (крупнее, шрифтом заголовков). */
export interface LabelPart {
  text: string;
  num?: boolean;
  /** Новый факт в той же строке: на графе — отступ перед куском, в тексте для диктора — запятая. */
  gap?: boolean;
}

/** Подпись ребра: строки из кусков (у прямых рёбер — одна строка). */
export type EdgeLabel = LabelPart[][];

/** Русское множественное число: forms = [1 правило, 2 правила, 5 правил]. */
export function plural(n: number, forms: readonly [string, string, string]): string {
  const a = Math.abs(n) % 100;
  const b = a % 10;
  if (a > 10 && a < 20) return forms[2];
  if (b === 1) return forms[0];
  if (b >= 2 && b <= 4) return forms[1];
  return forms[2];
}

/** Пары «ключ: число» из сводки: «операций: 10, заблокировано: 0» → {операций: 10, заблокировано: 0}. */
export function parseFacts(summary: string): Record<string, number> {
  const out: Record<string, number> = {};
  for (const m of summary.matchAll(/([^\s:,;][^:,;]*?)\s*:\s*(-?\d+(?:\.\d+)?)/g)) out[m[1].trim()] = Number(m[2]);
  return out;
}

/** Число с подписью в нужной форме: [«16», « правил»]. */
const counted = (n: number, forms: readonly [string, string, string]): LabelPart[] => [
  { text: num(n, 0), num: true }, { text: ` ${plural(n, forms)}` },
];

const RISK_ORDER: readonly RiskLevel[] = ['high', 'medium', 'low', 'unknown'];

/** Риск станков из сводки A6: «M01 3.0e-07 (low); M02 …» → [[M01, low], …]. */
export function parseRisk(summary: string): Array<[string, RiskLevel]> {
  const out: Array<[string, RiskLevel]> = [];
  for (const m of summary.matchAll(/(\S+)\s+\S+\s+\((low|medium|high|unknown)\)/g)) out.push([m[1], m[2] as RiskLevel]);
  return out;
}

/** Подпись прогноза A6: худший уровень риска; у каких станков — отдельными кусками, если уровни разные. */
function riskLabel(summary: string): EdgeLabel | null {
  const risks = parseRisk(summary);
  if (!risks.length) return null;
  const worst = RISK_ORDER.find((level) => risks.some(([, l]) => l === level)) ?? 'unknown';
  const uniform = risks.every(([, l]) => l === worst);
  const line: LabelPart[] = [{ text: `риск ${LEVEL_RU[worst]}` }];
  if (!uniform) for (const [m, l] of risks) if (l === worst) line.push({ text: m, num: true, gap: true });
  return [line];
}

/**
 * Что агент передаёт дальше, по его сводке, — одной строкой: на графе подпись второстепенна,
 * подробности (связи, станки, вопросы технологу) — на своих экранах. null — сводки нет.
 */
export function edgeLabel(agent: AgentId, summary: string | null): EdgeLabel | null {
  if (!summary) return null;
  const f = parseFacts(summary);
  let line: LabelPart[] | null = null;
  switch (agent) {
    case 'A1':
      if ('правил' in f) line = counted(f['правил'], ['правило', 'правила', 'правил']);
      break;
    case 'A2':
      if ('элементов' in f) line = counted(f['элементов'], ['элемент', 'элемента', 'элементов']);
      break;
    case 'A6':
      return riskLabel(summary) ?? [[{ text: factsRu(summary) }]];
    case 'A3':
      if ('операций' in f) {
        line = counted(f['операций'], ['операция', 'операции', 'операций']);
        // Заблокированные — в той же строке: оператору важно сразу
        if (f['заблокировано'] > 0) line.push({ text: num(f['заблокировано'], 0), num: true, gap: true }, { text: ' без станка' });
      }
      break;
    case 'A4':
      if ('ОК' in f) line = counted(f['ОК'], ['операционная карта', 'операционные карты', 'операционных карт']);
      break;
    case 'A5':
      if ('файлов' in f) line = counted(f['файлов'], ['файл', 'файла', 'файлов']);
      break;
  }
  return [line ?? [{ text: factsRu(summary) }]];
}

/** Подпись обратного ребра A4 → A3: какие операции на каких станках вернулись в маршрут; каждая мысль — своей строкой. */
export function refusalLabel(refusals: readonly Refusal[]): EdgeLabel {
  if (!refusals.length) return [[{ text: 'маршрут' }], [{ text: 'на пересчёт' }]];
  const first = refusals[0];
  const head: LabelPart[] = [{ text: first.op, num: true }];
  if (first.machine) head.push({ text: ' на ' }, { text: first.machine, num: true });
  const more: LabelPart[][] = refusals.length > 1 ? [[{ text: 'и ещё ' }, { text: num(refusals.length - 1, 0), num: true }]] : [];
  return [head, ...more, [{ text: 'назад в маршрут' }]];
}

/** Подпись одной строкой (для диктора и aria-label): строки и отдельные факты — через запятую, для паузы в речи. */
export const labelText = (label: EdgeLabel | null): string =>
  (label ?? []).map((line) => line.map((p) => (p.gap ? `, ${p.text}` : p.text)).join('')).join(', ');

// Визуализация «граф передачи» (?viz=graph): шесть агентов — круги-номера, рёбра-трубы
// A1, A2, A6 → A3 → A4 → A5 и обратная дуга A4 → A3. Когда агент выдаёт результат, по его трубе едет
// «посылка», труба окрашивается, у неё появляется короткая подпись того, что передано («16 правил»).
// Главное на сцене — узлы и их состояние; подписи рёбер второстепенны: одна строка, мельче имён.
// При перезапуске агенты из кэша приглушены цветом, без текста. Обратная дуга A4 → A3 рисуется,
// только когда возврат был. Ход берём из проигрывателя useAgentPlayback.

import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { agentName, buildTimeline, FLOW_AGENTS, prefersReducedMotion, useAgentPlayback, type FlowStep, type StepKind } from '../../../agentflow';
import type { AgentId, RunSummary } from '../../../types';
import { StageClock } from '../StageClock';
import { useReplayReady, type StageProps } from '../StageProps';
import { edgeLabel, labelText, refusalLabel, type EdgeLabel } from './labels';
import { EDGES, LABEL_LINE, NODE_R, NODES, VIEW_H, VIEW_W, type EdgeGeom } from './layout';
import './GraphStage.css';

/** Сколько едет посылка по трубе, мс (такт живого показа — 650 мс). */
export const PARCEL_MS = 620;

/** Такт живого показа, пока расчёт идёт, и после его конца: очередь догоняет журнал быстрее,
 *  чтобы граф не отставал от готового результата справа. */
export const LIVE_STEP_MS = 650;
export const DRAIN_STEP_MS = 380;

/** Результаты, которые агент передаёт по своей трубе дальше. */
const DELIVER = new Set<StepKind>(['output', 'recomputed', 'cache_hit', 'external']);

/** Состояние узла на сцене. */
export type NodeState = 'idle' | 'running' | 'done' | 'cached' | 'replan' | 'failed' | 'stopped';

/** Шаги по таблице агентов прогона — для старого сервера без журнала событий. */
export function stepsFromRun(run: RunSummary | null): FlowStep[] {
  if (!run) return [];
  return (run.agents || []).flatMap((row, i) => (FLOW_AGENTS.includes(row.agent) ? [{
    key: `${row.agent}.run.${i}`, agent: row.agent,
    kind: (row.mode || '').startsWith('из базового') ? 'cache_hit' : 'output',
    iteration: 1, startMs: 0, endMs: 0, summary: row.summary, questions: row.questions ?? 0,
    from: [], refusals: [], file: row.file, message: null,
  } satisfies FlowStep] : []));
}

const last = <T,>(list: readonly T[], ok: (x: T) => boolean): T | undefined => {
  for (let i = list.length - 1; i >= 0; i--) if (ok(list[i])) return list[i];
  return undefined;
};

/** Состояние узла и строка под именем по шагам агента. */
function nodeView(steps: readonly FlowStep[], agent: AgentId, failedStage: boolean): { st: NodeState; sub: string | null } {
  const own = steps.filter((s) => s.agent === agent);
  const cur = own[own.length - 1];
  const iter = Math.max(1, ...own.map((s) => s.iteration));
  const iterSub = iter > 1 ? `итерация ${iter}` : null;
  if (!cur) return { st: 'idle', sub: null };
  switch (cur.kind) {
    case 'running': return failedStage ? { st: 'stopped', sub: 'остановлен' } : { st: 'running', sub: iterSub };
    // Из кэша: узел приглушён цветом, без подписи (пояснение — в диктор и aria-label)
    case 'cache_hit': return { st: 'cached', sub: null };
    case 'replan': return { st: 'replan', sub: iterSub };
    case 'replan_limit': return { st: 'failed', sub: 'предел итераций' };
    case 'failed': return { st: 'failed', sub: 'ошибка' };
    default: return { st: 'done', sub: iterSub };
  }
}

/**
 * Шаг, который сейчас «лежит» на ребре: последний результат источника (для дуги — последний возврат).
 * returned — ключи шагов, которые по полному журналу кончились возвратом: результат A4 первой итерации
 * приходит на такт раньше replan, и без этой проверки посылка уехала бы в A5, а потом «вернулась».
 */
function edgeStep(steps: readonly FlowStep[], edge: EdgeGeom, returned: ReadonlySet<string>): FlowStep | undefined {
  return edge.back
    ? last(steps, (s) => s.agent === edge.from && s.kind === 'replan')
    : last(steps, (s) => s.agent === edge.from && DELIVER.has(s.kind) && !returned.has(s.key));
}

/** Подпись ребра по шагу. */
function labelOf(edge: EdgeGeom, step: FlowStep): EdgeLabel | null {
  return edge.back ? refusalLabel(step.refusals) : edgeLabel(step.agent, step.summary);
}

const who = (a: AgentId) => `${a} ${agentName(a)}`;

/** Человеческий текст передачи для диктора: «A1 Нормативы передал в A3 Маршрут: 16 правил». */
export function transferText(step: FlowStep): string | null {
  const edge = EDGES.find((e) => e.from === step.agent && Boolean(e.back) === (step.kind === 'replan'));
  if (step.kind === 'failed' || step.kind === 'replan_limit') return `${who(step.agent)}: ${step.message || 'ошибка'}`;
  if (step.kind === 'replan') return `${who('A4')} вернул в ${who('A3')}: ${labelText(refusalLabel(step.refusals))}`;
  if (!DELIVER.has(step.kind)) return null;
  const what = labelText(edgeLabel(step.agent, step.summary)) || 'результат';
  const cached = step.kind === 'cache_hit' ? ', из базового прогона' : '';
  if (!edge) return `${who(step.agent)}: готово, ${what}${cached}`;
  return `${who(step.agent)} передал в ${who(edge.to)}: ${what}${cached}`;
}

/** Посылка: круг едет по трубе один раз и исчезает под узлом-получателем. */
function Parcel({ pathId, tone }: { pathId: string; tone: 'fresh' | 'cached' | 'back' }) {
  const motion = useRef<SVGElement>(null);
  const [gone, setGone] = useState(false);
  // До отрисовки: посылка не мелькает в углу сцены, пока SMIL-анимация не началась
  useLayoutEffect(() => {
    const el = motion.current as (SVGElement & { beginElement?: () => void }) | null;
    el?.beginElement?.();
    const t = setTimeout(() => setGone(true), PARCEL_MS + 80);
    return () => clearTimeout(t);
  }, []);
  if (gone) return null;
  return (
    <circle className="g-parcel" data-tone={tone} r="13">
      <animateMotion
        ref={motion as never} dur={`${PARCEL_MS}ms`} begin="indefinite" fill="freeze"
        calcMode="spline" keyTimes="0;1" keySplines="0.45 0 0.25 1"
      >
        <mpath href={`#${pathId}`} />
      </animateMotion>
    </circle>
  );
}

/** Подпись ребра: строки, числа — шрифтом заголовков (крупнее текста подписи, но мельче номеров агентов). */
function Label({ edge, label, cached, fresh }: { edge: EdgeGeom; label: EdgeLabel; cached: boolean; fresh: boolean }) {
  const { x, y, anchor } = edge.label;
  return (
    <text
      className="g-label" x={x} y={y} textAnchor={anchor} data-pipe={edge.onPipe ? 'on' : 'off'}
      data-back={edge.back ? 'on' : 'off'} data-cached={cached ? 'on' : 'off'} data-fresh={fresh ? 'on' : 'off'}
    >
      {label.map((line, i) => (
        <tspan key={i} x={x} dy={i === 0 ? 0 : LABEL_LINE}>
          {line.map((p, j) => <tspan key={j} className={p.num ? 'g-num' : undefined}>{p.text}</tspan>)}
        </tspan>
      ))}
    </text>
  );
}

export function GraphStage({ stage, events, run, timerStart, timerSeconds, onReplayReady, onShowChange }: StageProps) {
  const live = stage === 'running';
  const playback = useAgentPlayback({ events, live, minStepMs: live ? LIVE_STEP_MS : DRAIN_STEP_MS });
  useReplayReady(onReplayReady, playback.replay);
  const uid = useId().replace(/[^a-zA-Z0-9]/g, '');

  // Старый сервер без журнала: конечное состояние по таблице агентов прогона
  const steps = events.length ? playback.steps : stage === 'done' ? stepsFromRun(run) : [];

  // Сеанс показа: какие результаты уже были на сцене без анимации (прогон из истории) и номер повтора
  const runKey = events[0]?.ts ?? '';
  const session = useRef({ run: '\u0000', gen: 0, quiet: new Set<string>(), motion: false, wasReplaying: false });
  const s = session.current;
  if (s.run !== runKey) {
    s.run = runKey;
    s.motion = live && !prefersReducedMotion();
    s.quiet = s.motion ? new Set() : new Set(steps.map((x) => x.key));
  }
  if (playback.replaying && !s.wasReplaying) {
    s.gen += 1;
    s.quiet = new Set();
    s.motion = !prefersReducedMotion();
  }
  s.wasReplaying = playback.replaying;
  const fresh = (step: FlowStep) => s.motion && !s.quiet.has(step.key);

  // Показ живого расчёта: расчёт идёт или очередь доигрывает его журнал после конца. Прогон из истории
  // (сцена без движения) и повтор кнопкой показом расчёта не считаются
  const showing = live || (stage === 'done' && s.motion && playback.pending && !playback.replaying);
  useEffect(() => { onShowChange?.(showing); }, [onShowChange, showing]);

  const nodes = Object.fromEntries(
    FLOW_AGENTS.map((a) => [a, nodeView(steps, a, stage === 'failed')]),
  ) as Record<AgentId, ReturnType<typeof nodeView>>;

  // Ключи шагов, которые по всему журналу (а не только показанной части) кончились возвратом в A3
  const returned = useMemo(
    () => new Set(buildTimeline(events).filter((x) => x.kind === 'replan').map((x) => x.key)), [events],
  );
  const edges = EDGES.map((edge) => {
    const step = edgeStep(steps, edge, returned);
    return { edge, step, label: step ? labelOf(edge, step) : null, cached: step?.kind === 'cache_hit' };
  });
  const a5 = last(steps, (x) => x.agent === 'A5' && DELIVER.has(x.kind));
  const a5Label = a5 ? edgeLabel('A5', a5.summary) : null;

  // Диктор: передачи последнего такта (параллельные агенты — вместе)
  const ended = steps.filter((x) => x.endMs !== null);
  const lastEnd = Math.max(-1, ...ended.map((x) => x.endMs ?? -1));
  const announce = s.motion
    ? ended.filter((x) => (x.endMs ?? -1) >= lastEnd - 100).map(transferText).filter(Boolean).join('. ')
    : '';
  const summaryText = ended.map(transferText).filter(Boolean).join('. ');
  const pathId = (e: EdgeGeom) => `g${uid}-${e.id}`;

  return (
    <div
      className="g-stage" data-testid="stage-graph" data-viz="graph" data-motion={s.motion ? 'on' : 'off'}
      data-showing={showing ? 'on' : 'off'}
    >
      <svg
        className="g-svg" viewBox={`0 0 ${VIEW_W} ${VIEW_H}`} role="img"
        aria-label={summaryText ? `Передачи между агентами: ${summaryText}` : 'Граф передачи между агентами'}
      >
        <defs>
          <marker id={`g${uid}-head`} viewBox="0 0 10 10" refX="4" refY="5" markerWidth="3.4" markerHeight="3.4" orient="auto">
            <path className="g-head" d="M1 1 L9 5 L1 9 Z" />
          </marker>
          <marker id={`g${uid}-head-on`} viewBox="0 0 10 10" refX="4" refY="5" markerWidth="3.4" markerHeight="3.4" orient="auto">
            <path className="g-head g-head-on" d="M1 1 L9 5 L1 9 Z" />
          </marker>
        </defs>

        {/* Трубы: подложка, затем окрашенная часть с отправленным результатом; дуга возврата — только если он был */}
        {edges.map(({ edge, step, cached }) => (edge.back && !step ? null : (
          <g key={edge.id} className="g-edge" data-edge={edge.id} data-back={edge.back ? 'on' : 'off'}>
            <path
              id={pathId(edge)} className="g-track" d={edge.d}
              markerEnd={edge.back ? `url(#g${uid}-head${step ? '-on' : ''})` : undefined}
            />
            {step && (
              <path
                key={`${s.gen}|${step.key}`} className="g-flow" d={edge.d} pathLength={1}
                data-cached={cached ? 'on' : 'off'} data-fresh={fresh(step) ? 'on' : 'off'}
              />
            )}
          </g>
        )))}

        {/* Посылки едут поверх труб, но под подписями и узлами */}
        <g className="g-parcels">
          {edges.map(({ edge, step, cached }) => step && fresh(step) && (
            <Parcel
              key={`${s.gen}|${step.key}|${edge.id}`} pathId={pathId(edge)}
              tone={edge.back ? 'back' : cached ? 'cached' : 'fresh'}
            />
          ))}
        </g>

        {edges.map(({ edge, step, label, cached }) => step && label && (
          <Label key={`${s.gen}|${step.key}|${edge.id}`} edge={edge} label={label} cached={cached} fresh={fresh(step)} />
        ))}

        {FLOW_AGENTS.map((a) => {
          const g = NODES[a];
          const { st, sub } = nodes[a];
          const top = g.side === 'top';
          const showSub = Boolean(sub);
          return (
            <g key={a} className="g-node" data-testid={`agent-${a}`} data-st={st} data-side={g.side}>
              <circle className="g-ring" cx={g.x} cy={g.y} r={NODE_R + 11} />
              <circle className="g-disc" cx={g.x} cy={g.y} r={NODE_R} />
              <text className="g-id" x={g.x} y={g.y} textAnchor="middle" dominantBaseline="central">{a}</text>
              <text
                className="g-name" x={top ? g.x : g.x + NODE_R + 18} y={top ? g.y - NODE_R - 22 : g.y - (showSub || a === 'A5' ? 6 : -8)}
                textAnchor={top ? 'middle' : 'start'}
              >
                {agentName(a)}
              </text>
              {showSub && (
                <text
                  className="g-sub" data-st={st} x={top ? g.x : g.x + NODE_R + 18}
                  y={top ? g.y + NODE_R + 40 : g.y + 24} textAnchor={top ? 'middle' : 'start'}
                >
                  {sub}
                </text>
              )}
            </g>
          );
        })}

        {/* Итог A5: сколько файлов легло в папку прогона — под именем «Документы» */}
        {a5 && a5Label && !nodes.A5.sub && (
          <text
            key={`${s.gen}|${a5.key}`} className="g-label g-out" x={NODES.A5.x + NODE_R + 18} y={NODES.A5.y + 26}
            data-fresh={fresh(a5) ? 'on' : 'off'} data-pipe="off" data-cached="off"
          >
            {a5Label[0].map((p, j) => <tspan key={j} className={p.num ? 'g-num' : undefined}>{p.text}</tspan>)}
          </text>
        )}
      </svg>

      <p className="g-clock" aria-hidden="true">
        <StageClock stage={stage} events={events} run={run} timerStart={timerStart} timerSeconds={timerSeconds} />
        <span className="g-unit">с</span>
      </p>
      <p className="sr" aria-live="polite">{announce}</p>
    </div>
  );
}

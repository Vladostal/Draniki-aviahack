// Вкладка дока «Журнал»: как прошёл расчёт.
// - «Агенты»: шесть агентов в порядке работы; у готового прогона — режим, время и сводка из manifest (run.agents),
//   во время расчёта — состояние по событиям: ждёт / считает / готово / ошибка.
// - «Проверки»: инварианты готового прогона (orchestrator/checks.py) — выполнена / нарушена и подробности.
// - «События»: журнал прогона по времени; возврат A4 → A3 показан с отказами (операция, станок, причина).
// data-testid: log-tab, log-agents, log-agent-<A1…>, log-checks, log-check-<check_id>, log-events, log-event-<n>.

import { useEffect, useRef, type ReactNode } from 'react';
import { DASH, agentName, cap, reasonRu, ruText, seconds } from '../../format';
import type { AgentId, AgentTiming, Invariant, JobEvent, Refusal, RunSummary } from '../../types';
import { PartSwitch, Ref, usePart } from '../kit';
import { clock, eventRu, invariantRu } from './text';
import './LogTab.css';

/** Свойства вкладки «Журнал». */
export interface LogTabProps {
  /** Открытый прогон; null — прогона ещё нет. */
  run: RunSummary | null;
  /** События идущего расчёта (SSE /api/jobs/<id>/events). */
  events: JobEvent[];
  /** Идёт расчёт: состояния агентов берутся из событий. */
  running: boolean;
}

/** Агенты в порядке работы: A1, A2 и A6 параллельно, затем A3 ⇄ A4 и A5. */
export const AGENT_ORDER: readonly AgentId[] = ['A1', 'A2', 'A6', 'A3', 'A4', 'A5'];

/** Состояние агента во время расчёта. */
export type AgentState = 'wait' | 'run' | 'done' | 'fail';

/** Состояние агента по-русски. */
export const STATE_RU: Record<AgentState, string> = { wait: 'ждёт', run: 'считает', done: 'готово', fail: 'ошибка' };
const STATE_DOT: Record<AgentState, string> = { wait: 'off', run: 'warn', done: 'ok', fail: 'bad' };
const STATE_TONE: Record<AgentState, string> = { wait: 'dim', run: '', done: '', fail: 'bad' };

/** Агент по событиям расчёта. */
export interface AgentLive {
  state: AgentState;
  /** Итерация A3/A4; null — агент без итераций. */
  iteration: number | null;
  /** Сводка последнего результата или текст ошибки. */
  summary: string | null;
  questions: number | null;
  /** Время последнего расчёта: от started до результата. */
  seconds: number | null;
}

const RESULT_KINDS = new Set(['output', 'recomputed', 'cache_hit', 'external']);

/**
 * Состояния агентов по событиям: started → считает, результат → готово, failed → ошибка.
 * Возврат A4 → A3 (replan) снова ставит обоих в очередь: маршрут и карты будут пересчитаны.
 */
export function agentLive(events: readonly JobEvent[]): Record<AgentId, AgentLive> {
  const live = Object.fromEntries(
    AGENT_ORDER.map((id) => [id, { state: 'wait', iteration: null, summary: null, questions: null, seconds: null }]),
  ) as Record<AgentId, AgentLive>;
  const startedAt: Partial<Record<AgentId, number>> = {};
  for (const e of events) {
    const a = live[e.agent as AgentId];
    if (!a) continue;
    const id = e.agent as AgentId;
    if (e.kind === 'started') {
      a.state = 'run';
      a.iteration = e.iteration ?? a.iteration;
      startedAt[id] = Date.parse(e.ts);
    } else if (RESULT_KINDS.has(e.kind)) {
      a.state = 'done';
      a.summary = e.summary ?? a.summary;
      a.questions = e.questions ?? a.questions;
      const from = startedAt[id];
      const to = Date.parse(e.ts);
      a.seconds = from !== undefined && !Number.isNaN(from) && !Number.isNaN(to) ? Math.max(0, (to - from) / 1000) : a.seconds;
    } else if (e.kind === 'failed') {
      a.state = 'fail';
      a.summary = e.message ?? a.summary;
    } else if (e.kind === 'replan') {
      live.A3.state = 'wait';
      live.A4.state = 'wait';
    }
  }
  return live;
}

/** Режим агента из manifest с заглавной буквы не пишем: это значение столбца, а не фраза. */
const modeText = (a: AgentTiming | undefined): string => (a?.mode ? ruText(a.mode) : DASH);

/** Таблица агентов: состояние, режим, время и сводка. */
function Agents({ run, events, running }: { run: RunSummary | null; events: readonly JobEvent[]; running: boolean }) {
  const live = agentLive(events);
  const failed = new Set(events.filter((e) => e.kind === 'failed').map((e) => e.agent));
  return (
    <table className="grid" data-testid="log-agents">
      <thead>
        <tr>
          <th className="fit">Агент</th><th className="fit">Название</th><th>{running ? 'Состояние' : 'Режим'}</th>
          <th className="fit n">Время, с</th><th>Результат</th><th className="fit n wide">Вопросы</th>
        </tr>
      </thead>
      <tbody>
        {AGENT_ORDER.map((id) => {
          const done = run?.agents?.find((a) => a.agent === id);
          const now = live[id];
          // Готовый прогон читаем из manifest; идущий расчёт и упавший агент — из событий
          const fromEvents = running || !done;
          const state: AgentState | null = fromEvents ? now.state : failed.has(id) ? 'fail' : null;
          const summary = fromEvents ? now.summary : done.summary;
          const secs = fromEvents ? now.seconds : done.seconds;
          const questions = fromEvents ? now.questions : done.questions;
          const iteration = state === 'run' && now.iteration && now.iteration > 1 ? `, итерация ${now.iteration}` : '';
          return (
            <tr key={id} data-testid={`log-agent-${id}`} data-state={state ?? 'done'}>
              <td className="fit c">{id}</td>
              <td className="fit">{agentName(id)}</td>
              <td title={!fromEvents ? modeText(done) : undefined}>
                {state
                  ? <span className={STATE_TONE[state] || undefined}><span className={`dot ${STATE_DOT[state]}`} />{STATE_RU[state]}{iteration}</span>
                  : modeText(done)}
              </td>
              <td className="fit n">{secs != null ? seconds(secs) : DASH}</td>
              <td title={summary ? ruText(summary) : undefined}>{summary ? ruText(summary) : DASH}</td>
              <td className={`fit n wide${questions ? ' warn' : ''}`}>{questions != null ? questions : DASH}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/** Таблица проверок готового прогона. */
function Checks({ list }: { list: readonly Invariant[] }) {
  return (
    <table className="grid" data-testid="log-checks">
      <thead><tr><th>Проверка</th><th className="fit">Результат</th><th>Подробности</th></tr></thead>
      <tbody>
        {list.map((c, i) => {
          const details = (c.details || []).map(ruText);
          return (
            <tr key={c.check_id ?? i} data-testid={`log-check-${c.check_id ?? i}`}>
              <td className="wrap">{invariantRu(c.check_id)}</td>
              <td className={`fit ${c.ok === true ? 'ok' : c.ok === false ? 'bad' : 'dim'}`}>
                {c.ok === true ? 'выполнена' : c.ok === false ? 'нарушена' : 'не проверялась'}
              </td>
              <td className="wrap">{details.length ? details.join('; ') : <span className="dim">{DASH}</span>}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/** Отказ A4 одной фразой: «060 на M03: державка не подходит станку»; коды — ссылки. */
function RefusalText({ refusal, run }: { refusal: Refusal; run: RunSummary | null }) {
  const seq = run?.route?.ops.find((o) => o.op_code === refusal.op || o.seq === refusal.op)?.seq;
  const reason = reasonRu(refusal.reason_code) ?? refusal.reason_code;
  return (
    <span className="log-refusal">
      {seq ? <Ref to={{ t: 'op', id: seq }} title={refusal.op}>{seq}</Ref> : <span className="c">{refusal.op}</span>}
      {refusal.machine && <> на <Ref to={{ t: 'machine', id: refusal.machine }}>{refusal.machine}</Ref></>}
      {reason ? `: ${reason}` : ''}
    </span>
  );
}

/** Текст столбца «Сводка»: сводка результата, отказы возврата или сообщение об ошибке. */
function eventDetails(e: JobEvent, run: RunSummary | null): ReactNode {
  if (e.kind === 'failed') return e.message ? ruText(e.message) : DASH;
  if (e.kind === 'replan' && e.refusals?.length) {
    return e.refusals.map((r, i) => <RefusalText key={`${r.op}-${r.machine}-${i}`} refusal={r} run={run} />);
  }
  const parts = [e.summary ? ruText(e.summary) : '', e.questions ? `вопросов: ${e.questions}` : ''].filter(Boolean);
  return parts.length ? parts.join('; ') : <span className="dim">{DASH}</span>;
}

/** Название события с номером итерации A3/A4, начиная со второй. */
function eventTitle(e: JobEvent): string {
  const text = eventRu(e.kind);
  return e.iteration && e.iteration > 1 && e.kind === 'started' ? `${text}, итерация ${e.iteration}` : text;
}

/** Таблица событий журнала. */
function Events({ events, run, running }: { events: readonly JobEvent[]; run: RunSummary | null; running: boolean }) {
  return (
    <table className="grid" data-testid="log-events">
      <thead><tr><th className="fit">Время</th><th className="fit">Агент</th><th className="fit">Событие</th><th>Сводка</th></tr></thead>
      <tbody>
        {events.map((e, i) => {
          const tone = e.kind === 'failed' ? 'bad' : e.kind === 'replan' || e.kind === 'replan_limit' ? 'warn' : '';
          const name = agentName(e.agent);
          return (
            <tr key={`${e.ts}-${e.agent}-${e.kind}-${i}`} data-testid={`log-event-${i}`} data-kind={e.kind}>
              <td className="fit c" title={e.ts}>{clock(e.ts) || DASH}</td>
              <td className="fit">
                {name && name !== e.agent ? <><span className="c wide">{e.agent} </span>{name}</> : e.agent === 'runner' ? 'Расчёт' : e.agent}
              </td>
              <td className={`fit ${tone}`}>{cap(eventTitle(e))}</td>
              <td className="wrap" title={e.file}>{eventDetails(e, run)}</td>
            </tr>
          );
        })}
        {running && (
          <tr className="log-live"><td colSpan={4}>Расчёт идёт</td></tr>
        )}
      </tbody>
    </table>
  );
}

/** Вкладка «Журнал»: агенты, проверки и события прогона. */
export function LogTab({ run, events, running }: LogTabProps) {
  // Идущий расчёт показываем по его событиям; готовый прогон — по журналу из manifest
  const shown = running ? events : run?.events?.length ? run.events : run ? [] : events;
  const checks = !running && run ? run.invariants || [] : [];
  const broken = checks.filter((c) => c.ok === false).length;
  const idle = !running && !run && !shown.length;

  // Во время расчёта новые события приходят снизу: держим их в видимой области
  const feed = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (running && feed.current) feed.current.scrollTop = feed.current.scrollHeight;
  }, [running, shown.length]);

  // На экране один раздел: агенты, проверки или события
  const [part, setPartId] = usePart<'agents' | 'checks' | 'events'>('log', 'agents');
  return (
    <div className="log-tab parts" data-testid="log-tab">
      <PartSwitch
        label="Раздел журнала" value={part} onChange={setPartId}
        items={[
          { id: 'agents', label: 'Агенты' },
          { id: 'checks', label: 'Проверки', note: checks.length ? (broken ? `нарушено ${broken}` : 'все выполнены') : null, tone: broken ? 'bad' : 'ok' },
          { id: 'events', label: 'События', note: shown.length || null },
        ]}
      />
      <div className="cols log-cols one">
        <section data-on={part === 'agents'}>
          <div className="sub-head name">Агенты</div>
          <div className="sub-body">
            {idle ? <p className="empty">Журнал появится после расчёта</p> : <Agents run={run} events={shown} running={running} />}
          </div>
        </section>
        <section data-on={part === 'checks'}>
          <div className="sub-head name">
            Проверки{checks.length > 0 && (broken ? <span className="bad">нарушено: {broken}</span> : <span className="ok">все выполнены</span>)}
          </div>
          <div className="sub-body">
            {checks.length
              ? <Checks list={checks} />
              : <p className="empty">{running ? 'Проверки выполняются после расчёта' : 'Проверок нет'}</p>}
          </div>
        </section>
        <section data-on={part === 'events'}>
          <div className="sub-head name">События{shown.length ? `: ${shown.length}` : ''}</div>
          <div ref={feed} className="sub-body">
            {shown.length || running
              ? <Events events={shown} run={run} running={running} />
              : <p className="empty">Событий нет</p>}
          </div>
        </section>
      </div>
    </div>
  );
}

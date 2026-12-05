// Ход агентов по журналу событий events.jsonl: шаги (запуски агентов) с реальным временем и входами,
// и проигрыватель для сцены. Живой расчёт идёт ~4 с, A3/A4/A5 укладываются в десятки миллисекунд,
// поэтому показ идёт тактами: не чаще minStepMs, а повтор растягивает реальный журнал до 6–9 с.
// Чистые функции (buildTimeline, groupBeats, replaySchedule) не зависят от React и DOM.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AGENTS, LEVEL_RU } from './format';
import type { AgentId, JobEvent, Refusal, RiskLevel } from './types';

/* ---------- Шаги ---------- */

/** Агенты конвейера в порядке схемы: A1, A2, A6 параллельно → A3 ⇄ A4 → A5. */
export const FLOW_AGENTS: readonly AgentId[] = ['A1', 'A2', 'A6', 'A3', 'A4', 'A5'];

/** Состояние шага: running — агент ещё считает; остальное — вид завершающего события. */
export type StepKind =
  | 'running' | 'output' | 'recomputed' | 'cache_hit' | 'external' | 'replan' | 'replan_limit' | 'failed';

/** Один запуск агента: от started до события результата (или мгновенный — результат без started). */
export interface FlowStep {
  /** Уникальный ключ в пределах прогона: «A3.2.0» — агент, итерация, номер запуска агента. */
  key: string;
  agent: AgentId;
  kind: StepKind;
  /** Итерация A3/A4 (у остальных агентов — 1). */
  iteration: number;
  /** Начало и конец, мс от первого события журнала (реальные); endMs = null — ещё считает. */
  startMs: number;
  endMs: number | null;
  /** Сводка результата (runner.agent_facts) и число вопросов технологу. */
  summary: string | null;
  questions: number;
  /** От каких агентов пришли входы: A3 ← A1, A2, A6; A3 ← A4 при replan; A4 ← A3; A5 ← A4 и остальные. */
  from: AgentId[];
  /** Отказы A4, вернувшие операции в A3 (только у шага A4 с kind = replan). */
  refusals: Refusal[];
  /** Файл результата в папке прогона. */
  file: string | null;
  /** Текст ошибки у failed. */
  message: string | null;
}

/** События, которыми агент завершает запуск. */
const FINISH = new Set<string>(['output', 'recomputed', 'cache_hit', 'external', 'replan_limit', 'failed']);

const isAgent = (agent: string): agent is AgentId => (FLOW_AGENTS as readonly string[]).includes(agent);

/** Входы агента по схеме конвейера; A3 на итерации больше 1 получает отказы от A4. */
export function inputsOf(agent: AgentId, iteration: number): AgentId[] {
  switch (agent) {
    case 'A3': return iteration > 1 ? ['A4'] : ['A1', 'A2', 'A6'];
    case 'A4': return ['A3'];
    case 'A5': return ['A4', 'A1', 'A2', 'A6', 'A3'];
    default: return [];
  }
}

/** Миллисекунды эпохи по ts события; битая метка — NaN. */
const epoch = (e: JobEvent): number => Date.parse(e.ts);

/**
 * Шаги прогона по событиям: каждый started открывает шаг, событие результата его закрывает.
 * replan помечает последний шаг A4 этой итерации (kind = replan, refusals). Результат без started
 * (replan_limit у A3) даёт мгновенный шаг. События runner и llm шагов не дают.
 */
export function buildTimeline(events: readonly JobEvent[]): FlowStep[] {
  const steps: FlowStep[] = [];
  if (!events.length) return steps;
  const t0 = epoch(events[0]);
  const open = new Map<AgentId, FlowStep>();
  const runs: Partial<Record<AgentId, number>> = {};
  const lastIter: Partial<Record<AgentId, number>> = {};
  let prevMs = 0;

  const create = (agent: AgentId, iteration: number, ms: number): FlowStep => {
    const n = runs[agent] ?? 0;
    runs[agent] = n + 1;
    lastIter[agent] = iteration;
    const step: FlowStep = {
      key: `${agent}.${iteration}.${n}`, agent, kind: 'running', iteration, startMs: ms, endMs: null,
      summary: null, questions: 0, from: inputsOf(agent, iteration), refusals: [], file: null, message: null,
    };
    steps.push(step);
    return step;
  };

  for (const e of events) {
    const raw = epoch(e) - t0;
    // Битая метка времени — берём время предыдущего события, чтобы шкала не ломалась
    const ms = Number.isFinite(raw) ? Math.max(0, raw) : prevMs;
    prevMs = ms;
    if (!isAgent(e.agent)) continue;
    const agent = e.agent;
    if (e.kind === 'started') {
      // Незакрытый прежний запуск (не должно быть) остаётся running
      open.set(agent, create(agent, e.iteration ?? 1, ms));
    } else if (FINISH.has(e.kind)) {
      const step = open.get(agent) ?? create(agent, e.iteration ?? lastIter[agent] ?? 1, ms);
      open.delete(agent);
      step.kind = e.kind as StepKind;
      step.endMs = ms;
      step.summary = e.summary ?? step.summary;
      step.questions = e.questions ?? step.questions;
      step.file = e.file ?? step.file;
      step.message = e.message ?? null;
    } else if (e.kind === 'replan') {
      const iteration = e.iteration ?? lastIter[agent] ?? 1;
      const own = steps.filter((s) => s.agent === agent);
      const step = own.reverse().find((s) => s.iteration === iteration) ?? create(agent, iteration, ms);
      step.kind = 'replan';
      step.refusals = e.refusals ?? [];
      step.endMs ??= ms;
    }
  }
  return steps;
}

/* ---------- Подписи шагов ---------- */

const SUPERSCRIPT: Record<string, string> = {
  '0': '⁰', '1': '¹', '2': '²', '3': '³', '4': '⁴', '5': '⁵', '6': '⁶', '7': '⁷', '8': '⁸', '9': '⁹', '-': '⁻',
};

/**
 * Сводка runner.agent_facts по-русски для экрана: десятичная запятая, степень десяти надстрочно,
 * уровни риска словами. «M01 3.0e-07 (low)» → «M01 3,0 × 10⁻⁷ (низкий)».
 */
export function factsRu(summary: string): string {
  return summary
    .replace(/\((low|medium|high|unknown)\)/g, (_, level: RiskLevel) => `(${LEVEL_RU[level]})`)
    .replace(/(\d+(?:\.\d+)?)e([+-]?)0*(\d+)/g, (_, m: string, sign: string, exp: string) =>
      `${m.replace('.', ',')} × 10${[...(sign === '-' ? '-' : '') + exp].map((c) => SUPERSCRIPT[c]).join('')}`)
    .replace(/(\d)\.(\d)/g, '$1,$2');
}

/** Имя агента по схеме: «Нормативы», «Геометрия»… */
export const agentName = (agent: AgentId): string => AGENTS.find((a) => a.id === agent)?.name ?? agent;

/** Что сделал шаг, одной строкой для сцены: сводка результата, «считает», «вернул OP50 (M03) в A3»… */
export function stepText(step: FlowStep): string {
  switch (step.kind) {
    case 'running': return step.iteration > 1 ? `итерация ${step.iteration}` : 'считает';
    case 'replan': {
      const ops = step.refusals.map((r) => (r.machine ? `${r.op} (${r.machine})` : r.op)).join(', ');
      return ops ? `вернул ${ops} в A3` : 'вернул маршрут в A3';
    }
    case 'failed': return step.message || 'ошибка';
    case 'cache_hit': return step.summary ? `${factsRu(step.summary)}, из базового прогона` : 'из базового прогона';
    default: return step.summary ? factsRu(step.summary) : 'готово';
  }
}

/* ---------- Такты показа ---------- */

/** Окно, в котором одновременные события разных агентов показываются одним тактом, мс. */
export const BEAT_JOIN_MS = 100;
/** Длительность повтора при speed = 1, мс (требование: 6–9 с). */
export const REPLAY_MS = 7500;
/** Доля реальных интервалов в расписании повтора; остальное — равные такты. */
const REAL_SHARE = 0.5;

/** Фаза события для склейки тактов: старт или завершение; null — событие без своей картинки. */
function phase(e: JobEvent): 'start' | 'finish' | 'other' | null {
  if (!isAgent(e.agent)) return null;
  if (e.kind === 'started') return 'start';
  if (FINISH.has(e.kind)) return 'finish';
  if (e.kind === 'replan') return 'other';
  return null;
}

/**
 * Такты показа: индексы (не включая) конца каждого такта. В один такт склеиваются подряд идущие
 * события одной фазы от разных агентов в пределах BEAT_JOIN_MS — параллельный старт A1/A2/A6
 * или почти одновременное завершение A1/A2/A6 при перезапуске. События runner и llm едут
 * в текущем такте. Пример базового прогона: 12 событий → 10 тактов.
 */
export function groupBeats(events: readonly JobEvent[]): number[] {
  const ends: number[] = [];
  let beatPhase: 'start' | 'finish' | 'other' | null = null;
  let beatAgents = new Set<string>();
  let beatTs = NaN;
  events.forEach((e, i) => {
    const p = phase(e);
    // Событие без картинки (или ведущие такие события) едет в текущем такте
    const joins = p === null || beatPhase === null || (
      beatPhase === p && p !== 'other' && !beatAgents.has(e.agent) && Math.abs(epoch(e) - beatTs) <= BEAT_JOIN_MS
    );
    if (joins && ends.length) ends[ends.length - 1] = i + 1;
    else ends.push(i + 1);
    if (p === null) return;
    if (joins && beatPhase !== null) { beatAgents.add(e.agent); return; }
    beatPhase = p;
    beatAgents = new Set([e.agent]);
    beatTs = epoch(e);
  });
  return ends;
}

/**
 * Расписание повтора: время показа каждого такта, мс от начала повтора. Первый такт — 0, последний —
 * totalMs. Положение такта — смесь реального времени его первого события и равного шага, поэтому
 * долгий расчёт A6 остаётся заметно длиннее, а A3/A4/A5 (десятки мс) не сливаются в один кадр.
 */
export function replaySchedule(events: readonly JobEvent[], totalMs: number = REPLAY_MS): number[] {
  const ends = groupBeats(events);
  const n = ends.length;
  if (n <= 1) return ends.map(() => 0);
  const t0 = epoch(events[0]);
  const starts = ends.map((_, i) => (i === 0 ? 0 : ends[i - 1]));
  const real = starts.map((s) => {
    const v = epoch(events[s]) - t0;
    return Number.isFinite(v) ? Math.max(0, v) : 0;
  });
  // Монотонность реального времени (на случай сбитых часов)
  for (let i = 1; i < n; i++) real[i] = Math.max(real[i], real[i - 1]);
  const span = real[n - 1];
  return real.map((r, i) => {
    const uniform = i / (n - 1);
    const linear = span > 0 ? r / span : uniform;
    return Math.round((REAL_SHARE * linear + (1 - REAL_SHARE) * uniform) * totalMs);
  });
}

/* ---------- Проигрыватель ---------- */

/** Пользователь просит меньше движения: сцена сразу в конечном состоянии. */
export const prefersReducedMotion = (): boolean =>
  typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;

/** Ключ события для проверки, что новый журнал продолжает показанный. */
const eventKey = (e: JobEvent) => `${e.ts}|${e.agent}|${e.kind}|${e.iteration ?? ''}`;

/** true, если первые count событий prev совпадают с началом next. */
function continues(prev: readonly JobEvent[], next: readonly JobEvent[], count: number): boolean {
  if (count > next.length) return false;
  for (let i = 0; i < count; i++) if (eventKey(prev[i]) !== eventKey(next[i])) return false;
  return true;
}

export interface PlaybackOptions {
  /** Журнал событий: живой job.events во время расчёта или run.events после. */
  events: readonly JobEvent[];
  /** Идёт живой расчёт: новые события показываются очередью. */
  live: boolean;
  /** Не чаще одного такта за столько мс (живой режим). */
  minStepMs?: number;
  /** Длительность повтора при speed = 1, мс. */
  replayMs?: number;
}

export interface Playback {
  /** Показанные события (начало журнала). */
  events: JobEvent[];
  /** Шаги по показанным событиям (buildTimeline). */
  steps: FlowStep[];
  /** Сколько событий показано и сколько всего. */
  shown: number;
  total: number;
  /** Реальное время последнего показанного события от первого, мс; null — ничего не показано. */
  atMs: number | null;
  /** В очереди или повторе ещё есть непоказанные события. */
  pending: boolean;
  /** Идёт повтор replay(). */
  replaying: boolean;
  /** Повтор по реальному журналу: speed = 1 — REPLAY_MS (7,5 с), 2 — вдвое быстрее. */
  replay: (speed?: number) => void;
}

/**
 * Проигрыватель хода агентов. Живой режим: события показываются по мере прихода, но не чаще minStepMs
 * на такт (лишнее ждёт в очереди); таймер расчёта сцена ведёт отдельно, по реальному времени.
 * Новый журнал, продолжающий показанный (job.events → run.events), очередь не сбрасывает; другой
 * журнал вне живого режима (прогон из истории) показывается сразу целиком. replay(speed) проигрывает
 * журнал заново по replaySchedule. При prefers-reduced-motion — всегда конечное состояние.
 */
export function useAgentPlayback({ events, live, minStepMs = 650, replayMs = REPLAY_MS }: PlaybackOptions): Playback {
  const [shown, setShownState] = useState(() => (live && !prefersReducedMotion() ? 0 : events.length));
  const [replaying, setReplaying] = useState(false);

  const eventsRef = useRef<readonly JobEvent[]>(events);
  const shownRef = useRef(shown);
  /** Date.now() последнего такта очереди (Date, а не performance: его подменяют фальшивые таймеры тестов). */
  const lastRevealRef = useRef<number | null>(null);
  const queueTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const replayTimers = useRef<ReturnType<typeof setTimeout>[]>([]);
  const replayingRef = useRef(false);
  /** Текущий журнал пришёл из живого расчёта: после его конца очередь дорабатывает, а не прыгает в конец. */
  const liveJournalRef = useRef(live);
  const optsRef = useRef({ minStepMs, replayMs });
  optsRef.current = { minStepMs, replayMs };

  const setShown = useCallback((n: number) => { shownRef.current = n; setShownState(n); }, []);

  const clearTimers = useCallback(() => {
    if (queueTimer.current !== null) clearTimeout(queueTimer.current);
    queueTimer.current = null;
    for (const t of replayTimers.current) clearTimeout(t);
    replayTimers.current = [];
    replayingRef.current = false;
    setReplaying(false);
  }, []);

  /** Следующий такт очереди: не раньше minStepMs после предыдущего. */
  const pump = useCallback(function pumpQueue() {
    if (queueTimer.current !== null || replayingRef.current) return;
    const evs = eventsRef.current;
    const next = groupBeats(evs).find((end) => end > shownRef.current);
    if (next === undefined) return;
    if (prefersReducedMotion()) { setShown(evs.length); return; }
    const last = lastRevealRef.current;
    const wait = last === null ? 0 : Math.max(0, last + optsRef.current.minStepMs - Date.now());
    queueTimer.current = setTimeout(() => {
      queueTimer.current = null;
      lastRevealRef.current = Date.now();
      setShown(next);
      pumpQueue();
    }, wait);
  }, [setShown]);

  useEffect(() => {
    const prev = eventsRef.current;
    eventsRef.current = events;
    if (prefersReducedMotion()) {
      clearTimers();
      setShown(events.length);
      return;
    }
    const same = continues(prev, events, shownRef.current);
    if (live) {
      // Живой расчёт: новый журнал — с пустой сцены, продолжение — в очередь
      if (!same || !liveJournalRef.current) {
        clearTimers();
        lastRevealRef.current = null;
        setShown(0);
      }
      liveJournalRef.current = true;
    } else if (!same || !liveJournalRef.current) {
      // Прогон из истории (или другой журнал) — сразу целиком; повтор — кнопкой
      clearTimers();
      liveJournalRef.current = false;
      setShown(events.length);
      return;
    }
    // Расчёт закончился (job.events → run.events) или идёт: очередь дорабатывает без сброса
    pump();
  }, [events, live, pump, clearTimers, setShown]);

  // Таймеры не переживают размонтирование
  useEffect(() => () => {
    if (queueTimer.current !== null) clearTimeout(queueTimer.current);
    queueTimer.current = null;
    for (const t of replayTimers.current) clearTimeout(t);
    replayTimers.current = [];
    replayingRef.current = false;
  }, []);

  const replay = useCallback((speed = 1) => {
    clearTimers();
    const evs = eventsRef.current;
    if (!evs.length) return;
    if (prefersReducedMotion()) { setShown(evs.length); return; }
    const ends = groupBeats(evs);
    const times = replaySchedule(evs, optsRef.current.replayMs / (speed > 0 ? speed : 1));
    replayingRef.current = true;
    setReplaying(true);
    setShown(0);
    replayTimers.current = ends.map((end, i) => setTimeout(() => {
      setShown(end);
      if (i < ends.length - 1) return;
      // Конец повтора: показать всё, что пришло за это время, и вернуть очередь
      replayTimers.current = [];
      replayingRef.current = false;
      setReplaying(false);
      lastRevealRef.current = Date.now();
      setShown(Math.max(end, eventsRef.current.length));
    }, times[i]));
  }, [clearTimers, setShown]);

  const visible = useMemo(() => events.slice(0, Math.min(shown, events.length)), [events, shown]);
  const steps = useMemo(() => buildTimeline(visible), [visible]);
  const atMs = visible.length ? Math.max(0, epoch(visible[visible.length - 1]) - epoch(visible[0])) || 0 : null;

  return {
    events: visible, steps, shown: visible.length, total: events.length, atMs,
    pending: visible.length < events.length, replaying, replay,
  };
}

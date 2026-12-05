// Каркас страницы: состояние, запуск расчёта с живым прогрессом, открытие прогонов и сравнение.
// Компоненты блоков в сеть не ходят: данные и колбэки приходят отсюда.
// Четыре экрана-вкладки (screens.ts). На каждом сверху самое важное, ниже то, что к нему относится.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createApi, HttpError } from './api';
import {
  announceAgents, collectChanges, ghostMoves, kitOfRun, opKey, pendingFromRun, runTime, statesFromEvents,
  statesFromRun, type AgentStates, type AnnouncedWords, type Iterations, type PendingChanges, type StageState,
} from './format';
import type { Job, JobEvent, JobKind, Kit, RerunRequest, RunListItem, RunRequest, RunSummary } from './types';
import { Banner, type BannerError } from './components/Banner';
import { SCREENS, screenFromHash, type ScreenId, type ScreenTab } from './screens';
import { Header } from './components/Header';
import { AgentStage, vizFromSearch } from './components/viz/AgentStage';
import { PartStage } from './components/part/PartStage';
import { OpBrief } from './components/part/OpBrief';
import { UploadKit } from './components/UploadKit';
import { Assistant } from './components/Assistant';
import { Hero } from './components/Hero';
import { DiffView, type DiffViewProps } from './components/DiffView';
import { RouteMap } from './components/RouteMap';
import { OpDetail } from './components/OpDetail';
import { Forecast } from './components/Forecast';
import { Conditions } from './components/Conditions';
import { Questions } from './components/Questions';
import { Docs } from './components/Docs';
import { History } from './components/History';

/** Период опроса /api/jobs, мс. */
const POLL_MS = 300;
/** Сколько сбоев опроса подряд терпим, прежде чем считать сервер недоступным. */
const MAX_MISSES = 6;
/** Пауза после показа хода агентов перед переходом на «Изменения», мс. */
const SHOW_PAUSE_MS = 900;
/** Запасной переход на «Изменения», если сцена не сообщила о конце показа, мс. */
const SHOW_FALLBACK_MS = 15000;

/** Пустой журнал: одна ссылка, чтобы сцена не считала его новым на каждом рендере. */
const NO_EVENTS: JobEvent[] = [];

const sleep = (ms: number) => new Promise<void>((resolve) => { setTimeout(resolve, ms); });
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
/** Безопасное декодирование id из адреса: битый %-код даёт undefined, а не URIError. */
const decodeId = (raw: string | undefined): string | undefined => {
  if (raw === undefined) return undefined;
  try { return decodeURIComponent(raw); } catch { return undefined; }
};

/** Идущий расчёт: вид задачи и деталь (для заголовка сцены). */
interface RunningJob {
  kind: JobKind;
  part: string | null;
}

/**
 * Ключ операции, выбранной при показе прогона. Тот же прогон — прежняя операция.
 * Другой прогон — главное изменение: заблокированная, перенесённая, прежняя, первая.
 */
function pickOp(run: RunSummary, current: string | null, sameRun: boolean): string | null {
  const ops = run.route?.ops || [];
  const keep = ops.some((o) => opKey(o) === current) ? current : null;
  if (sameRun && keep) return keep;
  const blocked = ops.find((o) => o.status === 'blocked');
  const moved = ghostMoves(run).map((m) => m.key).find((key) => ops.some((o) => opKey(o) === key));
  return (blocked ? opKey(blocked) : null) || moved || keep || (ops[0] ? opKey(ops[0]) : null);
}

/** Прогон из адреса #run=<id>; нет — undefined. */
const runFromHash = (hash: string): string | undefined => decodeId(/run=([^&]+)/.exec(hash)?.[1]);

export default function App() {
  const api = useMemo(() => createApi(), []);
  /** Визуализация хода агентов (?viz=, сейчас только graph). */
  const viz = useMemo(() => vizFromSearch(typeof location === 'undefined' ? '' : location.search), []);

  const [kits, setKits] = useState<Kit[]>([]);
  const [kitId, setKitId] = useState('');
  const [runs, setRuns] = useState<RunListItem[]>([]);
  const [run, setRun] = useState<RunSummary | null>(null);
  const [stage, setStage] = useState<StageState>('loading');
  const [busy, setBusyState] = useState(false);
  const [error, setError] = useState<BannerError | null>(null);
  const [job, setJob] = useState<RunningJob | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  /** Числа прогона стёрты ошибкой расчёта: до показа нового прогона сцена их не возвращает (как в clay). */
  const [metricsCleared, setMetricsCleared] = useState(false);
  const [agents, setAgents] = useState<AgentStates>(() => statesFromEvents([]));
  /** События живого расчёта (job.events): сцена показывает их во время расчёта и после ошибки. */
  const [liveEvents, setLiveEvents] = useState<JobEvent[]>(NO_EVENTS);
  const [timerStart, setTimerStart] = useState<number | null>(null);
  const [timerSeconds, setTimerSeconds] = useState<number | null>(null);
  const [announcement, setAnnouncement] = useState('');
  const [selectedOp, setSelectedOp] = useState<string | null>(null);
  const [pending, setPending] = useState<PendingChanges>({ machines: {}, batch: '', asOf: '', drop: '' });
  const [shownDiff, setShownDiff] = useState<DiffViewProps | null>(null);
  /** Текущий экран (вкладка в шапке): из адреса, иначе «Расчёт». Ссылка и состояние стартуют с одного значения. */
  const [initialScreen] = useState<ScreenId>(() => (typeof location === 'undefined' ? null : screenFromHash(location.hash)) ?? 'run');
  const [screen, setScreenState] = useState<ScreenId>(initialScreen);
  const screenRef = useRef<ScreenId>(initialScreen);

  // Значения для асинхронных обработчиков (опрос задачи не должен видеть устаревшее состояние).
  const busyRef = useRef(false);
  const kitsRef = useRef<Kit[]>([]);
  const runRef = useRef<RunSummary | null>(null);
  const runsRef = useRef<RunListItem[]>([]);
  const selectedRef = useRef<string | null>(null);
  /** Итерации A3/A4 живых прогонов: run_id → {A3, A4}. */
  const iterations = useRef<Record<string, Iterations>>({});
  const started = useRef(false);
  /** Номер последнего запроса openRun: ответ на устаревший запрос (или запрошенный до расчёта) отбрасывается. */
  const openSeq = useRef(0);
  /** После сравнения прогонов открыть «Изменения» и прокрутить к результату, когда React покажет секцию. */
  const scrollPending = useRef(false);
  /** Компонент смонтирован: цикл опроса после размонтирования останавливается. */
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  const setBusy = (value: boolean) => { busyRef.current = value; setBusyState(value); };
  const showError = (text: string, tail = '') => setError({ text, tail });
  const hideError = () => setError(null);
  /** Переключает экран; адрес хранит прогон и экран (#run=<id>&screen=<экран>). */
  const setScreen = useCallback((next: ScreenId) => {
    screenRef.current = next;
    setScreenState(next);
    window.scrollTo({ top: 0 });
    const id = runRef.current?.id;
    if (!api.mock && id) history.replaceState(null, '', `#run=${encodeURIComponent(id)}&screen=${next}`);
  }, [api]);
  /**
   * После перезапуска — экран «Изменения», когда граф доиграл ход агентов (AgentStage.onShowEnd) и прошла пауза.
   * Если оператор ушёл с «Расчёта» или открыл другой прогон, экран сам не меняется.
   */
  const diffAfterShow = useRef(false);
  const switchToDiff = useCallback((delay: number) => {
    setTimeout(() => {
      if (!alive.current || busyRef.current || !diffAfterShow.current) return;
      diffAfterShow.current = false;
      if (screenRef.current === 'run') setScreen('changes');
    }, delay);
  }, [setScreen]);
  const onShowEnd = useCallback(() => switchToDiff(SHOW_PAUSE_MS), [switchToDiff]);
  /** Граф ещё доигрывает живой расчёт: Hero держит «Идёт расчёт» и не показывает числа. */
  const [showing, setShowing] = useState(false);

  // Сравнение запускают из истории внизу «Изменений»: после commit секция уже видна, прокручиваем к ней.
  // Результат стоит первым на экране, поэтому прокрутка ведёт наверх, под шапку.
  useEffect(() => {
    if (!scrollPending.current || !shownDiff) return;
    scrollPending.current = false;
    setScreen('changes');
    document.getElementById('diff-block')?.scrollIntoView?.({ block: 'start' });
  }, [shownDiff, setScreen]);

  /** Показывает прогон: сцена, маршрут, условия, diff; адрес #run=<id>. */
  const showRun = useCallback((next: RunSummary) => {
    const sameRun = runRef.current?.id === next.id;
    runRef.current = next;
    setRun(next);
    const op = pickOp(next, selectedRef.current, sameRun);
    selectedRef.current = op;
    setSelectedOp(op);
    const kit = kitOfRun(next, kitsRef.current);
    if (kit) setKitId(kit.id);
    setStage('done');
    setJob(null);
    setFailure(null);
    setMetricsCleared(false);
    setAgents(statesFromRun(next, iterations.current[next.id]));
    setTimerStart(null);
    setTimerSeconds(next.duration_s);
    setPending(pendingFromRun(next));
    setShownDiff(next.diff ? { diff: next.diff, title: 'Что изменилось', before: null, after: null, runId: next.id } : null);
    if (!api.mock) history.replaceState(null, '', `#run=${encodeURIComponent(next.id)}&screen=${screenRef.current}`);
  }, [api]);

  /** Обновляет историю; quiet — без баннера (не затирать уже показанную ошибку расчёта). */
  const refreshRuns = useCallback(async (quiet = false) => {
    try {
      const list = await api.getRuns();
      runsRef.current = list;
      setRuns(list);
    } catch (e) {
      if (!quiet) showError(`История недоступна: ${message(e)}`);
    }
  }, [api]);

  const openRun = useCallback(async (id: string, scroll = false) => {
    // Во время расчёта другой прогон не открываем: сцена показывает живой прогресс
    if (busyRef.current) return;
    diffAfterShow.current = false;
    const seq = ++openSeq.current;
    // Ответ пришёл после запуска расчёта или после более позднего «Открыть» — устарел
    const stale = () => busyRef.current || seq !== openSeq.current || !alive.current;
    try {
      hideError();
      const next = await api.getRun(id);
      if (stale()) return;
      showRun(next);
      if (scroll) setScreen('run');
    } catch (e) {
      if (stale()) return;
      showError(`Не удалось открыть прогон ${id}: ${message(e)}`);
    }
  }, [api, showRun, setScreen]);

  /** Запуск расчёта и опрос /api/jobs каждые 300 мс до done или failed. */
  const runJob = useCallback(async (kind: JobKind, body: RunRequest | RerunRequest) => {
    if (busyRef.current) return;
    // Ответы openRun, запрошенные до расчёта, больше не показываются
    openSeq.current += 1;
    diffAfterShow.current = false;
    hideError();
    setBusy(true);
    let jobId: string;
    try {
      const startedJob = kind === 'run' ? await api.postRun(body as RunRequest) : await api.postRerun(body as RerunRequest);
      jobId = startedJob.job_id;
    } catch (e) {
      setBusy(false);
      showError(`Не удалось запустить расчёт: ${message(e)}`);
      return;
    }
    if (!alive.current) return;
    setScreen('run');
    const kitPart = kitsRef.current.find((k) => k.id === (body as RunRequest).kit)?.part ?? null;
    setJob({ kind, part: kind === 'run' ? kitPart : runRef.current?.part ?? null });
    setFailure(null);
    setStage('running');
    setAnnouncement(kind === 'run' ? 'Расчёт запущен' : 'Перезапуск запущен');
    setAgents(statesFromEvents([]));
    setLiveEvents(NO_EVENTS);
    // Таймер — время агентов, как duration_s прогона: стоит на нуле, пока процесс запускается,
    // и тикает с первого события журнала (с поправкой на его время)
    const t0 = performance.now();
    let timerFrom: number | null = null;
    setTimerStart(null);
    setTimerSeconds(0);

    let words: AnnouncedWords = {};
    let misses = 0;
    let last: Pick<Job, 'state' | 'events' | 'error' | 'run_id' | 'stderr_tail'> | null = null;
    let states = statesFromEvents([]);
    for (;;) {
      await sleep(POLL_MS);
      if (!alive.current) return;
      try {
        last = await api.getJob(jobId);
        misses = 0;
      } catch (e) {
        if (!alive.current) return;
        // 4xx — сервер ответил, но задачи нет (например, сервер перезапущен): ждать нечего
        const final = e instanceof HttpError && e.status >= 400 && e.status < 500;
        if (!final) {
          misses += 1;
          if (misses < MAX_MISSES) continue;
        }
        last = {
          state: 'failed', error: final ? message(e) : `Сервер не отвечает: ${message(e)}`, events: last?.events || [],
          run_id: last?.run_id ?? null, stderr_tail: '',
        };
      }
      if (!alive.current) return;
      if (timerFrom === null && last.events.length) {
        const lag = Date.now() - Date.parse(last.events[0].ts);
        timerFrom = performance.now() - (Number.isFinite(lag) ? Math.min(Math.max(lag, 0), POLL_MS * 4) : 0);
        setTimerStart(timerFrom);
      }
      states = statesFromEvents(last.events);
      if (last.state === 'failed') {
        for (const a of Object.values(states.st)) if (a.st === 'running') a.st = 'stopped';
      }
      setAgents(states);
      // Новый массив — только если журнал вырос: сцена не перезапускает очередь зря
      const polled = last.events;
      setLiveEvents((prev) => (polled.length !== prev.length ? polled : prev));
      const said = announceAgents(states, words);
      words = said.words;
      if (said.text) setAnnouncement(said.text);
      if (last.state === 'done' || last.state === 'failed') break;
    }
    if (last.run_id) iterations.current[last.run_id] = { A3: states.st.A3.iter, A4: states.st.A4.iter };

    const stop = (text: string, tail: string) => {
      setStage('failed');
      setFailure(text);
      setMetricsCleared(true);
      setTimerStart(null);
      setTimerSeconds((performance.now() - (timerFrom ?? t0)) / 1000);
      showError(text, tail);
      setBusy(false);
    };
    if (last.state === 'failed') {
      stop(last.error || 'Расчёт завершился с ошибкой', last.stderr_tail || '');
      setAnnouncement(`Расчёт остановлен: ${last.error || 'ошибка'}`);
      await refreshRuns(true);
      return;
    }
    if (!last.run_id) {
      stop('Расчёт завершён, но папка прогона не найдена', last.stderr_tail || '');
      setAnnouncement('Расчёт завершён, но папка прогона не найдена');
      await refreshRuns(true);
      return;
    }
    try {
      const done = await api.getRun(last.run_id);
      if (!alive.current) return;
      setBusy(false);
      await refreshRuns();
      showRun(done);
      // Заголовок «Идёт расчёт NP-03» нужен, пока граф доигрывает журнал (showing)
      setJob({ kind, part: done.part });
      // Итог — время прогона из сводки (duration_s), то же, что при повторном открытии
      if (done.duration_s == null) setTimerSeconds((performance.now() - (timerFrom ?? t0)) / 1000);
      setAnnouncement('Расчёт завершён');
      if (done.diff) {
        diffAfterShow.current = true;
        switchToDiff(SHOW_FALLBACK_MS);
      }
    } catch (e) {
      if (!alive.current) return;
      // Сцену останавливаем как при ошибке: иначе таймер и фреза крутятся без расчёта
      const text = `Расчёт завершён, но результат не загрузился: ${message(e)}`;
      stop(text, '');
      setAnnouncement(text);
      await refreshRuns(true);
    }
  }, [api, refreshRuns, showRun, setScreen, switchToDiff]);

  const onRun = () => {
    if (!kitId) { showError('Комплект не выбран'); return; }
    void runJob('run', { kit: kitId, as_of: null });
  };

  /** Свой комплект принят сервером: он в списке, выбран и сразу считается на экране «Расчёт». */
  const [uploadOpen, setUploadOpen] = useState(false);
  const onUploaded = async (kit: Kit) => {
    setUploadOpen(false);
    try {
      const list = await api.getKits();
      kitsRef.current = list;
      setKits(list);
    } catch {
      kitsRef.current = [...kitsRef.current, kit];
      setKits(kitsRef.current);
    }
    setKitId(kit.id);
    setScreen('run');
    void runJob('run', { kit: kit.id, as_of: null });
  };

  const onRerun = (body: RerunRequest) => {
    const current = runRef.current;
    if (!current) return;
    // Повторная проверка черновика: компонент мог прислать устаревшее тело
    if (collectChanges(current, pending).errors.length) return;
    void runJob('rerun', body);
  };

  /** Сравнение двух прогонов: открывается прогон «после», чтобы шапка и условия относились к сравнению. */
  const onCompare = async (before: string, after: string) => {
    if (busyRef.current) return;
    const seq = ++openSeq.current;
    try {
      hideError();
      const current = runRef.current;
      const [diff, afterRun] = await Promise.all([
        api.compareRuns(before, after),
        current?.id === after ? Promise.resolve(current) : api.getRun(after),
      ]);
      if (busyRef.current || seq !== openSeq.current || !alive.current) return;
      const label = (id: string) => {
        const item = runsRef.current.find((r) => r.id === id);
        if (!item) return id;
        return item.part ? `${item.part} ${runTime(item)}` : runTime(item);
      };
      if (afterRun.id !== runRef.current?.id) showRun(afterRun);
      scrollPending.current = true;
      setShownDiff({ diff, title: 'Сравнение', before: label(before), after: label(after), runId: after });
    } catch (e) {
      if (seq !== openSeq.current) return;
      showError(`Не удалось сравнить прогоны: ${message(e)}`);
    }
  };

  const onSelectOp = (key: string) => { selectedRef.current = key; setSelectedOp(key); };
  /** Анимация маршрута дошла до позиции seq: схема и карточка операции идут за ней. */
  const onAnimStep = (seq: string) => {
    const next = (run?.route?.ops || []).find((o) => o.seq === seq);
    if (next) onSelectOp(opKey(next));
  };

  // Старт страницы: комплекты, история, прогон из #run=<id> или последний.
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    void (async () => {
      try {
        const list = await api.getKits();
        kitsRef.current = list;
        setKits(list);
        if (list[0]) setKitId(list[0].id);
      } catch (e) {
        showError(`Список комплектов недоступен: ${message(e)}`);
      }
      await refreshRuns();
      const wanted = runFromHash(location.hash);
      const latest = runsRef.current[0]?.id;
      const first = wanted ?? latest;
      if (first) await openRun(first);
      // Прогон из адреса удалён или неверен — открываем последний: пустая страница оператору не нужна
      if (!runRef.current && !busyRef.current && latest && latest !== first) await openRun(latest);
      // Пока открывали прогон, могли запустить расчёт: тогда сцену не трогаем
      if (!runRef.current && !busyRef.current) setStage('empty');
    })();
  }, [api, openRun, refreshRuns]);

  // Адрес изменили без перезагрузки (Назад/Вперёд, вставленная ссылка): открыть прогон и экран из него
  useEffect(() => {
    const onHash = () => {
      // Оба значения читаем до setScreen: он перезаписывает адрес текущим прогоном
      const wanted = screenFromHash(location.hash);
      const id = runFromHash(location.hash);
      if (wanted && wanted !== screenRef.current) setScreen(wanted);
      if (id && id !== runRef.current?.id && !busyRef.current) void openRun(id);
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, [openRun, setScreen]);

  // Клавиши 1–4 и ←/→ переключают экраны, кроме ввода в полях. Удобно на защите
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.altKey || e.ctrlKey || e.metaKey || (t && /^(INPUT|SELECT|TEXTAREA)$/.test(t.tagName))) return;
      // Стрелки на узле маршрута листают операции (RouteMap), а не экраны
      const arrow = e.key === 'ArrowRight' || e.key === 'ArrowLeft';
      if (arrow && t?.closest?.('.r-g, [data-op]')) return;
      const order = SCREENS.map((x) => x.id);
      const idx = order.indexOf(screenRef.current);
      let next: ScreenId | undefined;
      if (/^[1-9]$/.test(e.key)) next = order[Number(e.key) - 1];
      if (e.key === 'ArrowRight') next = order[Math.min(idx + 1, order.length - 1)];
      if (e.key === 'ArrowLeft') next = order[Math.max(idx - 1, 0)];
      if (!next || next === screenRef.current) return;
      const tab = document.querySelector<HTMLButtonElement>(`[data-testid="tab-${next}"]`);
      if (tab?.disabled) return;
      e.preventDefault();
      setScreen(next);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [setScreen]);

  // Сцена: во время расчёта и после ошибки — живой журнал, после завершения — журнал прогона
  const stageEvents = stage === 'running' || stage === 'failed' ? liveEvents : (stage === 'done' && run?.events) || NO_EVENTS;
  const isRerun = stage === 'running' ? job?.kind === 'rerun' : Boolean(run?.base);
  const loop = agents.loop || stageEvents.some((e) => e.kind === 'replan');
  const ops = run?.route?.ops || [];
  const op = ops.find((o) => opKey(o) === selectedOp) ?? null;

  const hasForecast = Boolean(run?.forecast?.machines.length);
  const tabs: ScreenTab[] = SCREENS.map((t) => ({
    ...t,
    // «Изменения» нужны и без открытого прогона, если есть история; остальным экранам нужен прогон
    disabled: t.id === 'changes' ? !run && !runs.length : t.id !== 'run' && !run,
  }));
  const on = (id: ScreenId) => screen === id;
  /** Текущая вкладка недоступна (нет прогона): после загрузки уходим на «Расчёт», а не на пустой экран. */
  const screenDisabled = Boolean(tabs.find((t) => t.id === screen)?.disabled);
  useEffect(() => {
    if (screenDisabled && stage !== 'loading') setScreen('run');
  }, [screenDisabled, stage, setScreen]);

  return (
    <>
      <Header
        kits={kits} kitId={kitId} onKitChange={setKitId}
        // Пока граф доигрывает живой расчёт (Hero: «Идёт расчёт»), новый расчёт не запускаем
        busy={busy || (stage === 'done' && showing)} onRun={onRun}
        tabs={tabs} screen={screen} onScreen={setScreen}
        onUpload={api.mock ? undefined : () => setUploadOpen(true)}
      />
      <UploadKit open={uploadOpen} api={api} onClose={() => setUploadOpen(false)} onUploaded={(kit) => { void onUploaded(kit); }} />
      <Assistant api={api} run={stage === 'done' ? run : null} />

      <main id="main" data-screen={screen}>
        <div className="wrap">
          <Banner error={error} />
        </div>

        {/* Расчёт: ход агентов, главные числа справа */}
        <section className="wrap stage screen" id="hero" data-state={stage} data-loop={loop ? 'on' : 'off'} hidden={!on('run')}>
          <AgentStage
            viz={viz} stage={stage} events={stageEvents} run={stage === 'done' ? run : null} isRerun={isRerun}
            timerStart={timerStart} timerSeconds={timerSeconds} announcement={announcement}
            onShowEnd={onShowEnd} onShowChange={setShowing}
          />
          <Hero
            stage={stage === 'done' && showing ? 'running' : stage} run={stage === 'running' && metricsCleared ? null : run}
            kits={kits} mock={api.mock} job={job} failure={failure}
          />
        </section>

        {/* Маршрут: карта операций; под ней 3D-обработка детали и выбранная операция; ниже риск станков */}
        <div className="screen" id="route-screen" hidden={!on('route') || !run}>
          <section className="wrap block result" id="route-block">
            {run && (
              <>
                <RouteMap run={run} selectedOp={selectedOp} onSelectOp={onSelectOp} compact />
                <div className="route-work">
                  <PartStage
                    api={api} run={run} selectedSeq={op?.seq ?? null} onStep={onAnimStep}
                    aside={<OpBrief op={op} questions={run.questions} />}
                    fallback={<OpDetail op={op} questions={run.questions} />}
                  />
                </div>
              </>
            )}
          </section>
          <section className="wrap block result" id="forecast-block" hidden={!hasForecast}>
            {run?.forecast && hasForecast && <Forecast forecast={run.forecast} machines={run.machines} />}
          </section>
        </div>

        {/* Изменения: сверху что изменилось, ниже условия следующего пересчёта, внизу история прогонов */}
        <div className="screen" id="changes-screen" hidden={!on('changes')}>
          <section className="wrap block" id="diff-block" hidden={!shownDiff}>
            {shownDiff && <DiffView {...shownDiff} />}
          </section>
          <section className="wrap block result" id="cond-block" hidden={!run}>
            {run && <Conditions run={run} pending={pending} onPendingChange={setPending} busy={busy} onRerun={onRerun} />}
          </section>
          <section className="wrap block" id="history-block" hidden={!runs.length}>
            <History
              runs={runs} currentId={run?.id ?? null} busy={busy}
              onOpen={(id) => { void openRun(id, true); }}
              onCompare={(before, after) => { void onCompare(before, after); }}
            />
          </section>
        </div>

        {/* Документы: вопросы технологу и карты */}
        <section className="wrap block result two screen" id="qd-block" hidden={!on('docs') || !run}>
          {run && (
            <>
              <Questions questions={run.questions} />
              <Docs docs={run.docs} ops={run.route?.ops} />
            </>
          )}
        </section>
      </main>
    </>
  );
}

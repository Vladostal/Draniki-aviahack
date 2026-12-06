// Окно программы: всё в одном окне, без переходов между страницами.
// Слева навигатор (деталь, техпроцесс, станки, документы), в центре 3D-вид и под ним вкладки таблиц,
// справа «Свойства» выбранного объекта и помощник, внизу строка состояния.
// В окне всегда выбран один объект (selection.ts): его показывают «Свойства», а связанное подсвечивается
// в навигаторе, таблицах и на модели. Панели в сеть не ходят: данные, выбор и колбэки приходят отсюда.

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { createApi, HttpError } from './api';
import { cardSel, coverageCount, docTarget, type DocTarget } from './eng';
import { collectChanges, docLabel, ghostMoves, kitOfRun, pendingFromRun, runTime, type PendingChanges, type StageState } from './format';
import { Icon } from './icons';
import { focusOf, PART, selExists, type Sel } from './selection';
import { DOCK_TABS, hashOf, runFromHash, tabFromHash } from './tabs';
import type { Engineering, IntakeRequest, Job, JobEvent, JobKind, Kit, Order, RerunRequest, RunListItem, RunRequest, RunSummary, Telemetry } from './types';
import { Assistant } from './components/Assistant';
import { Banner, type BannerError } from './components/Banner';
import { WorkspaceContext, type CenterPinned, type DockTab, type Workspace } from './components/ctx';
import { DocPane } from './components/DocPane';
import { Inspector } from './components/Inspector';
import { Splitter, Tabs, useAutoTitle, useSize, vars, type TabItem } from './components/kit';
import { Navigator } from './components/Navigator';
import { Palette, type PalettePart } from './components/Palette';
import { orderProgress, PartsPanel } from './components/PartsPanel';
import { StatusBar } from './components/StatusBar';
import { KitCheck } from './components/KitCheck';
import { TopBar } from './components/TopBar';
import { PartFix } from './components/PartFix';
import { UploadKit } from './components/UploadKit';
import { Viewport } from './components/Viewport';
import { ChangesTab, type ShownDiff } from './components/dock/ChangesTab';
import { ControlTab } from './components/dock/ControlTab';
import { QuestionsTab } from './components/dock/QuestionsTab';
import { LogTab } from './components/dock/LogTab';
import { MachinesTab } from './components/dock/MachinesTab';
import { OptionsTab } from './components/dock/OptionsTab';
import { RefsTab } from './components/dock/RefsTab';
import { ReqsTab } from './components/dock/ReqsTab';
import { RouteTab } from './components/dock/RouteTab';
import { VibroTab } from './components/dock/VibroTab';

/** Период опроса /api/jobs, мс. */
const POLL_MS = 300;
/** Период опроса очереди заказа, мс: детали считаются на сервере, окно только показывает ход. */
const ORDER_POLL_MS = 1500;
/** Сколько сбоев опроса подряд терпим, прежде чем считать сервер недоступным. */
const MAX_MISSES = 6;

const sleep = (ms: number) => new Promise<void>((resolve) => { setTimeout(resolve, ms); });
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

type DockMode = 'normal' | 'max' | 'min';
type RightTab = 'props' | 'assistant';
/** Левая панель: дерево открытой детали или список всех деталей и очередь заказа. */
type LeftTab = 'nav' | 'parts';
/** Исходные размеры панелей, px: навигатор, правая панель, высота таблиц. */
const LAYOUT = { left: 290, right: 360, dock: 330 } as const;
/** Предел сдвига рамок: доля ширины окна у боковых панелей и высота, которая всегда остаётся модели (как в styles/app.css). */
/** Вкладка открытого документа в области просмотра. */
interface DocTab extends DocTarget {
  /** Что показано: адрес и раздел; один документ — одна вкладка. */
  key: string;
  label: string;
  /** Имя файла — в подсказке вкладки. */
  file: string;
  /** Выбор, которым документ открыт: вкладка возвращает его. */
  sel: Sel;
}

const PANE_SHARE = { left: 0.32, right: 0.4, viewMin: 225 } as const;

/**
 * Объект, выбранный при показе прогона. Тот же прогон — прежний выбор.
 * Другой прогон — главное изменение: заблокированная операция, перенесённая, иначе прежний выбор.
 */
function pickSel(run: RunSummary, current: Sel, sameRun: boolean): Sel {
  if (sameRun) return current;
  const ops = run.route?.ops || [];
  const blocked = ops.find((o) => o.status === 'blocked');
  if (blocked) return { t: 'op', id: blocked.seq };
  const movedKeys = new Set(ghostMoves(run).map((m) => m.key));
  const moved = ops.find((o) => o.op_code && movedKeys.has(o.op_code));
  if (moved) return { t: 'op', id: moved.seq };
  // Документ принадлежит прежнему прогону: его адрес в новом не действует
  return current.t === 'doc' ? PART : current;
}

export default function App() {
  const api = useMemo(() => createApi(), []);

  const [kits, setKits] = useState<Kit[]>([]);
  const [kitId, setKitId] = useState('');
  const [runs, setRuns] = useState<RunListItem[]>([]);
  const [run, setRun] = useState<RunSummary | null>(null);
  const [eng, setEng] = useState<Engineering | null>(null);
  const [telemetry, setTelemetry] = useState<Telemetry | null>(null);
  const [stage, setStage] = useState<StageState>('loading');
  const [busy, setBusyState] = useState(false);
  const [error, setError] = useState<BannerError | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  /** Вид идущего расчёта: перезапуск оставляет на экране прежний прогон. */
  const [jobKind, setJobKind] = useState<JobKind | null>(null);
  /** Живые события идущего (или остановленного) расчёта: строка состояния и «Журнал». */
  const [events, setEvents] = useState<JobEvent[]>([]);
  const [announcement, setAnnouncement] = useState('');
  const [sel, setSel] = useState<Sel>(PART);
  const [pending, setPending] = useState<PendingChanges>({ machines: {}, batch: '', asOf: '', drop: '' });
  const [shownDiff, setShownDiff] = useState<ShownDiff | null>(null);

  const [initialTab] = useState<DockTab>(() => (typeof location === 'undefined' ? null : tabFromHash(location.hash)) ?? 'route');
  const [tab, setTabState] = useState<DockTab>(initialTab);
  const [dockMode, setDockMode] = useState<DockMode>('normal');
  const [rightTab, setRightTab] = useState<RightTab>('props');
  const [leftTab, setLeftTab] = useState<LeftTab>('nav');
  /** Заказы цеха: несколько деталей одной загрузкой, расчёты идут на сервере по очереди. */
  const [orders, setOrders] = useState<Order[]>([]);
  /** Документы, открытые вкладками рядом с «Моделью» (как файлы в редакторе), и какой из них на экране. */
  const [docTabs, setDocTabs] = useState<DocTab[]>([]);
  const [docKey, setDocKey] = useState<string | null>(null);
  /** Центральная область: 3D-модель, документ прогона или вибрации шпинделя (записи data/vibro, от прогона не зависят). */
  // none — все вкладки закрыты. «Модель» и «Вибрации» закрываются крестиком, как документы, и открываются снова:
  // модель — выбором объекта в навигаторе, таблице или поиске, вибрации — строкой навигатора
  const [centerView, setCenterView] = useState<'model' | 'doc' | 'vibro' | 'none'>('model');
  const [modelOpen, setModelOpen] = useState(true);
  const [vibroOpen, setVibroOpen] = useState(true);
  const openedRef = useRef({ model: true, vibro: true });
  openedRef.current = { model: modelOpen, vibro: vibroOpen };
  // Значения для закрытия вкладки: обработчик должен видеть текущие вкладки, а не снимок на момент отрисовки
  const docTabsRef = useRef<DocTab[]>([]);
  const docKeyRef = useRef<string | null>(null);
  const centerViewRef = useRef(centerView);
  docTabsRef.current = docTabs;
  docKeyRef.current = docKey;
  centerViewRef.current = centerView;
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [wLeft, setWLeft] = useSize('cncplan-w-left', LAYOUT.left, 200, 560);
  const [wRight, setWRight] = useSize('cncplan-w-right', LAYOUT.right, 280, 760);
  const [hDock, setHDock] = useSize('cncplan-h-dock', LAYOUT.dock, 120, 900);
  // Рамку нельзя увести дальше, чем окно показывает (CSS ограничивает панели теми же долями): модель в центре остаётся видна
  const workRef = useRef<HTMLElement | null>(null);
  const centerRef = useRef<HTMLDivElement | null>(null);
  const paneLimit = (pane: 'left' | 'right' | 'dock'): number => {
    if (pane === 'dock') return centerRef.current ? Math.max(120, centerRef.current.clientHeight - PANE_SHARE.viewMin) : Infinity;
    return workRef.current ? workRef.current.clientWidth * PANE_SHARE[pane] : Infinity;
  };

  // Значения для асинхронных обработчиков (опрос задачи не должен видеть устаревшее состояние).
  const busyRef = useRef(false);
  const kitsRef = useRef<Kit[]>([]);
  const runRef = useRef<RunSummary | null>(null);
  const runsRef = useRef<RunListItem[]>([]);
  const selRef = useRef<Sel>(PART);
  const tabRef = useRef<DockTab>(initialTab);
  const started = useRef(false);
  /** Номер последнего запроса openRun: ответ на устаревший запрос (или запрошенный до расчёта) отбрасывается. */
  const openSeq = useRef(0);
  /** Компонент смонтирован: цикл опроса после размонтирования останавливается. */
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  const setBusy = (value: boolean) => { busyRef.current = value; setBusyState(value); };
  const showError = (text: string, tail = '') => setError({ text, tail });
  const hideError = () => setError(null);

  /** Открывает вкладку дока; адрес хранит прогон и вкладку. Свёрнутый док разворачивается. */
  const openTab = useCallback((next: DockTab) => {
    tabRef.current = next;
    setTabState(next);
    setDockMode((mode) => (mode === 'min' ? 'normal' : mode));
    const id = runRef.current?.id;
    if (!api.mock && id) history.replaceState(null, '', hashOf(id, next));
  }, [api]);

  /**
   * Выбирает объект окна. HTML-документ открывается рядом с моделью, остальное возвращает модель.
   * quiet — выбор сделало само окно (шаг проигрывания обработки): правая панель остаётся как есть,
   * чтобы во время анимации можно было работать с помощником.
   */
  const select = useCallback((next: Sel, quiet = false) => {
    selRef.current = next;
    setSel(next);
    if (next.t === 'doc') {
      const doc = runRef.current?.docs.find((d) => d.url === next.url);
      // Содержание любого документа видно в окне: карта .docx показывается своим разделом HTML-комплекта
      const target = docTarget(runRef.current, doc, next.anchor);
      if (doc && target) {
        // Документ открывается своей вкладкой; открытый раньше — показывается его вкладка, второй не появляется
        const key = `${target.url}#${target.anchor ?? ''}`;
        const opened: DocTab = { ...target, key, label: target.anchor ?? docLabel(doc), file: doc.name, sel: next };
        setDocTabs((prev) => (prev.some((d) => d.key === key) ? prev : [...prev, opened]));
        setDocKey(key);
        setCenterView('doc');
      }
    } else {
      setModelOpen(true);
      setCenterView('model');
    }
    if (!quiet && next.t !== 'part') setRightTab('props');
  }, []);

  /** Что показать, когда закрыта вкладка на экране: открытая модель, иначе вибрации, иначе пусто. */
  const fallbackView = (): 'model' | 'vibro' | 'none' => (
    openedRef.current.model ? 'model' : openedRef.current.vibro ? 'vibro' : 'none'
  );

  /** Снимает выбор документа, когда его вкладки больше нет; область просмотра возвращается к модели. */
  const leaveDoc = useCallback(() => {
    if (selRef.current.t === 'doc') { selRef.current = PART; setSel(PART); }
    if (centerViewRef.current === 'doc') setCenterView(fallbackView());
  }, []);

  /** Закрывает вкладку документа. Закрыта показанная — открывается соседняя слева (нет её — справа, нет вкладок — модель). */
  const closeDoc = useCallback((key: string) => {
    const list = docTabsRef.current;
    const at = list.findIndex((d) => d.key === key);
    if (at < 0) return;
    const rest = list.filter((d) => d.key !== key);
    docTabsRef.current = rest;
    setDocTabs(rest);
    if (docKeyRef.current !== key) return;
    const near = rest[at - 1] ?? rest[at] ?? null;
    if (near && centerViewRef.current === 'doc') { select(near.sel, true); return; }
    setDocKey(near?.key ?? null);
    leaveDoc();
  }, [select, leaveDoc]);

  /** Закрывает «Модель» или «Вибрации»; была на экране — открывается другая из них, иначе последний документ. */
  const closeView = useCallback((view: CenterPinned) => {
    openedRef.current = { ...openedRef.current, [view]: false };
    if (view === 'model') setModelOpen(false); else setVibroOpen(false);
    if (centerViewRef.current !== view) return;
    const other: CenterPinned = view === 'model' ? 'vibro' : 'model';
    const lastDoc = docTabsRef.current[docTabsRef.current.length - 1];
    if (openedRef.current[other]) setCenterView(other);
    else if (lastDoc) select(lastDoc.sel, true);
    else setCenterView('none');
  }, [select]);

  const openView = useCallback((view: CenterPinned) => {
    if (view === 'model') setModelOpen(true); else setVibroOpen(true);
    setCenterView(view);
  }, []);

  const closeAllDocs = useCallback(() => {
    docTabsRef.current = [];
    setDocTabs([]);
    setDocKey(null);
    leaveDoc();
  }, [leaveDoc]);

  /** Показывает прогон: дерево, таблицы, модель, условия, diff; адрес #run=<id>&tab=<вкладка>. */
  const showRun = useCallback((next: RunSummary) => {
    const sameRun = runRef.current?.id === next.id;
    runRef.current = next;
    setRun(next);
    const picked = pickSel(next, selRef.current, sameRun);
    selRef.current = picked;
    setSel(picked);
    if (!sameRun) {
      // Новый прогон (расчёт или перезапуск закончился): открытые документы переоткрываются из него же — по имени
      // файла и разделу; документа в новом прогоне нет — его вкладка закрывается. Вкладка в центре не меняется.
      const moved = docTabsRef.current.flatMap((tab): DocTab[] => {
        const doc = next.docs.find((d) => d.name === tab.file);
        const target = docTarget(next, doc, tab.anchor);
        if (!doc || !target) return [];
        const sel: Sel = { t: 'doc', url: doc.url, ...(tab.sel.t === 'doc' && tab.sel.anchor ? { anchor: tab.sel.anchor } : {}) };
        return [{ ...target, key: `${target.url}#${target.anchor ?? ''}`, label: tab.label, file: doc.name, sel }];
      });
      const shownFile = docTabsRef.current.find((d) => d.key === docKeyRef.current)?.file;
      docTabsRef.current = moved;
      setDocTabs(moved);
      const shown = moved.find((d) => d.file === shownFile) ?? null;
      setDocKey(shown?.key ?? null);
      if (centerViewRef.current === 'doc' && !shown) setCenterView(fallbackView());
    }
    const kit = kitOfRun(next, kitsRef.current);
    if (kit) setKitId(kit.id);
    setStage('done');
    setJobKind(null);
    setFailure(null);
    setEvents([]);
    setPending(pendingFromRun(next));
    setShownDiff(next.diff ? { diff: next.diff, title: 'Что изменилось', before: null, after: null, runId: next.id } : null);
    if (!api.mock) history.replaceState(null, '', hashOf(next.id, tabRef.current));
  }, [api]);

  // Инженерные данные и показания станков открытого прогона. Ошибка не мешает окну: остаётся сводка.
  const runId = run?.id ?? null;
  // Пока грузятся данные нового прогона, на экране остаются прежние: навигатор, таблицы и «Свойства» не пустеют
  // после расчёта (иначе окно выглядит как перезапущенное); без прогона — пусто.
  useEffect(() => {
    if (!runId) { setEng(null); setTelemetry(null); return undefined; }
    let current = true;
    api.getEngineering(runId).then(
      (data) => {
        if (!current) return;
        setEng(data);
        // Выбранного объекта в этом прогоне нет (другая деталь) — выбрана деталь
        if (data && !selExists(selRef.current, data)) { selRef.current = PART; setSel(PART); }
      },
      (e) => {
        if (!current) return;
        setEng(null);
        // Прогон открылся, а метода нет (404): сервер запущен до обновления программы — старый код, новый интерфейс
        const stale = e instanceof HttpError && e.status === 404;
        setError({
          text: stale
            ? 'Сервер запущен до обновления программы: таблицы и свойства недоступны. Остановите сервер и запустите его снова, затем обновите страницу.'
            : `Инженерные данные прогона недоступны: ${message(e)}`,
          tail: '',
        });
      },
    );
    api.getTelemetry(runId).then((data) => { if (current) setTelemetry(data); }, () => {});
    return () => { current = false; };
  }, [api, runId]);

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

  const openRun = useCallback(async (id: string) => {
    // Во время расчёта другой прогон не открываем: окно показывает живой ход расчёта
    if (busyRef.current) return;
    const seq = ++openSeq.current;
    // Ответ пришёл после запуска расчёта или после более позднего «Открыть» — устарел
    const stale = () => busyRef.current || seq !== openSeq.current || !alive.current;
    try {
      hideError();
      const next = await api.getRun(id);
      if (stale()) return;
      showRun(next);
    } catch (e) {
      if (stale()) return;
      showError(`Не удалось открыть прогон ${id}: ${message(e)}`);
    }
  }, [api, showRun]);

  /** Запуск расчёта и опрос /api/jobs каждые 300 мс до done или failed. */
  const runJob = useCallback(async (kind: JobKind, body: RunRequest | RerunRequest | IntakeRequest, viaDocument = false) => {
    if (busyRef.current) return;
    // Ответы openRun, запрошенные до расчёта, больше не показываются
    openSeq.current += 1;
    hideError();
    setBusy(true);
    let jobId: string;
    try {
      const startedJob = viaDocument ? await api.postIntake(body as IntakeRequest)
        : kind === 'run' ? await api.postRun(body as RunRequest) : await api.postRerun(body as RerunRequest);
      jobId = startedJob.job_id;
    } catch (e) {
      setBusy(false);
      showError(`Не удалось запустить расчёт: ${message(e)}`);
      return;
    }
    if (!alive.current) return;
    // Ход расчёта виден в «Журнале»; после расчёта окно возвращается к прежней вкладке
    const backTo: DockTab = tabRef.current === 'log' || tabRef.current === 'changes' ? 'route' : tabRef.current;
    openTab('log');
    setJobKind(kind);
    setFailure(null);
    setEvents([]);
    setStage('running');
    setAnnouncement(kind === 'run' ? 'Расчёт запущен' : 'Перезапуск запущен');

    let misses = 0;
    let last: Pick<Job, 'state' | 'events' | 'error' | 'run_id' | 'stderr_tail'> | null = null;
    for (;;) {
      await sleep(POLL_MS);
      if (!alive.current) return;
      try {
        last = await api.getJob(jobId);
        misses = 0;
        if (alive.current) setEvents((prev) => (prev.length === last!.events.length ? prev : last!.events));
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
      if (last.state === 'done' || last.state === 'failed') break;
    }

    const stop = (text: string, tail: string) => {
      setStage('failed');
      setFailure(text);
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
      setAnnouncement('Расчёт завершён');
      // После перезапуска сразу «Изменения»; после расчёта — прежняя вкладка, если оператор не ушёл с «Журнала» сам
      if (tabRef.current === 'log') openTab(done.diff ? 'changes' : backTo);
    } catch (e) {
      if (!alive.current) return;
      // Останавливаем как при ошибке: иначе строка состояния так и показывает «Идёт расчёт»
      const text = `Расчёт завершён, но результат не загрузился: ${message(e)}`;
      stop(text, '');
      setAnnouncement(text);
      await refreshRuns(true);
    }
  }, [api, refreshRuns, showRun, openTab]);

  const onRun = () => {
    if (!kitId) { showError('Комплект не выбран'); return; }
    void runJob('run', { kit: kitId, as_of: null });
  };

  /** Свой комплект принят сервером: он в списке, выбран и сразу считается. */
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
    // Профиль импорта: сколько заводских названий заменено (журнал — в комплекте, папка .импорт)
    const replaced = (kit.import_log ?? []).filter((line) => line.includes('→')).length;
    if (kit.import_log) setAnnouncement(`Профиль импорта применён: замен ${replaced}`);
    void runJob('run', { kit: kit.id, as_of: null });
  };

  const refreshKits = useCallback(async (): Promise<Kit[] | undefined> => {
    try {
      const list = await api.getKits();
      kitsRef.current = list;
      setKits(list);
      return list;
    } catch { /* список комплектов обновится при следующем опросе */ return undefined; }
  }, [api]);

  /** Архив заказа принят: детали в очереди, слева открыт их список. */
  const onOrder = (order: Order) => {
    setUploadOpen(false);
    setOrders((prev) => [order, ...prev.filter((o) => o.id !== order.id)]);
    setLeftTab('parts');
    setAnnouncement(`Заказ «${order.name}» принят: деталей ${order.parts.length}`);
  };

  const orderAction = async (action: 'stop' | 'resume' | 'run', id: string) => {
    try {
      const next = action === 'stop' ? await api.stopOrder(id) : action === 'run' ? await api.runOrder(id) : await api.resumeOrder(id);
      setOrders((prev) => prev.map((o) => (o.id === next.id ? next : o)));
    } catch (e) {
      showError(`Заказ не ${action === 'stop' ? 'остановлен' : 'запущен'}: ${message(e)}`);
    }
  };

  /** Удаление своих деталей и заказов из панели «Детали»: с подтверждением, расчёты остаются в истории. */
  const deleteKit = async (kit: Kit) => {
    if (!window.confirm(`Удалить деталь ${kit.part ?? kit.label}? Файлы детали удалятся, её расчёты останутся в истории.`)) return;
    try {
      await api.deleteKit(kit.id);
      const list = await refreshKits();
      if (kit.id === kitId) {
        const next = list?.[0];
        if (next) onKitChange(next.id); else setKitId('');
      }
      setAnnouncement(`Деталь ${kit.part ?? kit.label} удалена`);
    } catch (e) {
      showError(`Деталь не удалена: ${message(e)}`);
    }
  };
  /** Непринятая деталь заказа, которую оператор дополняет файлами (окно PartFix). */
  const [fixPart, setFixPart] = useState<{ order: string; index: number } | null>(null);
  const fixOrder = fixPart ? orders.find((o) => o.id === fixPart.order) : undefined;

  /** «Рассчитать все» у комплектов: одним заказом, детали считаются на сервере по очереди. */
  const runKits = async (ids: string[]) => {
    if (!ids.length) return;
    try {
      onOrder(await api.orderFromKits('Расчёт всех деталей', ids));
    } catch (e) {
      showError(`Расчёт всех деталей не запущен: ${message(e)}`);
    }
  };

  /** Список деталей изменился (удаление): выбранная деталь пропала — выбираем первую оставшуюся. */
  const keepKitSelected = (list: Kit[] | undefined) => {
    if (!list || list.some((k) => k.id === kitId)) return;
    if (list[0]) onKitChange(list[0].id); else setKitId('');
  };

  const deleteOrder = async (order: Order) => {
    if (!window.confirm(`Удалить заказ «${order.name}» и его детали (${order.parts.length})? Расчёты деталей останутся в истории.`)) return;
    try {
      await api.deleteOrder(order.id);
      setOrders((prev) => prev.filter((o) => o.id !== order.id));
      keepKitSelected(await refreshKits());
      setAnnouncement(`Заказ «${order.name}» удалён`);
    } catch (e) {
      showError(`Заказ не удалён: ${message(e)}`);
    }
  };
  const deleteOrderPart = async (order: Order, index: number) => {
    const name = order.parts[index]?.part ?? `№${index + 1}`;
    if (!window.confirm(`Убрать деталь ${name} из заказа «${order.name}»?`)) return;
    try {
      const next = await api.deleteOrderPart(order.id, index);
      setOrders((prev) => ('parts' in next ? prev.map((o) => (o.id === next.id ? next : o)) : prev.filter((o) => o.id !== order.id)));
      keepKitSelected(await refreshKits());
    } catch (e) {
      showError(`Деталь не убрана: ${message(e)}`);
    }
  };

  // Заказы: при старте окна, а пока очередь идёт — каждые полторы секунды. Посчитана ещё одна деталь или собран
  // её комплект — обновляются история и список комплектов, чтобы деталь можно было открыть.
  const orderMark = useRef('');
  const ordersActive = orders.some((o) => o.state === 'running');
  useEffect(() => {
    let current = true;
    const load = async () => {
      try {
        const list = await api.getOrders();
        if (!current) return;
        const mark = list.flatMap((o) => o.parts.map((p) => `${p.kit ?? ''}:${p.run_id ?? ''}`)).join('|');
        if (mark !== orderMark.current) {
          const first = orderMark.current === '' && !list.some((o) => o.state === 'running');
          orderMark.current = mark;
          if (!first) { void refreshRuns(true); void refreshKits(); }
        }
        setOrders(list);
      } catch { /* сервер не ответил: попробуем на следующем шаге */ }
    };
    void load();
    if (!ordersActive) return () => { current = false; };
    const timer = setInterval(() => { void load(); }, ORDER_POLL_MS);
    return () => { current = false; clearInterval(timer); };
  }, [api, ordersActive, refreshRuns, refreshKits]);

  const onRerun = (body: RerunRequest) => {
    const current = runRef.current;
    if (!current) return;
    // Повторная проверка черновика: компонент мог прислать устаревшее тело
    if (collectChanges(current, pending).errors.length) return;
    void runJob('rerun', body);
  };

  /** Документ с изменением условий: тот же пересчёт, но изменения находит и проверяет сервер. */
  const onIntake = (body: IntakeRequest) => {
    if (!runRef.current) return;
    void runJob('rerun', body, true);
  };

  /** Сравнение двух прогонов: открывается прогон «после», чтобы окно относилось к сравнению. */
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
      setShownDiff({ diff, title: 'Сравнение', before: label(before), after: label(after), runId: after });
      openTab('changes');
    } catch (e) {
      if (seq !== openSeq.current) return;
      showError(`Не удалось сравнить прогоны: ${message(e)}`);
    }
  };

  /**
   * Смена детали в шапке. Есть её расчёт — открывается последний полный (без изменённых условий), иначе последний
   * любой: данные меняются на месте, прежние видны, пока не пришли новые. Деталь ещё не считали — панели пустеют,
   * в центре её 3D-модель, расчёт запускается кнопкой «Рассчитать». Во время расчёта меняется только выбор.
   */
  const onKitChange = useCallback((id: string) => {
    setKitId(id);
    if (busyRef.current) return;
    const kit = kitsRef.current.find((k) => k.id === id);
    if (!kit) return;
    const own = runsRef.current.filter((r) => kitOfRun({ kit: r.kit ?? null }, [kit]));
    const latest = own.find((r) => !r.base) ?? own[0];
    if (latest) {
      if (latest.id !== runRef.current?.id) void openRun(latest.id);
      return;
    }
    openSeq.current += 1;
    runRef.current = null;
    setRun(null);
    selRef.current = PART;
    setSel(PART);
    docTabsRef.current = [];
    setDocTabs([]);
    setDocKey(null);
    if (centerViewRef.current === 'doc') setCenterView(fallbackView());
    setStage('empty');
    if (!api.mock) history.replaceState(null, '', location.pathname);
  }, [api, openRun]);

  // Старт окна: комплекты, история, прогон из #run=<id> или последний.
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
      // Прогон из адреса удалён или неверен — открываем последний: пустое окно оператору не нужно
      if (!runRef.current && !busyRef.current && latest && latest !== first) await openRun(latest);
      // Пока открывали прогон, могли запустить расчёт: тогда состояние не трогаем
      if (!runRef.current && !busyRef.current) setStage('empty');
    })();
  }, [api, openRun, refreshRuns]);

  // Адрес изменили без перезагрузки (Назад/Вперёд, вставленная ссылка): открыть прогон и вкладку из него
  useEffect(() => {
    const onHash = () => {
      // Оба значения читаем до openTab: он перезаписывает адрес текущим прогоном
      const wanted = tabFromHash(location.hash);
      const id = runFromHash(location.hash);
      if (wanted && wanted !== tabRef.current) openTab(wanted);
      if (id && id !== runRef.current?.id && !busyRef.current) void openRun(id);
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, [openRun, openTab]);

  // Обрезанный текст без подсказки получает её при наведении
  useAutoTitle();

  // Клавиши окна: Ctrl+K — поиск по кодам, 1–8 — вкладки таблиц, Esc — снять выбор (выбрана деталь)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((open) => !open);
        return;
      }
      const t = e.target as HTMLElement | null;
      if (e.altKey || e.ctrlKey || e.metaKey || (t && /^(INPUT|SELECT|TEXTAREA)$/.test(t.tagName))) return;
      if (document.querySelector('[role="dialog"]')) return;
      if (e.key === 'Escape') { select(PART); return; }
      if (!/^[1-9]$/.test(e.key)) return;
      const next = DOCK_TABS[Number(e.key) - 1]?.id;
      if (!next) return;
      const button = document.querySelector<HTMLButtonElement>(`[data-testid="dock-tabs"] [data-testid="tab-${next}"]`);
      if (button?.disabled) return;
      e.preventDefault();
      openTab(next);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [openTab, select]);

  // Заказ в строке состояния: тот, что считается, иначе последний остановленный
  const shownOrder = orders.find((o) => o.state === 'running') ?? orders.find((o) => o.state === 'stopped') ?? null;
  const queue = shownOrder ? { name: shownOrder.name, ...orderProgress(shownOrder), running: shownOrder.state === 'running' } : null;
  // Детали в поиске Ctrl+K: переход к другой детали по обозначению
  const paletteParts = useMemo<PalettePart[]>(() => kits.map((k) => ({
    code: k.part ?? k.label, label: k.uploaded ? 'перейти к детали (свой комплект)' : 'перейти к детали', open: () => onKitChange(k.id),
  })), [kits, onKitChange]);

  const focus = useMemo(() => focusOf(sel, eng), [sel, eng]);
  const workspace = useMemo<Workspace>(
    () => ({ run, eng, sel, focus, select, openTab, openView }), [run, eng, sel, focus, select, openTab, openView],
  );

  // Вкладки таблиц: без прогона открыты только «Изменения» (история) и «Журнал» (ход расчёта)
  const failedChecks = run?.invariants.filter((c) => c.ok === false).length ?? 0;
  const uncovered = eng ? coverageCount(eng).total - coverageCount(eng).covered : 0;
  const blockedOps = run?.route?.ops.filter((o) => o.status === 'blocked').length ?? 0;
  const dockTabs: TabItem<DockTab>[] = DOCK_TABS.map((t) => {
    const item: TabItem<DockTab> = { ...t, disabled: !run && t.id !== 'log' && !(t.id === 'changes' && runs.length > 0) };
    if (t.id === 'route' && blockedOps) return { ...item, count: blockedOps, tone: 'bad' };
    if (t.id === 'options' && blockedOps) return { ...item, count: blockedOps, tone: 'bad' };
    if (t.id === 'reqs' && uncovered) return { ...item, count: uncovered, tone: 'bad' };
    if (t.id === 'questions' && run?.questions.length) return { ...item, count: run.questions.length, tone: 'warn' };
    if (t.id === 'log' && failedChecks) return { ...item, count: failedChecks, tone: 'bad' };
    return item;
  });
  /** Текущая вкладка недоступна (нет прогона): показываем доступную, а не пустое место. */
  const tabDisabled = Boolean(dockTabs.find((t) => t.id === tab)?.disabled);
  useEffect(() => {
    if (tabDisabled && stage !== 'loading') openTab(runs.length ? 'changes' : 'log');
  }, [tabDisabled, stage, runs.length, openTab]);

  let dock: ReactNode = null;
  if (tab === 'changes') {
    dock = (
      <ChangesTab
        run={run} runs={runs} pending={pending} onPendingChange={setPending} busy={busy} onRerun={onRerun} onIntake={onIntake} shown={shownDiff}
        onOpenRun={(id) => { void openRun(id); }} onCompare={(before, after) => { void onCompare(before, after); }}
      />
    );
  } else if (tab === 'log') {
    dock = <LogTab run={stage === 'running' && jobKind === 'run' ? null : run} events={events} running={stage === 'running'} />;
  } else if (run) {
    if (tab === 'route') dock = <RouteTab />;
    if (tab === 'reqs') dock = <ReqsTab />;
    if (tab === 'control') dock = <ControlTab />;
    if (tab === 'options') {
      dock = api.mock
        ? <p className="empty">Варианты считаются пробными пересчётами на сервере: в режиме образцов их нет.</p>
        : <OptionsTab api={api} run={run} busy={busy} onRerun={onRerun} />;
    }
    if (tab === 'machines') {
      // Массовый пересчёт создаёт прогоны деталей: по ходу обновляем историю и список деталей. В режиме образцов
      // пересчитывать нечего — раздела нет
      dock = (
        <MachinesTab
          api={api.mock ? undefined : api} onOpenRun={(id) => { void openRun(id); }}
          onFleetProgress={() => { void refreshRuns(true); void refreshKits(); }}
        />
      );
    }
    if (tab === 'refs') dock = <RefsTab />;
    if (tab === 'questions') dock = <QuestionsTab run={run} />;
  }

  // 3D-вид: модель открытого прогона; до первого расчёта и при расчёте другого комплекта — модель комплекта
  const showRunModel = run && (stage === 'done' || stage === 'failed' || jobKind === 'rerun');
  const source = showRunModel ? { scope: 'runs' as const, id: run.id } : kitId ? { scope: 'kits' as const, id: kitId } : null;
  // Вкладки центра — как файлы в редакторе: «Модель», «Вибрации» и документы открываются и закрываются крестиком
  const docs = run ? docTabs : [];
  const doc = centerView === 'doc' ? docs.find((d) => d.key === docKey) ?? null : null;
  const centerTabs: TabItem<string>[] = [
    ...(modelOpen ? [{ id: 'model', label: 'Модель', icon: 'box' as const, onClose: () => closeView('model') }] : []),
    ...(vibroOpen ? [{ id: 'vibro', label: 'Вибрации', icon: 'activity' as const, onClose: () => closeView('vibro') }] : []),
    ...docs.map((d) => ({ id: `doc:${d.key}`, label: d.label, icon: 'file' as const, title: `Файл ${d.file}`, onClose: () => closeDoc(d.key) })),
  ];
  const onCenterTab = (id: string) => {
    if (id === 'model' || id === 'vibro') { setCenterView(id); return; }
    const opened = docs.find((d) => `doc:${d.key}` === id);
    // Вкладка документа выбирает и сам документ: он отмечен в дереве и показан в «Свойствах»
    if (opened) select(opened.sel, true);
  };
  const datum = sel.t === 'datum' ? eng?.geometry?.datum?.[sel.id as 'A' | 'B' | 'C'] ?? null : null;

  return (
    <WorkspaceContext.Provider value={workspace}>
      <div className="app" data-stage={stage}>
        <TopBar
          kits={kits} kitId={kitId} onKitChange={onKitChange} busy={busy} onRun={onRun}
          onUpload={api.mock ? undefined : () => setUploadOpen(true)} onSearch={() => setPaletteOpen(true)}
          onResetLayout={() => { setWLeft(LAYOUT.left); setWRight(LAYOUT.right); setHDock(LAYOUT.dock); setDockMode('normal'); }}
          kitStatus={<KitCheck api={api} kitId={kitId} />}
        />

        <main ref={workRef} className="work" id="main" style={vars({ '--w-left': `${wLeft}px`, '--w-right': `${wRight}px` })}>
          <nav className="pane" aria-label="Навигатор">
            <Tabs
              tabs={[
                { id: 'parts', label: 'Детали', icon: 'folder', ...(queue?.running ? { count: queue.total - queue.finished } : {}) },
                { id: 'nav', label: 'Навигатор', icon: 'tree' },
              ] satisfies TabItem<LeftTab>[]}
              value={leftTab} onChange={setLeftTab} label="Левая панель" testId="left-tabs"
            />
            <div className="pane-body" hidden={leftTab !== 'nav'}>
              <Navigator />
            </div>
            <div className="pane-body" hidden={leftTab !== 'parts'}>
              <PartsPanel
                kits={kits} kitId={kitId} runId={run?.id ?? null} runs={runs} orders={orders}
                onKit={onKitChange} onRun={(id) => { void openRun(id); }}
                onStop={(id) => { void orderAction('stop', id); }} onResume={(id) => { void orderAction('resume', id); }}
                onRunOrder={api.mock ? undefined : (id) => { void orderAction('run', id); }}
                onRunKits={api.mock ? undefined : (ids) => { void runKits(ids); }}
                onUpload={api.mock ? undefined : () => setUploadOpen(true)} uploadDisabled={busy}
                onDeleteKit={api.mock ? undefined : (kit) => { void deleteKit(kit); }}
                onDeleteOrder={api.mock ? undefined : (order) => { void deleteOrder(order); }}
                onDeletePart={api.mock ? undefined : (order, index) => { void deleteOrderPart(order, index); }}
                onFixPart={api.mock ? undefined : (order, index) => setFixPart({ order: order.id, index })}
              />
            </div>
          </nav>
          <Splitter orientation="vertical" size={wLeft} onSize={(v) => setWLeft(Math.min(v, paneLimit('left')))} label="Ширина навигатора" />

          <div ref={centerRef} className="center" data-dock={dockMode} style={vars({ '--h-dock': `${hDock}px` })}>
            <section className="pane" aria-label="Модель детали">
              <Tabs
                tabs={centerTabs} value={centerView === 'vibro' ? 'vibro' : doc ? `doc:${doc.key}` : centerView === 'model' ? 'model' : ''}
                onChange={onCenterTab} label="Область просмотра" testId="center-tabs"
                tools={docs.length > 1 && (
                  <button type="button" className="btn flat" data-testid="docs-close-all" onClick={closeAllDocs}>Закрыть все</button>
                )}
              />
              <div className="view-wrap" hidden={centerView !== 'model' || !modelOpen}>
                <Viewport
                  api={api} source={source} selectedSeq={sel.t === 'op' ? sel.id : null} highlight={focus.fids} datum={datum}
                  onPick={(fid) => { if (fid) select({ t: 'feature', id: fid }); else if (selRef.current.t === 'feature') select(PART); }}
                  onStep={(seq) => { if (seq) select({ t: 'op', id: seq }, true); else if (selRef.current.t === 'op') select(PART, true); }}
                />
              </div>
              {centerView === 'vibro' && vibroOpen && <div className="vibro-wrap" data-testid="vibro-view"><VibroTab api={api} /></div>}
              {(centerView === 'none' || (centerView === 'doc' && !doc)) && (
                <p className="empty" data-testid="center-empty">
                  Все вкладки закрыты. Модель откроется при выборе детали, элемента или операции; вибрации и документы открываются из навигатора.
                </p>
              )}
              {/* Открытые документы остаются на месте, пока вкладка не закрыта: при возврате на вкладку прокрутка та же */}
              {docs.map((d) => (
                <div key={d.key} className="doc-slot" hidden={doc?.key !== d.key}>
                  <DocPane
                    url={d.url} anchor={d.anchor} title={d.label} kind={d.kind}
                    onOpen={(anchor) => { const to = cardSel(runRef.current, anchor); if (to) select(to); }}
                  />
                </div>
              ))}
            </section>
            <Splitter orientation="horizontal" size={hDock} onSize={(v) => setHDock(Math.min(v, paneLimit('dock')))} sign={-1} label="Высота таблиц" />
            <section className="pane dock" aria-label="Таблицы">
              <Tabs
                tabs={dockTabs} value={tab} onChange={openTab} label="Таблицы" testId="dock-tabs"
                tools={(
                  <>
                    <button
                      type="button" className="btn flat ibtn" data-testid="dock-max" aria-pressed={dockMode === 'max'}
                      aria-label={dockMode === 'max' ? 'Вернуть модель' : 'Таблица на всё окно'} title={dockMode === 'max' ? 'Вернуть модель' : 'Таблица на всё окно'}
                      onClick={() => setDockMode(dockMode === 'max' ? 'normal' : 'max')}
                    >
                      <Icon name={dockMode === 'max' ? 'min' : 'max'} />
                    </button>
                    <button
                      type="button" className="btn flat ibtn" data-testid="dock-min" aria-pressed={dockMode === 'min'}
                      aria-label={dockMode === 'min' ? 'Показать таблицы' : 'Свернуть таблицы'} title={dockMode === 'min' ? 'Показать таблицы' : 'Свернуть таблицы'}
                      onClick={() => setDockMode(dockMode === 'min' ? 'normal' : 'min')}
                    >
                      <Icon name={dockMode === 'min' ? 'up' : 'down'} />
                    </button>
                  </>
                )}
              />
              <div className="pane-body dock-body" role="tabpanel" data-testid="dock-body" data-tab={tab}>
                {dock ?? <p className="empty">{stage === 'loading' ? 'Загрузка…' : 'Прогона нет. Выберите комплект и нажмите «Рассчитать».'}</p>}
              </div>
            </section>
          </div>

          <Splitter orientation="vertical" size={wRight} onSize={(v) => setWRight(Math.min(v, paneLimit('right')))} sign={-1} label="Ширина панели свойств" />
          <aside className="pane" aria-label="Свойства и помощник">
            <Tabs
              tabs={[{ id: 'props', label: 'Свойства', icon: 'info' }, { id: 'assistant', label: 'Помощник', icon: 'chat' }] satisfies TabItem<RightTab>[]}
              value={rightTab} onChange={setRightTab} label="Правая панель" testId="right-tabs"
            />
            <div className="pane-body" hidden={rightTab !== 'props'}><Inspector telemetry={telemetry} /></div>
            <div className="pane-body assist" hidden={rightTab !== 'assistant'}>
              <Assistant api={api} run={stage === 'running' && jobKind === 'run' ? null : run} docked />
            </div>
          </aside>
        </main>

        <div className="foot">
          <Banner error={error} onClose={hideError} />
          <StatusBar stage={stage} events={events} failure={failure} queue={queue} onQueue={() => setLeftTab('parts')} />
        </div>
        {/* Ход расчёта для экранного диктора */}
        <p className="sr" role="status" aria-live="polite">{announcement}</p>

        <Palette open={paletteOpen} onClose={() => setPaletteOpen(false)} parts={paletteParts} />
        {fixPart && fixOrder && (
          <PartFix
            api={api} order={fixOrder} index={fixPart.index} onClose={() => setFixPart(null)}
            onDone={(next) => {
              setFixPart(null);
              setOrders((prev) => prev.map((o) => (o.id === next.id ? next : o)));
              const part = next.parts[fixPart.index];
              setAnnouncement(part?.state === 'rejected' ? `Деталь ${part.part}: ${part.error ?? 'не хватает файлов'}` : `Деталь ${part?.part ?? ''} дополнена и встала в очередь`);
              void refreshKits();
            }}
          />
        )}
        <UploadKit
          open={uploadOpen} api={api} onClose={() => setUploadOpen(false)} onUploaded={(kit) => { void onUploaded(kit); }} onOrder={onOrder}
        />
      </div>
    </WorkspaceContext.Provider>
  );
}

// Типизированный клиент JSON API сервера (src/cncplan/web/server.py) и режим ?mock=1.
// Режим ?mock работает без сервера на образцах src/mock/*.json: события задачи отдаются постепенно
// по реальным относительным временам журнала образца. ?mock=fail — прогон падает на A4;
// ?mock=empty — прогонов ещё нет; ?mock=replan — расчёт с синтетическим возвратом A4 → A3.

import type {
  AlternativesResult, Analysis, AnalysisKind, ApiError, AssistantMessage, AssistantReply, Diff, Engineering, FleetState, Job, JobEvent, JobKind, JobStarted, Kit, KitCheck, KitTemplate,
  Order, PartModel, RerunRequest, RunListItem, RunRequest, RunSummary, Telemetry, UnblockResult, UploadFile, VibroRecord, VibroResult,
} from './types';
import { MOCK_VIBRO_RECORD, mockVibro } from './mock/vibro';

/** Ошибка запроса: текст из поля error ответа сервера и HTTP-код (0 — сеть недоступна). */
export class HttpError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = 'HttpError';
    this.status = status;
  }
}

/** Сколько ждём ответа сервера, мс: сервер отвечает сразу (расчёт идёт в фоне, POST даёт 202). */
const HTTP_TIMEOUT_MS = 5000;

/**
 * Запрос к API: JSON в теле и ответе; ошибка сервера — HttpError с его текстом.
 * Без ответа за timeoutMs запрос прерывается (HttpError со статусом 0), чтобы опрос задачи
 * не висел на зависшем сервере. Успешный ответ не в JSON (например, index.html от статического
 * хостинга без прокси) — тоже ошибка, а не null.
 */
export async function http<T>(
  method: 'GET' | 'POST', url: string, body?: unknown, timeoutMs: number = HTTP_TIMEOUT_MS,
): Promise<T> {
  const timeoutText = `нет ответа за ${String(timeoutMs / 1000).replace('.', ',')} с`;
  const timedOut = (e: unknown) => e instanceof Error && (e.name === 'TimeoutError' || e.name === 'AbortError');
  let res: Response;
  try {
    res = await fetch(url, {
      method,
      headers: body !== undefined ? { 'Content-Type': 'application/json' } : {},
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (e) {
    if (timedOut(e)) throw new HttpError(timeoutText, 0);
    throw new HttpError(e instanceof Error ? e.message : String(e), 0);
  }
  let data: unknown = null;
  let parsed = false;
  try {
    data = await res.json();
    parsed = true;
  } catch (e) {
    // Тело оборвалось по таймауту — сервер завис посреди ответа
    if (timedOut(e)) throw new HttpError(timeoutText, 0);
    /* иначе ответ без JSON */
  }
  if (!res.ok) {
    const message = (data as Partial<ApiError> | null)?.error || `Сервер ответил ${res.status}`;
    throw new HttpError(message, res.status);
  }
  if (!parsed && res.status !== 204) throw new HttpError('Ответ сервера не JSON', res.status);
  return data as T;
}

/** Клиент API: настоящий сервер или образцы (mock). */
export interface Api {
  /** true — данные из образцов, сервер не нужен. */
  readonly mock: boolean;
  /** Комплекты деталей: выданные и загруженные. */
  getKits(): Promise<Kit[]>;
  /** История прогонов, новые первыми. */
  getRuns(): Promise<RunListItem[]>;
  /** Сводка прогона: маршрут, прогноз, документы, вопросы, журнал. */
  getRun(id: string): Promise<RunSummary>;
  /** Инженерные данные прогона: элементы, требования, переходы с режимами, выполнимость, контроль, справочники. */
  getEngineering(id: string): Promise<Engineering | null>;
  /** Показания A08 и события A09 по станкам до момента прогноза. */
  getTelemetry(id: string): Promise<Telemetry | null>;
  /** Diff прогонов: before — первый аргумент, after — второй. */
  compareRuns(before: string, after: string): Promise<Diff>;
  /** Запустить расчёт комплекта в фоне. */
  postRun(body: RunRequest): Promise<JobStarted>;
  /** Перезапуск прогона с изменёнными условиями. */
  postRerun(body: RerunRequest): Promise<JobStarted>;
  /** Состояние фоновой задачи расчёта и её события. */
  getJob(id: string): Promise<Job>;
  /** 3D-модель детали: по комплекту (до расчёта) или по прогону (с шагами маршрута); null — модели нет. */
  getModel(scope: 'kits' | 'runs', id: string): Promise<PartModel | null>;
  /** Шаблоны CSV для оператора: пример детали и стандартные справочники цеха. */
  getTemplates(): Promise<KitTemplate[]>;
  /** Загрузка своего комплекта: сервер проверяет файлы и возвращает новый комплект. */
  uploadKit(files: UploadFile[]): Promise<Kit>;
  /** Проверка данных комплекта до расчёта: расхождения CSV и STEP, формат, задание. */
  getKitCheck(kitId: string): Promise<KitCheck>;
  /** Разбор прогона пробными пересчётами: состояние и итог (как снять блокировку, другие маршруты). */
  getAnalysis<T extends UnblockResult | AlternativesResult>(runId: string, kind: AnalysisKind): Promise<Analysis<T>>;
  /** Запустить разбор в фоне; готовый или идущий возвращается как есть. */
  startAnalysis<T extends UnblockResult | AlternativesResult>(runId: string, kind: AnalysisKind): Promise<Analysis<T>>;
  /** Массовый пересчёт всех деталей без станка; второй одновременно сервер не запускает (409). */
  startFleet(machine: string): Promise<FleetState>;
  /** Состояние пересчёта по id; без id — последний (null, если их ещё не было). */
  getFleet(id?: string): Promise<FleetState | null>;
  /** Вопрос помощнику технолога по данным прогона. */
  ask(runId: string, messages: AssistantMessage[]): Promise<AssistantReply>;
  /** Записи вибраций шпинделя (data/vibro): параметры по заголовку. */
  getVibroRecords(): Promise<VibroRecord[]>;
  /** Расчёт записи: виброскорость, СКЗ и пики по окнам, пик-фактор, зона. */
  getVibro(id: string): Promise<VibroResult>;
  /** Загрузка записи .dat осциллографа: сервер проверяет заголовок и шаг и кладёт её в data/vibro/загружено. */
  uploadVibro(file: UploadFile): Promise<VibroRecord>;
  /** Заказы цеха: несколько деталей одной загрузкой и очередь их расчётов. */
  getOrders(): Promise<Order[]>;
  /** Архив .zip с несколькими деталями → заказ; детали проверяются и считаются по очереди на сервере. */
  uploadOrder(archive: UploadFile): Promise<Order>;
  /** Остановить очередь заказа (идущий расчёт досчитается). */
  stopOrder(id: string): Promise<Order>;
  /** Досчитать остановленные и упавшие детали заказа. */
  resumeOrder(id: string): Promise<Order>;
  /** Рассчитать все детали заказа заново (непринятые остаются как есть). */
  runOrder(id: string): Promise<Order>;
  /** Заказ из комплектов, которые уже есть на сервере: детали встают в очередь и считаются по одной. */
  orderFromKits(name: string, kits: string[]): Promise<Order>;
  /** Удалить заказ (не идущий) и папки его деталей из архива; расчёты остаются в истории. */
  deleteOrder(id: string): Promise<unknown>;
  /** Убрать деталь из заказа; ответ — заказ без неё (или {deleted}, если деталей не осталось). */
  deleteOrderPart(id: string, index: number): Promise<Order | { id: string; deleted: true }>;
  /** Удалить свою загруженную деталь (выданные не удаляются). */
  deleteKit(kitId: string): Promise<unknown>;
  /** Дополнить непринятую деталь заказа недостающими файлами; всё на месте — деталь встаёт в очередь. */
  completeOrderPart(id: string, index: number, files: UploadFile[]): Promise<Order>;
}

/** Первый расчёт длинной записи (десятки МБ, БПФ по всей записи) — до десятков секунд, дальше из кэша. */
const VIBRO_TIMEOUT_MS = 120_000;

/** Помощник: несколько запросов к базе и ответ модели — до минуты и больше. */
const ASSISTANT_TIMEOUT_MS = 120_000;

/** Загрузка комплекта: файлы до десятков МБ в base64 и проверка комплекта (разбор STEP) на сервере. */
const UPLOAD_TIMEOUT_MS = 120_000;

/** Архив заказа: десятки МБ в base64 и разбор архива на сервере. */
const ORDER_TIMEOUT_MS = 300_000;

/** Модель строится из STEP при первом запросе (OCC): ждём дольше обычного ответа. */
const MODEL_TIMEOUT_MS = 60_000;

/** Часть адреса из id: кодируется, чтобы «/» и пробелы в имени не ломали путь. */
const enc = encodeURIComponent;

/** Клиент настоящего сервера. */
const realApi: Api = {
  mock: false,
  getKits: () => http<Kit[]>('GET', '/api/kits'),
  getRuns: () => http<RunListItem[]>('GET', '/api/runs'),
  getRun: (id) => http<RunSummary>('GET', `/api/runs/${enc(id)}`),
  getEngineering: (id) => http<Engineering>('GET', `/api/runs/${enc(id)}/engineering`, undefined, 15_000),
  getTelemetry: (id) => http<Telemetry>('GET', `/api/runs/${enc(id)}/telemetry?days=21`, undefined, 15_000),
  compareRuns: (before, after) => http<Diff>('GET', `/api/runs/${enc(before)}/compare/${enc(after)}`),
  // Запуск: сервер сразу отвечает 202, но проверка комплекта и запуск процесса — с запасом
  postRun: (body) => http<JobStarted>('POST', '/api/run', body, 10_000),
  postRerun: (body) => http<JobStarted>('POST', '/api/rerun', body, 10_000),
  getJob: (id) => http<Job>('GET', `/api/jobs/${enc(id)}`),
  getModel: (scope, id) => http<PartModel>('GET', `/api/${scope}/${enc(id)}/model`, undefined, MODEL_TIMEOUT_MS),
  getTemplates: () => http<KitTemplate[]>('GET', '/api/templates'),
  getVibroRecords: () => http<VibroRecord[]>('GET', '/api/vibro'),
  getVibro: (id) => http<VibroResult>('GET', `/api/vibro/${enc(id)}`, undefined, VIBRO_TIMEOUT_MS),
  uploadVibro: (file) => http<VibroRecord>('POST', '/api/vibro', file, VIBRO_TIMEOUT_MS),
  uploadKit: (files) => http<Kit>('POST', '/api/kits', { files }, UPLOAD_TIMEOUT_MS),
  getOrders: () => http<Order[]>('GET', '/api/orders'),
  uploadOrder: (archive) => http<Order>('POST', '/api/orders', archive, ORDER_TIMEOUT_MS),
  stopOrder: (id) => http<Order>('POST', `/api/orders/${enc(id)}/stop`, {}),
  resumeOrder: (id) => http<Order>('POST', `/api/orders/${enc(id)}/resume`, {}),
  runOrder: (id) => http<Order>('POST', `/api/orders/${enc(id)}/run`, {}),
  orderFromKits: (name, kits) => http<Order>('POST', '/api/orders', { name, kits }),
  deleteOrder: (id) => http('POST', `/api/orders/${enc(id)}/delete`, {}),
  deleteOrderPart: (id, index) => http<Order | { id: string; deleted: true }>('POST', `/api/orders/${enc(id)}/parts/${index}/delete`, {}),
  deleteKit: (kitId) => http('POST', `/api/kits/${enc(kitId)}/delete`, {}),
  completeOrderPart: (id, index, files) => http<Order>('POST', `/api/orders/${enc(id)}/parts/${index}/files`, { files }, UPLOAD_TIMEOUT_MS),
  // Первая проверка разбирает STEP (OCC): ждём дольше обычного запроса
  getKitCheck: (kitId) => http<KitCheck>('GET', `/api/kits/${enc(kitId)}/check`, undefined, MODEL_TIMEOUT_MS),
  getAnalysis: (runId, kind) => http('GET', `/api/runs/${enc(runId)}/${kind}`),
  startAnalysis: (runId, kind) => http('POST', `/api/runs/${enc(runId)}/${kind}`, {}),
  startFleet: (machine) => http<FleetState>('POST', '/api/fleet', { machine }),
  getFleet: (id) => http<FleetState | null>('GET', id ? `/api/fleet/${enc(id)}` : '/api/fleet'),
  ask: (runId, messages) => http<AssistantReply>('POST', '/api/assistant', { run: runId, messages }, ASSISTANT_TIMEOUT_MS),
};

/** Клиент по адресу страницы: ?mock (любое значение) — образцы, иначе сервер. */
export function createApi(search: string = typeof location === 'undefined' ? '' : location.search): Api {
  const params = new URLSearchParams(search);
  return params.has('mock') ? createMockApi(params.get('mock')) : realApi;
}

/* ---------- Режим ?mock ---------- */

/** Пауза после последнего события до state = done, мс (раннер дописывает manifest). */
const MOCK_TAIL_MS = 200;
/** Через сколько мс после старта A4 эмулируется ошибка в режиме ?mock=fail. */
const MOCK_FAIL_AFTER_MS = 500;

/** Прогоны-образцы режима ?mock. */
interface Samples {
  base: RunSummary;
  rerun: RunSummary;
  /** SYNTHETIC: базовый прогон с возвратом OP50 из A4 в A3 (итерация 2). */
  replan: RunSummary;
}

let samplesCache: Promise<Samples> | null = null;

/** Образцы грузятся отдельным чанком только в режиме ?mock. */
function samples(): Promise<Samples> {
  samplesCache ??= Promise.all([
    import('./mock/mock-base.json'), import('./mock/mock-rerun.json'), import('./mock/mock-replan.json'),
  ]).then(([base, rerun, replan]) => ({
    base: base.default as unknown as RunSummary,
    rerun: rerun.default as unknown as RunSummary,
    replan: replan.default as unknown as RunSummary,
  }));
  return samplesCache;
}

/** Событие эмуляции: at — мс от старта задачи. */
interface MockEvent {
  at: number;
  event: JobEvent;
}

/** Задача эмуляции: прогон-образец, время старта и его журнал. */
interface MockJob {
  kind: JobKind;
  run: RunSummary;
  t0: number;
  events: MockEvent[];
  total: number;
}

/**
 * Журнал задачи по образцу: run.events с реальными относительными временами (от первого события).
 * Образец без events (старый формат) даёт пустой журнал — задача просто завершается.
 */
export function mockTimeline(run: Pick<RunSummary, 'events'>): { events: MockEvent[]; total: number } {
  const list = run.events || [];
  const t0 = list.length ? Date.parse(list[0].ts) : 0;
  let prev = 0;
  const events = list.map((event) => {
    const raw = Date.parse(event.ts) - t0;
    prev = Number.isFinite(raw) ? Math.max(prev, raw) : prev;
    return { at: prev, event };
  });
  return { events, total: prev + MOCK_TAIL_MS };
}

/**
 * Клиент на образцах: mode — значение параметра ?mock. fail — расчёт падает на A4; empty — прогонов
 * ещё нет; replan — «Рассчитать» проигрывает синтетический возврат OP50 из A4 в A3.
 */
export function createMockApi(mode: string | null): Api {
  const fail = mode === 'fail';
  const empty = mode === 'empty';
  const withReplan = mode === 'replan';
  const extraRuns: RunSummary[] = [];
  const jobs = new Map<string, MockJob>();

  const startJob = (kind: JobKind, run: RunSummary): JobStarted => {
    const id = `mock-${kind}-${Date.now()}`;
    jobs.set(id, { kind, run, t0: performance.now(), ...mockTimeline(run) });
    if (empty && !extraRuns.find((r) => r.id === run.id)) extraRuns.push(run);
    return { job_id: id };
  };

  /** Прогоны истории образцов, новые сверху. */
  const allRuns = async (): Promise<RunSummary[]> => {
    const { base, rerun, replan } = await samples();
    if (empty) return [...extraRuns];
    return withReplan ? [replan, rerun, base] : [rerun, base];
  };

  return {
    mock: true,
    async getKits() {
      const { base } = await samples();
      return ['Команда_1', 'Команда_2', 'Команда_3', 'Команда_4'].map((id, i) => ({
        id, label: id, path: `/data/03/${id}`, part: id === 'Команда_3' ? base.part : `NP-0${i + 1}`,
      }));
    },
    async getRuns() {
      return (await allRuns()).map((r) => ({
        id: r.id, created: r.agents[0]?.started ?? null, part: r.part, status: r.status, base: r.base,
        changes: r.changes, duration_s: r.duration_s,
      }));
    },
    async getRun(id) {
      const { base, rerun, replan } = await samples();
      return structuredClone([rerun, replan, base].find((r) => r.id === id) ?? base);
    },
    // Инженерные данные образца — базовый прогон NP-03 (у перезапуска образца своих нет)
    async getEngineering() {
      return structuredClone((await import('./mock/mock-engineering.json')).default as unknown as Engineering);
    },
    async getTelemetry() {
      return structuredClone((await import('./mock/mock-telemetry.json')).default as unknown as Telemetry);
    },
    async compareRuns(before, after) {
      const { rerun } = await samples();
      return { ...structuredClone(rerun.diff as Diff), before, after };
    },
    // Сетку детали строит сервер из STEP (OCC); у образцов STEP нет — 3D-вида в режиме ?mock нет
    async getModel() {
      return null;
    },
    // Образцы без сервера: загружать некуда, шаблонов нет
    async getTemplates() {
      return [];
    },
    // SYNTHETIC: одна запись с синусом 53,3 Гц — для просмотра вкладки «Вибрации» без сервера
    async getVibroRecords() {
      return [MOCK_VIBRO_RECORD];
    },
    async getVibro() {
      return mockVibro();
    },
    async uploadVibro() {
      throw new HttpError('В режиме образцов загрузка записей недоступна: откройте интерфейс через сервер', 0);
    },
    async uploadKit() {
      throw new HttpError('В режиме образцов загрузка комплекта недоступна: откройте интерфейс через сервер', 0);
    },
    // Образцы без сервера: заказов нет, очередь считать некому
    async getOrders() {
      return [];
    },
    async uploadOrder() {
      throw new HttpError('В режиме образцов загрузка заказа недоступна: откройте интерфейс через сервер', 0);
    },
    async stopOrder() {
      throw new HttpError('В режиме образцов заказов нет', 0);
    },
    async resumeOrder() {
      throw new HttpError('В режиме образцов заказов нет', 0);
    },
    async runOrder() {
      throw new HttpError('В режиме образцов заказов нет', 0);
    },
    async orderFromKits() {
      throw new HttpError('В режиме образцов расчёт всех деталей недоступен: откройте интерфейс через сервер', 0);
    },
    async deleteOrder() {
      throw new HttpError('В режиме образцов заказов нет', 0);
    },
    async deleteOrderPart() {
      throw new HttpError('В режиме образцов заказов нет', 0);
    },
    async deleteKit() {
      throw new HttpError('В режиме образцов детали не удаляются', 0);
    },
    async completeOrderPart() {
      throw new HttpError('В режиме образцов заказов нет', 0);
    },
    // У образцов нет STEP и CSV комплекта: проверять нечего
    async getKitCheck() {
      return { ok: true, errors: 0, warnings: 0, findings: [] };
    },
    // Образцы без сервера: пробные пересчёты некому выполнять
    async getAnalysis(runId, kind) {
      return { state: 'none', kind, run: runId };
    },
    async startAnalysis() {
      throw new HttpError('В режиме образцов пробные пересчёты недоступны: откройте интерфейс через сервер', 0);
    },
    async startFleet() {
      throw new HttpError('В режиме образцов массовый пересчёт недоступен: откройте интерфейс через сервер', 0);
    },
    async getFleet() {
      return null;
    },
    async ask() {
      return {
        answer: 'В режиме образцов помощник не работает: ему нужна база прогона на сервере.',
        queries: [], files: [], mode: 'offline', blocked: false, unverified: [],
      };
    },
    async postRun() {
      const { base, replan } = await samples();
      return startJob('run', withReplan ? replan : base);
    },
    async postRerun() {
      const { rerun } = await samples();
      return startJob('rerun', rerun);
    },
    async getJob(id) {
      const job = jobs.get(id);
      if (!job) throw new HttpError('Задача не найдена', 404);
      const now = performance.now() - job.t0;
      let events = job.events.filter((e) => e.at <= now);
      const a4 = fail ? job.events.find((e) => e.event.agent === 'A4' && e.event.kind === 'started') : undefined;
      // Режим fail: задача не завершается успешно, даже если реальный журнал короче паузы до ошибки
      let state: Job['state'] = now >= job.total && !a4 ? 'done' : 'running';
      let error: string | null = null;
      if (a4) {
        const at = a4.at + MOCK_FAIL_AFTER_MS;
        if (now > at) {
          events = job.events.filter(
            (e) => e.at <= at && e.event.agent !== 'A5' && !(e.event.agent === 'A4' && e.event.kind !== 'started'),
          );
          const message = 'A4: для OP30 нет станка с допустимыми режимами (эмуляция ошибки)';
          events.push({ at, event: { ts: '', agent: 'A4', kind: 'failed', message } });
          state = 'failed';
          error = message;
        }
      }
      const base = Date.parse(job.run.events?.[0]?.ts ?? job.run.agents[0]?.started ?? '') || Date.now();
      return {
        job_id: id, kind: job.kind, state,
        run_id: state === 'done' || events.length ? job.run.id : null,
        // Метки времени — реальные времена образца; у эмулированной ошибки — от его начала
        events: events.map(({ at, event }) => ({ ...event, ts: event.ts || new Date(base + at).toISOString() })),
        elapsed_s: Math.min(now, job.total) / 1000,
        error,
        stderr_tail: error ? 'Traceback (most recent call last):\n  ...\nRuntimeError: эмуляция' : '',
      };
    },
  };
}

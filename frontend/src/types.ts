// Типы контракта JSON API веб-сервера (src/cncplan/web).
// Источники: summary.py (kits, runs, карточка прогона), jobs.py (задачи),
// orchestrator/diff.py diff_runs (сравнение), contracts/*.py (перечисления).
// Поля, которые сервер читает через .get() из файлов прогона, могут прийти null.

/* ---------- Перечисления ---------- */

/** Агенты конвейера: A1, A2, A6 параллельно → A3 ⇄ A4 → A5 (summary.AGENT_ORDER). */
export type AgentId = 'A1' | 'A2' | 'A6' | 'A3' | 'A4' | 'A5';

/** Статус прогона из manifest.json (runner): «running» — пока прогон не дописан. */
export type RunStatus = 'running' | 'complete' | 'partial' | 'blocked' | 'failed';

/** Статус операции маршрута (contracts/route.py RouteOperation.status). */
export type OpStatus = 'planned' | 'conditional' | 'blocked';

/** Решение по станку-кандидату (contracts/route.py Candidate.verdict). */
export type Verdict = 'feasible' | 'chosen' | 'rejected';

/** Уровень риска A6 (contracts/forecast.py RiskLevel). */
export type RiskLevel = 'low' | 'medium' | 'high' | 'unknown';

/** Статус прогноза станка (contracts/forecast.py ForecastStatus). */
export type ForecastStatus = 'ok' | 'in_failure' | 'insufficient_data';

/** Важность вопроса технологу (contracts/common.py Question.severity). */
export type Severity = 'blocker' | 'warn' | 'info';

/**
 * Вид события events.jsonl (runner.event): started, output, recomputed, cache_hit, external, replan,
 * replan_limit, failed; llm и llm_cache_hit — пояснение LLM (на ход агентов не влияет).
 */
export type EventKind =
  | 'started' | 'output' | 'recomputed' | 'cache_hit' | 'external' | 'replan' | 'replan_limit' | 'failed'
  | 'llm' | 'llm_cache_hit';

/** Вид задачи фонового запуска CLI (jobs.py Job.kind). */
export type JobKind = 'run' | 'rerun';

/** Состояние задачи (jobs.py Job.state). */
export type JobState = 'running' | 'done' | 'failed';

/* ---------- GET /api/kits ---------- */

/** Комплект участника (summary.list_kits). */
export interface Kit {
  id: string;
  label: string;
  /** Абсолютный путь папки комплекта на сервере. */
  path: string;
  /** Обозначение детали по имени STEP-файла. */
  part: string | null;
  /** Комплект загружен оператором через интерфейс (POST /api/kits), а не взят из data/. */
  uploaded?: boolean;
}

/** Вид файла комплекта: 3D-модель, требования, задание или справочник цеха (web/uploads.py). */
export type KitFileKind = 'step' | 'A02' | 'order' | 'A05_01' | 'A05_02' | 'A05_03' | 'A06_01' | 'A06_02' | 'A08' | 'A09';

/** Шаблон CSV для оператора (GET /api/templates). */
export interface KitTemplate {
  name: string;
  kind: KitFileKind;
  title: string;
  required: boolean;
}

/** Файл для POST /api/kits: имя и содержимое в base64. */
export interface UploadFile {
  name: string;
  content: string;
}

/* ---------- GET /api/runs ---------- */

/** Строка истории прогонов (summary.list_runs). */
export interface RunListItem {
  id: string;
  /** ISO-время создания (UTC из имени папки или первое событие). */
  created: string | null;
  part: string | null;
  status: RunStatus | null;
  /** Идентификатор базового прогона для rerun. */
  base: string | null;
  /** Изменения условий по-русски (change_applier.describe), «было → стало». */
  changes: string[];
  duration_s: number | null;
}

/* ---------- GET /api/runs/<id> ---------- */

/** Время и режим работы агента (summary.agents_timeline). */
export interface AgentTiming {
  agent: AgentId;
  /** «расчёт», «пересчёт», «из базового прогона (…)» — из manifest.agents. */
  mode: string | null;
  started: string | null;
  finished: string | null;
  seconds: number | null;
  /** Сводка результата (runner.agent_facts): «правил: 16», «ОК: 8, отказов: 0»…; null — результата нет. */
  summary: string | null;
  /** Сколько вопросов технологу в конверте результата. */
  questions: number;
  /** Файл результата в папке прогона («01_norms.json»…); у агента из кэша — тоже. */
  file: string | null;
}

/** Кандидат на станок для операции (summary.route_summary). */
export interface Candidate {
  machine: string;
  verdict: Verdict;
  reason_code: string | null;
  risk: number | null;
  level: RiskLevel | null;
  detail: string | null;
}

/** Операция маршрута (summary.route_summary). */
export interface RouteOp {
  /** Номер позиции строкой: «010», «020»… */
  seq: string;
  /** Код операции; у заблокированной позиции может отсутствовать. */
  op_code: string | null;
  name: string;
  machine_id: string | null;
  status: OpStatus;
  t_batch: number | null;
  /** Пояснение A3, как риск повлиял на выбор станка. */
  risk_effect: string | null;
  reason_code: string | null;
  candidates: Candidate[];
}

/** Маршрут прогона (summary.route_summary). */
export interface RouteSummary {
  batch_size: number | null;
  total_planned_minutes: number | null;
  ops: RouteOp[];
}

/** Признак, сильнее всего сдвинувший оценку риска (contracts/forecast.py Factor). */
export interface ForecastFactor {
  /** Ключ признака A6 (features.py: vib_max_24h, share_run_24h…); по нему — единица значения. Нет в старых сводках. */
  feature?: string | null;
  label_ru: string | null;
  value: number | string | null;
  contribution: number | null;
}

/** Прогноз по станку (summary.forecast_summary). */
export interface ForecastMachine {
  machine_id: string;
  risk: number | null;
  level: RiskLevel | null;
  status: ForecastStatus | null;
  in_failure_at_as_of: boolean;
  horizon_end: string | null;
  top_factors: ForecastFactor[];
}

/** Метрики модели A6 (summary.METRIC_KEYS). */
export interface ForecastMetrics {
  pr_auc: number | null;
  pr_auc_prior: number | null;
  roc_auc: number | null;
  brier: number | null;
  events_val: number | null;
  /** Строка вида «4/4». */
  event_recall_high: string | null;
}

/** Прогноз отказов M01–M03 (summary.forecast_summary). */
export interface ForecastSummary {
  /** «SYNTHETIC» для синтетических данных. */
  data_type: string | null;
  as_of: string | null;
  machines: ForecastMachine[];
  metrics: ForecastMetrics;
}

/** Результат проверки инварианта (invariants.json). */
export interface Invariant {
  check_id: string | null;
  ok: boolean | null;
  details: string[];
}

/** Вопрос технологу (questions.json). */
export interface Question {
  qid: string;
  origin_agent: string | null;
  severity: Severity | null;
  text: string;
  affected_ops: string[] | null;
  what_to_clarify: string | null;
  default_assumed: string | null;
}

/** Выпущенный документ (summary.docs_summary); первым идёт HTML-комплект. */
export interface DocItem {
  /** «HTML», «МК», «ОК», «ОК ТК», «A07_02», «JSON»… */
  kind: string | null;
  name: string;
  card_id: string | null;
  /** Адрес на сервере: /runs/<id>/out/… */
  url: string;
}

/** Строка A05_01 прогона (summary.machines_summary). */
export interface Machine {
  id: string;
  model: string | null;
  equipment_type: string | null;
  available: boolean;
}

/** Карточка прогона GET /api/runs/<id> (summary.run_summary). */
export interface RunSummary {
  id: string;
  part: string | null;
  /** Абсолютный путь комплекта (manifest.kit). */
  kit: string | null;
  as_of: string | null;
  status: RunStatus | null;
  base: string | null;
  changes: string[];
  /** Провайдер LLM («none», «anthropic»…). */
  llm: string | null;
  duration_s: number | null;
  agents: AgentTiming[];
  /** Обогащённые события всего прогона (как в /api/jobs): для повтора и прогонов из истории. */
  events: JobEvent[];
  route: RouteSummary | null;
  forecast: ForecastSummary | null;
  invariants: Invariant[];
  questions: Question[];
  docs: DocItem[];
  machines: Machine[];
  /** Собственный diff перезапуска с базовым прогоном (diff.json) или null. */
  diff: Diff | null;
}

/* ---------- Diff: GET /api/runs/<a>/compare/<b> и RunSummary.diff ---------- */

/** Пара «до → после». */
export interface BeforeAfter<T> {
  before: T;
  after: T;
}

/** Значение изменившегося поля операции (diff.FIELDS: machine_id, status, reason_code, requirement_ids, t_batch). */
export type DiffFieldValue = string | number | string[] | null;

/** Поля операции, которые сравнивает diff.route_diff. */
export interface DiffOpFields {
  machine_id?: BeforeAfter<string | null>;
  status?: BeforeAfter<OpStatus>;
  reason_code?: BeforeAfter<string | null>;
  requirement_ids?: BeforeAfter<string[]>;
  t_batch?: BeforeAfter<number | null>;
}

/** Изменившаяся операция (diff.route_diff → changed[]). */
export interface DiffChangedOp {
  key: string;
  seq: string;
  op_code: string | null;
  name: string;
  changes: DiffOpFields;
  /** Риск выбранного станка строкой «M01 2.1e-07 (low)». */
  risk: BeforeAfter<string | null>;
  /** Почему прежний станок не выбран (diff.change_reason). */
  reason: string | null;
}

/** Добавленная или снятая операция (diff.short_op). */
export interface DiffShortOp {
  key: string;
  seq: string;
  op_code: string | null;
  machine_id: string | null;
  status: OpStatus;
}

/** Заблокированная операция нового прогона. */
export interface DiffBlockedOp {
  seq: string;
  op_code: string | null;
  name: string;
  reason_code: string | null;
  features: string[];
}

/** Изменившееся поле карты (diff.cards_diff). */
export interface DiffCardField {
  field: string;
  before: string | null;
  after: string | null;
}

/** Изменения одной карты A4 (diff.cards_diff). */
export interface DiffCard {
  key: string;
  card_before: string | null;
  card_after: string | null;
  fields: DiffCardField[];
}

/** Вопрос в diff: qid и «[важность] текст». */
export interface DiffQuestion {
  qid: string;
  text: string;
}

/** Изменение прогноза по станку: «риск (уровень, статус)» строкой. */
export interface DiffForecast {
  machine_id: string;
  before: string | null;
  after: string | null;
}

/** Компактный diff двух прогонов (orchestrator/diff.py diff_runs). */
export interface Diff {
  /** Путь (или id в режиме ?mock) прогона «до». */
  before: string;
  after: string;
  /** Применённые изменения по-русски, «было → стало». */
  changes: string[];
  status: BeforeAfter<RunStatus | null>;
  added: DiffShortOp[];
  removed: DiffShortOp[];
  changed: DiffChangedOp[];
  total_minutes: BeforeAfter<number | null>;
  blocked: DiffBlockedOp[];
  process_cards: DiffCard[];
  questions: { added: DiffQuestion[]; removed: DiffQuestion[] };
  forecast: DiffForecast[];
  docs: { added: string[]; removed: string[] };
}

/* ---------- POST /api/run, /api/rerun и GET /api/jobs/<id> ---------- */

/** Тело POST /api/run. */
export interface RunRequest {
  /** id комплекта из /api/kits или абсолютный путь. */
  kit: string;
  /** ISO 8601 с часовым поясом или null. */
  as_of: string | null;
}

/** Тело POST /api/rerun: хотя бы одно из set, drop, as_of. */
export interface RerunRequest {
  base: string;
  /** «ТАБЛИЦА.КЛЮЧ.ПОЛЕ=ЗНАЧЕНИЕ» или «order.ПОЛЕ=ЗНАЧЕНИЕ». */
  set: string[];
  /** «ТАБЛИЦА.КЛЮЧ». */
  drop: string[];
  as_of: string | null;
}

/** Ответ 202 на POST /api/run и /api/rerun. */
export interface JobStarted {
  job_id: string;
}

/** Отказ A4 в событии replan (короткая форма Infeasibility): операция, станок, код причины. */
export interface Refusal {
  op: string;
  machine: string | null;
  reason_code: string | null;
}

/**
 * Событие прогона в ответе /api/jobs и RunSummary.events (jobs.EVENT_FIELDS). agent бывает и «runner».
 * summary и questions есть у событий результата (output, recomputed, cache_hit, external), если файл прочитался.
 */
export interface JobEvent {
  ts: string;
  agent: AgentId | 'runner' | string;
  kind: EventKind | string;
  /** Итерация A3/A4 (у started и replan). */
  iteration?: number;
  /** Файл результата в папке прогона. */
  file?: string;
  /** runner.agent_facts по payload файла: «элементов: 6, связей: 6». */
  summary?: string;
  /** Число вопросов технологу в конверте. */
  questions?: number;
  /** Отказы A4 у события replan. */
  refusals?: Refusal[];
  /** Текст ошибки у failed. */
  message?: string;
}

/** Состояние задачи GET /api/jobs/<id> (jobs.JobManager.status). */
export interface Job {
  job_id: string;
  kind: JobKind;
  state: JobState;
  /** Папка прогона; появляется, как только прогон начал писать events.jsonl. */
  run_id: string | null;
  events: JobEvent[];
  elapsed_s: number;
  error: string | null;
  stderr_tail: string;
}

/** Тело ответа с ошибкой (400/403/404/409/415/500). */
export interface ApiError {
  error: string;
}

/* ---------- 3D-модель детали (GET /api/kits/<id>/model, /api/runs/<id>/model; web/model3d.py) ---------- */

/** Оси детали в системе баз A/B/C. */
export type Axis = 'x' | 'y' | 'z';

/** Точка или вектор: x, y, z, мм. */
export type Vec3 = [number, number, number];

/** Сетка треугольников: координаты вершин подряд (x, y, z, мм от баз A/B/C) и тройки индексов. */
export interface Mesh {
  positions: number[];
  indices: number[];
}

/** Элемент A2 (F001…) и объём, который снимается при его обработке. */
export interface ModelFeature {
  fid: string;
  kind: string;
  /** Снимаемый объём; null — OCC не смог его выделить, элемент только подписывается. */
  mesh: Mesh | null;
  bounds: { lower: Vec3; upper: Vec3 };
  /** Стороны доступа: +Z, -Z, +X … */
  access_dirs: string[];
}

/** Операция маршрута для анимации: что она снимает. */
export interface ModelStep {
  seq: string;
  op_code: string;
  name: string | null;
  machine_id: string | null;
  status: string;
  /** Элементы, назначенные операции. */
  features: string[];
  /** Элементы, которые операция снимает впервые (у развёртывания после сверления — пусто). */
  cut: string[];
  /** Оси, по которым операция снимает припуск заготовки. */
  axes: Axis[];
  /** Вид шага для анимации (web/model3d.py step_kind); у старого сервера нет. */
  kind?: 'cut' | 'finish' | 'edges' | 'inspect' | 'move' | 'blocked';
}

/** 3D-модель детали: деталь, снимаемые объёмы элементов, заготовка и шаги маршрута. */
export interface PartModel {
  sha256: string;
  bbox: Record<Axis, number>;
  /** Заготовка из задания; origin — нижний угол в системе баз (припуск поровну с двух сторон). */
  blank: { size: Record<Axis, number>; origin: Vec3 } | null;
  part: Mesh;
  features: ModelFeature[];
  notes: string[];
  /** Пусто у модели комплекта (до расчёта). */
  steps: ModelStep[];
}

/* ---------- Помощник технолога (POST /api/assistant; cncplan/assistant) ---------- */

/** Реплика диалога с помощником. */
export interface AssistantMessage {
  role: 'user' | 'assistant';
  content: string;
}

/** Запрос помощника к базе прогона и что он вернул (показывается в «Откуда данные»). */
export interface AssistantQuery {
  sql: string;
  columns: string[];
  rows: unknown[][];
  row_count: number;
  truncated: boolean;
}

/** Документ, переведённый помощником в другой формат. */
export interface AssistantFile {
  name: string;
  url: string;
  format: string;
}

/** Ответ помощника: текст, запросы, файлы; blocked — ответ не прошёл проверку чисел и не показан. */
export interface AssistantReply {
  answer: string;
  queries: AssistantQuery[];
  files: AssistantFile[];
  mode: 'llm' | 'offline';
  blocked: boolean;
  unverified: string[];
}

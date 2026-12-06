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
  /** Проверка данных, которую сервер делает сразу при загрузке (только в ответе POST /api/kits). */
  check?: KitCheck | null;
  /** Профиль импорта применён: какие заводские названия заменены (только в ответе POST /api/kits). */
  import_log?: string[];
}

/** Находка проверки данных комплекта (GET /api/kits/<id>/check, kit_check.py). */
export interface KitCheckFinding {
  level: 'error' | 'warn';
  text: string;
  /** Файл, строка (requirement_id или поле задания) и столбец, где смотреть. */
  file: string;
  row: string;
  column: string;
  /** Сравниваемые значения: в CSV и в STEP. */
  csv: string | null;
  step: string | null;
}

/** Проверка данных комплекта до расчёта: CSV против STEP, формат U06, задание. */
export interface KitCheck {
  ok: boolean;
  errors: number;
  warnings: number;
  findings: KitCheckFinding[];
}

/** Итог детали в массовом пересчёте без станка (fleet.py). */
export type FleetVerdict = 'unaffected' | 'moved' | 'threat' | 'no_machine' | 'error';

export interface FleetItem {
  kit: string;
  label: string;
  part: string | null;
  state: 'queued' | 'running' | 'done';
  verdict: FleetVerdict | null;
  reason: string;
  /** Базовый прогон детали и пересчёт без станка. */
  base: string | null;
  run: string | null;
  used_ops?: string[];
  moved?: { op: string; from: string; to: string | null }[];
  blocked?: { op: string; why: string }[];
  minutes_before?: number | null;
  minutes_after?: number | null;
}

/** Массовый пересчёт всех деталей после отказа станка (POST /api/fleet, GET /api/fleet/<id>). */
export interface FleetState {
  id: string;
  machine: string;
  state: 'running' | 'done' | 'stopped';
  started: string;
  finished: string | null;
  items: FleetItem[];
}

/** Состояние детали заказа (web/orders.py): ждёт проверки, не принята, в очереди, считается, посчитана, сбой, остановлена. */
export type OrderPartState = 'checking' | 'rejected' | 'queued' | 'running' | 'done' | 'failed' | 'stopped';

/** Деталь заказа цеха. */
export interface OrderPart {
  /** Обозначение детали (по STEP-файлу). */
  part: string;
  state: OrderPartState;
  /** Идентификатор комплекта детали в /api/kits; null — файлы ещё не проверены или не приняты. */
  kit: string | null;
  path: string | null;
  job_id: string | null;
  /** Прогон детали, когда она посчитана. */
  run_id: string | null;
  /** Почему деталь не принята или расчёт упал. */
  error: string | null;
  elapsed_s: number | null;
  /** Непринятая деталь: её файлы сохранены (pid), видно, какие уже есть и каких не хватает. */
  pid?: string;
  files?: { name: string; kind: KitFileKind; title: string }[];
  missing?: string[];
}

/** Заказ цеха: несколько деталей одной загрузкой, расчёты идут по очереди. */
export interface Order {
  id: string;
  name: string;
  created: string;
  /** running — очередь идёт; stopped — остановлена, есть недосчитанные; done — очередь закончилась. */
  state: 'running' | 'done' | 'stopped';
  parts: OrderPart[];
  /** Файлы архива, которые не попали в заказ, с причиной. */
  skipped: string[];
}

/** Вид файла комплекта: 3D-модель, требования, задание или справочник цеха (web/uploads.py). */
export type KitFileKind = 'step' | 'A02' | 'order' | 'A05_01' | 'A05_02' | 'A05_03' | 'A06_01' | 'A06_02' | 'A08' | 'A09' | 'profile';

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
  /** Путь комплекта (manifest.kit): по нему при смене детали в шапке открывается её последний расчёт. */
  kit?: string | null;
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
  /** Все признаки станка в порядке модели (новые прогоны); у старых прогонов нет — тогда только top_factors. */
  factors?: ForecastFactor[];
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
  /** Разбор документа, по которому пересчитан прогон (приёмщик документов), или null. */
  intake?: IntakeSummary | null;
}

/** Принятое по документу изменение: адрес, «было → стало» и цитата-основание. */
export interface IntakeAccepted {
  what: string;
  old: string;
  new: string;
  quote: string;
  source: string;
}

/** Предложение, отклонённое предохранителем, с причиной. */
export interface IntakeRejected {
  what: string;
  reason: string;
  quote: string;
  source: string;
}

/** Итог разбора документа (summary.intake_summary). */
export interface IntakeSummary {
  document: string;
  sha256: string;
  /** Кто читал: «правила» или «правила и модель …». */
  reader: string;
  accepted: IntakeAccepted[];
  rejected: IntakeRejected[];
  /** Фразы документа, которые остались технологу. */
  unparsed: string[];
  issues: string[];
  /** Путь извещения внутри папки прогона. */
  notice: string;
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

/** Тело POST /api/intake: документ с изменением условий текстом или файлом (base64). */
export interface IntakeRequest {
  base: string;
  text?: string;
  name?: string;
  content?: string;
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

/* ---------- Инженерные данные прогона (GET /api/runs/<id>/engineering; web/engineering.py) ---------- */

/** Источник числа: справочник комплекта, строка и столбец. */
export interface SourceRef {
  /** Код справочника: «A06_02», «A05_01», «A02», «Задание», «STEP». */
  table: string;
  /** Имя файла в комплекте. */
  file: string;
  row: string | null;
  column: string | null;
}

/** Число с единицей, правилом получения и источниками (contracts/common.py Quantity). */
export interface Quantity {
  value: number | null;
  unit: string;
  /** Как получено число: правило и исходные значения. */
  derivation: string;
  sources: SourceRef[];
}

/** Производственное задание (00_kit.json order). */
export interface EngOrder {
  part_id: string | null;
  material: string | null;
  blank: Record<Axis, number> | null;
  batch_size: number | null;
  as_of: string | null;
}

/** Элемент STEP (02_geometry.json features + links). */
export interface EngFeature {
  fid: string;
  /** counterbore, pocket, step, through_hole… */
  kind: string;
  /** Размеры элемента, мм: dia, depth, width_x, length_y, corner_radius… */
  dims: Record<string, number>;
  position: Record<Axis, number>;
  access_dirs: string[];
  /** Элемент A02, с которым связан (C01, P01…). */
  element_id: string | null;
  requirement_ids: string[];
  /** Метод сопоставления с A02. */
  method: string | null;
  /** Невязка сопоставления, мм. */
  residual_mm: number | null;
  /** Номера позиций маршрута (seq), которым назначен элемент. */
  ops: string[];
}

/** Геометрия детали (02_geometry.json). */
export interface EngGeometry {
  units: string;
  bbox: Record<Axis, number>;
  volume_mm3: number | null;
  datum: { A: string | null; B: string | null; C: string | null; method: string | null; translation: number[] } | null;
  features: EngFeature[];
  unmatched_features: string[];
  unmatched_requirements: string[];
}

/** Строка требований A02 с покрытием. Номинал и отклонения — как в CSV (строкой: бывает «A», «H7»). */
export interface EngRequirement {
  requirement_id: string;
  element_id: string;
  feature_type: string;
  locator: string;
  x_mm: number | null;
  y_mm: number | null;
  z_mm: number | null;
  parameter: string;
  nominal: string;
  lower: string;
  upper: string;
  unit: string;
  bases: string[];
  measurement_id: string;
  note: string;
  /** Элемент STEP, с которым связано требование. */
  fid: string | null;
  /** Номера позиций маршрута (seq), которые обеспечивают требование. */
  ops: string[];
  /** Где требование закрыто: «ОК-010 пер.01», «ОК-ТК-110 п.01». */
  coverage: string[];
}

/** Режим перехода: выбранные значения, диапазон A06_02, предел станка и производные величины. */
export interface EngMode {
  cutting_resource_id: string;
  /** Политика выбора внутри диапазона: mid… */
  policy: string | null;
  n: Quantity | null;
  F: Quantity | null;
  ap: Quantity | null;
  passes: number | null;
  /** Диапазон строки A06_02 [мин, макс] и предел станка A05_01. */
  range: {
    n: [number, number] | null;
    F: [number, number] | null;
    ap: [number, number] | null;
    n_limit: number | null;
    F_limit: number | null;
  };
  /** Расчёт (не из справочника): vc = π·D·n/1000, м/мин; f = F/n, мм/об. */
  derived: { vc: Quantity | null; f_rev: Quantity | null };
}

/** Переход операционной карты (04_process.json op_cards[].transitions). */
export interface EngTransition {
  tr_no: string;
  tid: string;
  text: string;
  tool_id: string | null;
  holder_id: string | null;
  fixture_ids: string[];
  mode: EngMode | null;
  mode_note: string | null;
  compat_line: string | null;
  requirement_refs: string[];
  control_text: string | null;
  sources: SourceRef[];
}

/** Операция техпроцесса: маршрут A3 (03_route.json) вместе с картой A4 (04_process.json). */
export interface EngOp {
  key: string;
  seq: string;
  op_code: string | null;
  name: string;
  machine_id: string | null;
  workplace: string | null;
  status: OpStatus;
  setup_id: string | null;
  features: string[];
  requirement_ids: string[];
  t_pz: Quantity | null;
  t_sht: Quantity | null;
  t_batch: number | null;
  card_id: string | null;
  setup_text: string | null;
  op_control: string | null;
  risk_note: string | null;
  feasibility_text: string | null;
  block_reason: string | null;
  reason_code: string | null;
  /** Правила A04, применённые к операции (N01, U03…). */
  rules: string[];
  risk_effect: string | null;
  candidates: Candidate[];
  transitions: EngTransition[];
  sources: SourceRef[];
}

/** Одна проверка выполнимости операции на станке. */
export interface EngCheck {
  /** envelope, method, tool_machine, holder_machine, fixture_machine, mode_row, rpm_range, feed_range, reach. */
  check: string;
  ok: boolean;
  reason_code: string | null;
  text: string;
  elements: string[];
  fids: string[];
}

/** Ячейка матрицы «операция × станок» (04_process.json feasibility_table). */
export interface EngFeasibility {
  seq: string;
  op_code: string | null;
  machine_id: string;
  chosen: boolean;
  verdict: string;
  reason_codes: string[];
  checks: EngCheck[];
}

/** Строка ОК технического контроля. */
export interface EngInspectionLine {
  line_no: string;
  requirement_id: string;
  element_id: string | null;
  element_label: string | null;
  parameter: string;
  lower: number | null;
  upper: number | null;
  unit: string;
  criterion_text: string;
  method: string;
  instrument_id: string | null;
  /** Пригодность средства измерений; null — проверка не применима (база). */
  instrument_ok: boolean | null;
  instrument_note: string;
  result: string;
  sources: SourceRef[];
}

/** ОК технического контроля (04_process.json inspection_card). */
export interface EngInspection {
  card_id: string;
  seq: string;
  op_code: string | null;
  machine: string | null;
  setup_text: string | null;
  lines: EngInspectionLine[];
  t_pz: Quantity | null;
  t_sht: Quantity | null;
  rules: string[];
}

/** Правило A04 (01_norms.json rules). */
export interface EngRule {
  rule_id: string;
  text_excerpt: string;
  applies_to: string[];
  status: string;
  reason: string | null;
  check_id: string | null;
  /** Номера позиций маршрута (seq), где правило применено. */
  ops: string[];
}

/** Паспорт станка (A05_01). */
export interface EngMachine {
  id: string;
  model: string | null;
  equipment_type: string | null;
  cnc_type: string | null;
  available: boolean;
  operation_ids: string[];
  capacity: Record<Axis, number | null>;
  tool_slots: number | null;
  max_spindle_rpm: number | null;
  max_feed_mm_min: number | null;
  positioning_limit_mm: number | null;
  constraints: string | null;
}

/** Строка оснастки (A06_01): инструмент, державка, приспособление, средство измерений. */
export interface EngTool {
  id: string;
  category: string | null;
  description: string | null;
  diameter_mm: number | null;
  work_length_mm: number | null;
  machine_ids: string[];
  note: string | null;
}

/** Строка режимов (A06_02). */
export interface EngModeRow {
  id: string;
  material: string | null;
  tool_id: string | null;
  machine_ids: string[];
  n_min: number | null;
  n_max: number | null;
  feed_min: number | null;
  feed_max: number | null;
  ap_min: number | null;
  ap_max: number | null;
  note: string | null;
}

/** Модель A6 целиком: пороги уровней, метрики, сравнение с простыми правилами, качество данных. */
export interface EngForecast {
  split: string | null;
  model: {
    name: string | null;
    n_features: number;
    n_train: number | null;
    n_pos_train: number | null;
    n_events_train: number | null;
    trained_on: string | null;
  };
  thresholds: { high: number | null; medium: number | null } | null;
  levels_summary: string | null;
  metrics: Record<string, number | string | null>;
  /** prior, warning_rule, vibration_rule → их метрики. */
  baselines: Record<string, Record<string, number | string | null>>;
  data_quality: {
    duplicates: number;
    dropped_after_as_of: { a08_rows: number; a09_events: number } | null;
    time_gaps: number;
    operating_hours_resets: number;
    machines_without_forecast: string[];
  } | null;
  assumptions: string[];
}

/** Ответ GET /api/runs/<id>/engineering: всё, что нужно технологу, из файлов прогона без пересчёта. */
export interface Engineering {
  order: EngOrder | null;
  code_sha256: string | null;
  geometry: EngGeometry | null;
  requirements: EngRequirement[];
  ops: EngOp[];
  /** Допущения A4 (правила выбора режимов, вылета, пригодности СИ). */
  assumptions: string[];
  feasibility: EngFeasibility[];
  inspection: EngInspection | null;
  rules: EngRule[];
  machines: EngMachine[];
  tooling: EngTool[];
  modes: EngModeRow[];
  forecast: EngForecast | null;
}

/* ---------- Показания станков (GET /api/runs/<id>/telemetry; A08 и A09 до момента прогноза) ---------- */

/** Показание A08. */
export interface TelemetryPoint {
  t: string;
  state: string;
  hours: number | null;
  load: number | null;
  temp: number | null;
  vib: number | null;
  warn: number | null;
}

/** Событие A09. */
export interface TelemetryEvent {
  id: string;
  start: string;
  end: string | null;
  type: string;
  cause: string | null;
}

/** Показания и события по станкам; только данные не позже as_of. */
export interface Telemetry {
  as_of: string | null;
  data_type: string | null;
  machines: Record<string, { points: TelemetryPoint[]; events: TelemetryEvent[] }>;
}

// ── Вибрации шпинделя (GET /api/vibro, /api/vibro/<id>; расчёт — cncplan/vibro/analysis.py) ──

/** Режим записи: из имени файла или из таблицы слайда 5 задания; частоты вращения и зубцовая, Гц. */
export interface VibroMode {
  rpm?: number;
  teeth?: number;
  diameter_mm?: number;
  feed_mm_min?: number;
  depth_mm?: number;
  rotation_hz?: number;
  tooth_hz?: number;
  /** «имя файла» или «слайд 5 задания». */
  source?: string;
}

/** Запись осциллографа в data/vibro: параметры по заголовку, без расчёта. */
export interface VibroRecord {
  id: string;
  name: string;
  /** Папка внутри data/vibro, «» — корень. */
  folder: string;
  size_bytes: number;
  mode: VibroMode;
  fs_hz?: number | null;
  samples?: number;
  channels?: string[];
  duration_s?: number | null;
  error?: string;
}

/** Сигналы по окнам: время середины окна, с; СКЗ и пик виброскорости, мм/с; пик-фактор. */
export interface VibroSeries {
  t: number[];
  rms: number[];
  peak: number[];
  crest: number[];
}

export interface VibroChannel {
  name: string;
  /** «вдоль оси шпинделя» или «радиально». */
  axis: string;
  /** false — мало уровней квантования или импульсный сигнал: числа для справки. */
  reliable: boolean;
  notes: string[];
  acc_rms_m_s2: number;
  vel_rms_mm_s: number;
  vel_peak_mm_s: number;
  crest: number | null;
  /** Зона A–D по СКЗ виброскорости. */
  zone: string;
  series: VibroSeries;
}

export interface VibroResult {
  name: string;
  fs_hz: number;
  samples: number;
  duration_s: number;
  mode: VibroMode;
  method: {
    sensitivity_mv_per_ms2: number;
    band_hz: [number, number];
    window_s: number;
    step_s: number;
    edge_s: number;
    zones_mm_s: number[];
    sources: Record<string, string>;
  };
  channels: VibroChannel[];
}

/* ---------- Разбор прогона пробными пересчётами (GET/POST /api/runs/<id>/unblock|alternatives; orchestrator/trials.py) ---------- */

/** Операция маршрута пробного пересчёта. */
export interface TrialOp {
  key: string;
  seq: string | null;
  op_code: string | null;
  name: string | null;
  machine: string | null;
  status: 'planned' | 'conditional' | 'blocked';
  t_batch: number | null;
}

/** Изменение условий в формате rerun --change. */
export interface TrialChange {
  table: string;
  key: string;
  field: string | null;
  value: string | number | null;
  op: 'set' | 'drop' | 'add';
}

/** Предложение снять блокировку: изменения и итог их пробного пересчёта. */
export interface UnblockOption {
  text: string;
  why: string;
  /** Прогон, от которого считать с этими изменениями. */
  base: string;
  changes: TrialChange[];
  change_texts: string[];
  /** Пробный пересчёт выполнен; solves — после него заблокированных операций нет. */
  verified: boolean;
  error: string;
  solves: boolean;
  unblocked: string[];
  still_blocked: string[];
  new_blocked: string[];
  readiness: string | null;
  minutes_before: number | null;
  minutes_after: number | null;
}

export interface UnblockResult {
  run: string;
  blocked: string[];
  options: UnblockOption[];
  /** Действия в цехе, которые изменением справочника не проверить (например, активный отказ станка). */
  actions: { text: string; why: string }[];
}

/** Выполнимый вариант маршрута и его первое отличие от выбранного. */
export interface RouteVariant {
  title: string;
  condition: string[];
  machines: string[];
  transfers: number;
  minutes: number | null;
  readiness: string | null;
  ops: TrialOp[];
  first_difference: { op: string; current: string | null; variant: string | null; why_current: string } | null;
}

export interface AlternativesResult {
  run: string;
  current: { ops: TrialOp[]; minutes: number | null; machines: string[]; transfers: number; readiness: string | null };
  variants: RouteVariant[];
  tried: { title: string; ok: boolean; blocked: number; error: string }[];
  note?: string;
}

export type AnalysisKind = 'unblock' | 'alternatives';

/** Состояние фонового разбора прогона. */
export interface Analysis<T> {
  state: 'none' | 'running' | 'done' | 'failed';
  kind: AnalysisKind;
  run: string;
  result?: T;
  error?: string;
}

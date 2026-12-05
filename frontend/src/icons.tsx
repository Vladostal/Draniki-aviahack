// Иконки Lucide inline SVG: обводка и цвет текущего текста задаёт класс .ico (styles/app.css).

import type { ReactNode } from 'react';

/** Контуры иконок Lucide (viewBox 0 0 24 24). */
const PATHS = {
  /** arrow-right: «было → стало». */
  arrow: <><path d="M5 12h14" /><path d="m12 5 7 7-7 7" /></>,
  /** file-text: документ. */
  file: (
    <>
      <path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z" />
      <path d="M14 2v4a2 2 0 0 0 2 2h4" /><path d="M10 9H8" /><path d="M16 13H8" /><path d="M16 17H8" />
    </>
  ),
  /** download: скачать комплект ТД. */
  download: <><path d="M12 15V3" /><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" /><path d="m7 10 5 5 5-5" /></>,
  /** triangle-alert: баннер ошибки. */
  alert: (
    <>
      <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" />
      <path d="M12 9v4" /><path d="M12 17h.01" />
    </>
  ),
  /** chevron-down: стрелка списка комплектов. */
  chevron: <path d="m6 9 6 6 6-6" />,
  // Lucide sun и moon — переключатель темы
  sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2m-7.07-14.93 1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" /></>,
  moon: <path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" />,
  /** check. */
  check: <path d="M20 6 9 17l-5-5" />,
  /** play: «Рассчитать» (треугольник заливается цветом текста). */
  play: <polygon points="6 3 20 12 6 21 6 3" />,
  /** refresh-cw: «Пересчитать». */
  rerun: (
    <>
      <path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8" /><path d="M21 3v5h-5" />
      <path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16" /><path d="M8 16H3v5" />
    </>
  ),
  /** rotate-ccw: «Показать ещё раз» (повтор хода агентов). */
  replay: <><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" /><path d="M3 3v5h5" /></>,
  /** git-compare: «Сравнить два». */
  compare: (
    <>
      <circle cx="18" cy="18" r="3" /><circle cx="6" cy="6" r="3" />
      <path d="M13 6h3a2 2 0 0 1 2 2v7" /><path d="M11 18H8a2 2 0 0 1-2-2V9" />
    </>
  ),
  /** plus: «Загрузить свой комплект» рядом со списком комплектов. */
  plus: <><path d="M5 12h14" /><path d="M12 5v14" /></>,
  /** arrow-up: отправить вопрос помощнику. */
  send: <><path d="m5 12 7-7 7 7" /><path d="M12 19V5" /></>,
  /** x: закрыть панель. */
  close: <><path d="M18 6 6 18" /><path d="m6 6 12 12" /></>,
  /** message-circle: кнопка помощника. */
  chat: <path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z" />,
  /** square-pen: новый диалог. */
  fresh: (
    <>
      <path d="M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" />
      <path d="M18.375 2.625a1 1 0 0 1 3 3l-9.013 9.014a2 2 0 0 1-.853.505l-2.873.84a.5.5 0 0 1-.62-.62l.84-2.873a2 2 0 0 1 .506-.852z" />
    </>
  ),
  /** history: история чатов помощника. */
  history: <><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" /><path d="M3 3v5h5" /><path d="M12 7v5l4 2" /></>,
  /** box: «Исходный вид» 3D-модели детали. */
  box: (
    <>
      <path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z" />
      <path d="m3.3 7 8.7 5 8.7-5" /><path d="M12 22V12" />
    </>
  ),
  /** sliders-horizontal: настройки вида. */
  sliders: <><path d="M21 4h-7" /><path d="M10 4H3" /><path d="M21 12h-9" /><path d="M8 12H3" /><path d="M21 20h-5" /><path d="M12 20H3" /><path d="M14 2v4" /><path d="M8 10v4" /><path d="M16 18v4" /></>,
  /** maximize-2 и minimize-2: развернуть и свернуть панель. */
  max: <><path d="M15 3h6v6" /><path d="m21 3-7 7" /><path d="m3 21 7-7" /><path d="M9 21H3v-6" /></>,
  min: <><path d="m14 10 7-7" /><path d="M20 10h-6V4" /><path d="m3 21 7-7" /><path d="M4 14h6v6" /></>,
  /** panel-bottom-close: свернуть док. */
  down: <path d="m6 9 6 6 6-6" />,
  up: <path d="m18 15-6-6-6 6" />,

  // ---- Lucide: вкладки, строка состояния, статусы ----
  /** search: поиск по коду. */
  search: <><circle cx="11" cy="11" r="8" /><path d="m21 21-4.3-4.3" /></>,
  /** upload: свой комплект. */
  upload: <><path d="M12 3v12" /><path d="m17 8-5-5-5 5" /><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" /></>,
  /** clock: момент прогноза. */
  clock: <><circle cx="12" cy="12" r="10" /><path d="M12 6v6l4 2" /></>,
  /** circle-check: выполнено, назначено, доступен. */
  okc: <><circle cx="12" cy="12" r="10" /><path d="m9 12 2 2 4-4" /></>,
  /** ban: заблокировано, выключен. */
  ban: <><circle cx="12" cy="12" r="10" /><path d="m4.9 4.9 14.2 14.2" /></>,
  /** circle-help: вопросы технологу. */
  help: <><circle cx="12" cy="12" r="10" /><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3" /><path d="M12 17h.01" /></>,
  /** info: свойства выбранного объекта. */
  info: <><circle cx="12" cy="12" r="10" /><path d="M12 16v-4" /><path d="M12 8h.01" /></>,
  /** list-checks: сценарии проверки. */
  checks: <><path d="m3 17 2 2 4-4" /><path d="m3 7 2 2 4-4" /><path d="M13 6h8" /><path d="M13 12h8" /><path d="M13 18h8" /></>,
  /** list-tree: навигатор. */
  tree: <><path d="M21 12h-8" /><path d="M21 6H8" /><path d="M21 18h-8" /><path d="M3 6v4c0 1.1.9 2 2 2h3" /><path d="M3 10v6c0 1.1.9 2 2 2h3" /></>,
  /** route: маршрут обработки. */
  route: <><circle cx="6" cy="19" r="3" /><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15" /><circle cx="18" cy="5" r="3" /></>,
  /** table: переходы и режимы. */
  table: <><path d="M12 3v18" /><rect width="18" height="18" x="3" y="3" rx="2" /><path d="M3 9h18" /><path d="M3 15h18" /></>,
  /** ruler: требования чертежа. */
  ruler: (
    <>
      <path d="M21.3 15.3a2.4 2.4 0 0 1 0 3.4l-2.6 2.6a2.4 2.4 0 0 1-3.4 0L2.7 8.7a2.41 2.41 0 0 1 0-3.4l2.6-2.6a2.41 2.41 0 0 1 3.4 0Z" />
      <path d="m14.5 12.5 2-2" /><path d="m11.5 9.5 2-2" /><path d="m8.5 6.5 2-2" /><path d="m17.5 15.5 2-2" />
    </>
  ),
  /** clipboard-check: технический контроль. */
  clipboard: (
    <>
      <rect width="8" height="4" x="8" y="2" rx="1" ry="1" />
      <path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2" /><path d="m9 14 2 2 4-4" />
    </>
  ),
  /** book-open: справочники. */
  book: (
    <>
      <path d="M12 7v14" />
      <path d="M3 18a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h5a4 4 0 0 1 4 4 4 4 0 0 1 4-4h5a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-6a3 3 0 0 0-3 3 3 3 0 0 0-3-3z" />
    </>
  ),
  /** folder: комплект документов. */
  folder: <path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z" />,
  /** list: журнал расчёта. */
  list: <><path d="M3 12h.01" /><path d="M3 18h.01" /><path d="M3 6h.01" /><path d="M8 12h13" /><path d="M8 18h13" /><path d="M8 6h13" /></>,
  /** cpu: агенты. */
  cpu: (
    <>
      <rect width="16" height="16" x="4" y="4" rx="2" /><rect width="6" height="6" x="9" y="9" rx="1" />
      <path d="M15 2v2" /><path d="M15 20v2" /><path d="M2 15h2" /><path d="M2 9h2" /><path d="M20 15h2" /><path d="M20 9h2" /><path d="M9 2v2" /><path d="M9 20v2" />
    </>
  ),
  /** shield-check: проверки прогона. */
  shield: (
    <>
      <path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z" />
      <path d="m9 12 2 2 4-4" />
    </>
  ),
  /** flask-conical: учебные данные. */
  flask: (
    <>
      <path d="M14 2v6a2 2 0 0 0 .245.96l5.51 10.08A2 2 0 0 1 18 22H6a2 2 0 0 1-1.755-2.96l5.51-10.08A2 2 0 0 0 10 8V2" />
      <path d="M6.453 15h11.094" /><path d="M8.5 2h7" />
    </>
  ),
  /** activity: риск отказа. */
  activity: <path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2" />,
  /** wrench: оснастка. */
  wrench: <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z" />,
  /** corner-down-right: переход операции. */
  tr: <><path d="m15 10 5 5-5 5" /><path d="M4 4v7a4 4 0 0 0 4 4h12" /></>,

  // ---- Свои знаки объектов техпроцесса (той же обводкой) ----
  /** Отверстие: вид сверху. */
  hole: <><circle cx="12" cy="12" r="9" /><circle cx="12" cy="12" r="3.5" /></>,
  /** Карман: контур детали и полость. */
  pocket: <><rect x="3" y="5" width="18" height="14" rx="1" /><rect x="7.5" y="9" width="9" height="6" rx="2" /></>,
  /** Уступ: профиль ступени. */
  step: <path d="M3 19h18V5h-8v7H3z" />,
  /** Плоскость и контур: грань в изометрии. */
  plane: <path d="M3 15 9 7h12l-6 8z" />,
  /** База: знак базы по ЕСКД — треугольник на поверхности и рамка с буквой. */
  datum: <><path d="M3 21h18" /><path d="m12 21-4-6h8z" /><path d="M12 15v-4" /><rect x="8" y="3" width="8" height="8" rx="1" /></>,
  /** Операция: фреза над поверхностью. */
  op: <><path d="M9 2h6v10l-3 4-3-4z" /><path d="M9 7h6" /><path d="M4 21h16" /></>,
  /** Станок: станина, шпиндель, стол. */
  machine: <><rect x="3" y="3" width="18" height="15" rx="2" /><path d="M12 3v5" /><path d="M10 8h4v3h-4z" /><path d="M7 14h10" /><path d="M7 21h10" /></>,
} satisfies Record<string, ReactNode>;

export type IconName = keyof typeof PATHS;

export interface IconProps {
  name: IconName;
  /** Дополнительный класс: цвет вида объекта (k-geo, k-proc, k-mach, k-doc) или состояния (ok, warn, bad). */
  className?: string;
}

/** Знак вида элемента STEP (contracts/geometry.py Feature.kind). */
const FEATURE_ICON: Record<string, IconName> = {
  through_hole: 'hole', blind_hole: 'hole', counterbore: 'hole', pocket: 'pocket', slot: 'pocket',
  step: 'step', bottom_step: 'step', boss: 'step', base_plane: 'plane', outer_contour: 'plane', chamfer: 'plane',
};

/** Значок элемента по его виду; неизвестный вид — общий знак детали. */
export const featureIcon = (kind: string | null | undefined): IconName => (kind && FEATURE_ICON[kind]) || 'box';

/** Иконка Lucide; для экранного диктора скрыта (подпись даёт текст рядом). */
export function Icon({ name, className }: IconProps) {
  return (
    <svg className={className ? `ico ${className}` : 'ico'} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      {PATHS[name]}
    </svg>
  );
}

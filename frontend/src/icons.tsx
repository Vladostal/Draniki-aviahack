// Иконки Lucide inline SVG: обводка 2,75 и цвет текущего текста задаёт класс .ico (global.css).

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
  /** external-link: комплект ТД в новой вкладке. */
  open: (
    <>
      <path d="M15 3h6v6" /><path d="M10 14 21 3" />
      <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
    </>
  ),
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
} satisfies Record<string, ReactNode>;

export type IconName = keyof typeof PATHS;

export interface IconProps {
  name: IconName;
  /** Дополнительный класс: ico-in — стрелка 18px внутри строки текста. */
  className?: string;
}

/** Иконка Lucide; для экранного диктора скрыта (подпись даёт текст рядом). */
export function Icon({ name, className }: IconProps) {
  return (
    <svg className={className ? `ico ${className}` : 'ico'} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      {PATHS[name]}
    </svg>
  );
}

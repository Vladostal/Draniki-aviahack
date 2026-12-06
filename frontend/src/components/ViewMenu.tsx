// Меню «Вид»: всё, что касается внешнего вида окна, в одном месте — масштаб, тема и размеры панелей.
// Масштаб меняется шагами по 10 % и увеличивает всё окно целиком (текст, таблицы, кнопки, модель), как масштаб браузера.
// Выбор хранится в браузере; до отрисовки его применяет скрипт в index.html.
// data-testid: view-menu-open, view-menu, scale-down, scale-up, scale-value, scale-reset, theme-light, theme-dark, layout-reset.

import { useEffect, useRef, useState } from 'react';
import { Icon } from '../icons';

/** Ключи выбора темы и масштаба в localStorage (их же читает скрипт в index.html). */
const THEME_KEY = 'cncplan-theme';
const SCALE_KEY = 'cncplan-scale';
/** Масштаб окна, %: границы и шаг. */
const SCALE = { min: 80, max: 160, step: 10, initial: 100 } as const;

/** Тема окна. */
export type Theme = 'light' | 'dark';

/** Масштаб из сохранённой строки: число в границах, иначе 100. */
function readScale(raw: string | null | undefined): number {
  const value = Number(raw);
  return raw && Number.isFinite(value) && value >= SCALE.min && value <= SCALE.max ? Math.round(value) : SCALE.initial;
}

/** Запись в localStorage; недоступное хранилище (приватный режим) — без ошибки. */
const save = (key: string, value: string) => { try { localStorage.setItem(key, value); } catch { /* хранилище недоступно */ } };
/** Чтение из localStorage; недоступное хранилище — null. */
const load = (key: string): string | null => { try { return localStorage.getItem(key); } catch { return null; } };

/** Кнопка и меню «Вид»: масштаб, тема, размеры панелей. */
export function ViewMenu({ onResetLayout }: { onResetLayout: () => void }) {
  const [open, setOpen] = useState(false);
  const [theme, setTheme] = useState<Theme>(() => (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'));
  const [scale, setScale] = useState<number>(() => readScale(load(SCALE_KEY)));
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    save(THEME_KEY, theme);
  }, [theme]);
  useEffect(() => {
    // zoom у корня масштабирует окно целиком и сохраняет раскладку на всю высоту, как масштаб браузера
    document.documentElement.style.zoom = scale === 100 ? '' : String(scale / 100);
    save(SCALE_KEY, String(scale));
  }, [scale]);

  // Меню закрывается щелчком мимо и клавишей Esc
  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e: PointerEvent) => { if (!boxRef.current?.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); setOpen(false); } };
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey, true);
    };
  }, [open]);

  const step = (delta: number) => setScale((value) => Math.min(SCALE.max, Math.max(SCALE.min, value + delta)));
  return (
    <div className="menu-box" ref={boxRef}>
      <button
        type="button" className="btn" data-testid="view-menu-open" aria-haspopup="dialog" aria-expanded={open}
        title="Масштаб, тема и размеры панелей" onClick={() => setOpen(!open)}
      >
        <Icon name="sliders" />Вид
      </button>
      {open && (
        <div className="menu" role="dialog" aria-label="Настройки вида" data-testid="view-menu">
          <div className="menu-row">
            <span>Масштаб</span>
            <div className="stepper">
              <button type="button" className="btn ibtn" data-testid="scale-down" aria-label="Мельче" disabled={scale <= SCALE.min} onClick={() => step(-SCALE.step)}>−</button>
              <output data-testid="scale-value" aria-live="polite">{scale} %</output>
              <button type="button" className="btn ibtn" data-testid="scale-up" aria-label="Крупнее" disabled={scale >= SCALE.max} onClick={() => step(SCALE.step)}>+</button>
              <button type="button" className="btn" data-testid="scale-reset" disabled={scale === SCALE.initial} onClick={() => setScale(SCALE.initial)}>100 %</button>
            </div>
          </div>
          <div className="menu-row">
            <span>Тема</span>
            <div className="seg" role="group" aria-label="Тема">
              <button type="button" data-testid="theme-light" aria-pressed={theme === 'light'} onClick={() => setTheme('light')}><Icon name="sun" />Светлая</button>
              <button type="button" data-testid="theme-dark" aria-pressed={theme === 'dark'} onClick={() => setTheme('dark')}><Icon name="moon" />Тёмная</button>
            </div>
          </div>
          <div className="menu-row">
            <span>Панели</span>
            <button type="button" className="btn" data-testid="layout-reset" onClick={onResetLayout}>Вернуть размеры</button>
          </div>
        </div>
      )}
    </div>
  );
}

// Шапка: логотип и название Draniki, вкладки экранов, выбор комплекта, тема, кнопка «Рассчитать».
// Группа A (port:run). Источник: clay: index.html 19–32; app.js renderKits, syncPartPill, setBusy, обработчики init.
// Сохранены data-testid: topbar, kit-select, run-button. Деталь видна в выборе комплекта, у бренда её нет.

import type { Kit } from '../types';
import type { ScreenId, ScreenTab } from '../screens';
import { useState } from 'react';
import { Icon } from '../icons';
import logoUrl from '../assets/logo.png';
import './Header.css';

export interface HeaderProps {
  kits: Kit[];
  /** id выбранного комплекта; '' — комплектов нет (опция «комплектов нет»). */
  kitId: string;
  onKitChange: (kitId: string) => void;
  /** Идёт расчёт: выбор комплекта и кнопка заблокированы. */
  busy: boolean;
  /** «Рассчитать»: полный прогон выбранного комплекта. */
  onRun: () => void;
  /** Экраны приложения (вкладки в шапке); пусто — вкладок нет. */
  tabs?: ScreenTab[];
  screen?: ScreenId;
  onScreen?: (id: ScreenId) => void;
  /** Кнопка «+» рядом со списком комплектов: открывает окно загрузки своего комплекта (UploadKit). */
  onUpload?: () => void;
}

/** Подпись комплекта в списке: деталь («NP-03»); без детали — имя папки; загруженный — «NP-05 · свой». */
function kitOptionLabel(kit: Kit): string {
  const name = kit.part || kit.label;
  return kit.uploaded ? `${name} · свой` : name;
}

export function Header({ kits, kitId, onKitChange, busy, onRun, tabs = [], screen, onScreen, onUpload }: HeaderProps) {
  return (
    <header className="top" data-testid="topbar">
      <div className="wrap top-row">
        <p className="brand">
          <img className="brand-logo" src={logoUrl} alt="" width={40} height={40} />
          Draniki
        </p>
        {tabs.length > 0 && (
          // Экраны — обычные слова с подчёркиванием у текущего, не пилюли
          <nav className="screens" aria-label="Экраны" data-testid="screen-tabs">
            {tabs.map((t, i) => (
              <button
                key={t.id} type="button" className="screen-tab" data-testid={`tab-${t.id}`}
                aria-current={t.id === screen ? 'page' : undefined} disabled={t.disabled}
                title={`${t.label} (клавиша ${i + 1})`} onClick={() => onScreen?.(t.id)}
              >
                {t.label}
              </button>
            ))}
          </nav>
        )}
        <label className="kit-field">
          <span className="sr">Комплект</span>
          <select
            id="kit-select" className="kit-select" data-testid="kit-select" aria-label="Комплект детали"
            value={kits.length ? kitId : ''} disabled={busy}
            onChange={(e) => onKitChange(e.target.value)}
          >
            {kits.length
              ? kits.map((k) => <option key={k.id} value={k.id} title={k.label}>{kitOptionLabel(k)}</option>)
              : <option value="">комплектов нет</option>}
          </select>
          <Icon name="chevron" className="kit-chev" />
        </label>
        {/* Свой комплект — отдельной кнопкой «+» рядом со списком, а не спрятанным пунктом внутри него */}
        {onUpload && (
          <button
            type="button" className="theme-toggle kit-add" data-testid="kit-upload" disabled={busy}
            aria-label="Загрузить свой комплект" title="Загрузить свой комплект: STEP, требования, задание" onClick={onUpload}
          >
            <Icon name="plus" />
          </button>
        )}
        <ThemeToggle />
        <button type="button" className="btn-big" id="run-button" data-testid="run-button" disabled={busy} onClick={onRun}>
          <Icon name="play" />
          <span>Рассчитать</span>
        </button>
      </div>
    </header>
  );
}

type Theme = 'light' | 'dark';

/** Тема из атрибута, который выставил скрипт в index.html до отрисовки. */
const currentTheme = (): Theme =>
  (typeof document !== 'undefined' && document.documentElement.dataset.palette === 't1-dark' ? 'dark' : 'light');

/** Переключатель светлой и тёмной темы; выбор запоминается в браузере. */
function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(currentTheme);
  const toggle = () => {
    const next: Theme = theme === 'dark' ? 'light' : 'dark';
    const palette = next === 'dark' ? 't1-dark' : 't1';
    document.documentElement.dataset.palette = palette;
    document.documentElement.dataset.theme = palette;
    try { localStorage.setItem('cncplan-theme', next); } catch { /* приватный режим: тема только на сессию */ }
    setTheme(next);
  };
  const label = theme === 'dark' ? 'Светлая тема' : 'Тёмная тема';
  return (
    <button type="button" className="theme-toggle" data-testid="theme-toggle" aria-label={label} title={label} onClick={toggle}>
      <Icon name={theme === 'dark' ? 'sun' : 'moon'} />
    </button>
  );
}

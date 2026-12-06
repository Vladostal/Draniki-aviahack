// Верхняя панель окна: «Загрузить», «Рассчитать», поиск по кодам и меню «Вид» (масштаб, тема, размеры панелей).
// Деталь выбирается слева на вкладке «Детали»: отдельного списка комплектов в шапке нет.
// Помощник открывается вкладкой правой панели: второй кнопки для него здесь нет.

import type { ReactNode } from 'react';
import { Icon } from '../icons';
import type { Kit } from '../types';
import { ViewMenu } from './ViewMenu';

/** Свойства шапки: комплекты, выбранный комплект, занятость расчётом и действия кнопок. */
export interface TopBarProps {
  /** Комплекты и выбранный: по нему подписана кнопка «Рассчитать». */
  kits: Kit[];
  kitId: string;
  /** Идёт расчёт: «Загрузить» и «Рассчитать» недоступны. */
  busy: boolean;
  onRun: () => void;
  /** Загрузка своего комплекта; undefined — недоступна (режим образцов). */
  onUpload?: () => void;
  onSearch: () => void;
  /** Вернуть размеры панелей к исходным. */
  onResetLayout: () => void;
  /** Значок проверки данных выбранного комплекта (KitCheck) после названия программы. */
  kitStatus?: ReactNode;
}

/** Название детали: номер; загруженная через «Загрузить» — с пометкой «(свой)». */
const kitName = (k: Kit): string => `${k.part ?? k.label}${k.uploaded ? ' (свой)' : ''}`;

/** Шапка окна: название, проверка комплекта, «Загрузить», «Рассчитать», поиск и меню «Вид». */
export function TopBar({ kits, kitId, busy, onRun, onUpload, onSearch, onResetLayout, kitStatus }: TopBarProps) {
  const part = kits.find((k) => k.id === kitId);
  return (
    <header className="topbar" data-testid="topbar">
      <div className="brand" title="Draniki: техпроцесс для станков с ЧПУ"><i className="brand-mark"><Icon name="op" /></i>Draniki</div>
      {kitStatus}
      {onUpload && (
        <button type="button" className="tbtn" data-testid="upload-open" disabled={busy} onClick={onUpload} title="Загрузить свою деталь (STEP, требования, задание) или архив .zip с несколькими деталями — заказ цеха">
          <Icon name="upload" />Загрузить
        </button>
      )}
      <button
        type="button" className="btn primary" data-testid="run-button" disabled={busy || !kitId} onClick={onRun}
        title={part ? `Рассчитать деталь ${kitName(part)}` : 'Выберите деталь слева на вкладке «Детали»'}
      >
        <Icon name="play" />{busy ? 'Идёт расчёт' : 'Рассчитать'}
      </button>
      <span className="grow" />
      <button type="button" className="search-open" data-testid="search-open" onClick={onSearch} title="Найти операцию, элемент, требование, станок или инструмент по коду">
        <Icon name="search" /><span>Поиск по коду</span><kbd>Ctrl K</kbd>
      </button>
      <span className="grow" />
      <ViewMenu onResetLayout={onResetLayout} />
    </header>
  );
}

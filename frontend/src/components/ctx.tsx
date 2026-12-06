// Общее состояние окна для панелей: прогон, инженерные данные, выбранный объект и связанное с ним.
// Панели в сеть не ходят и состояние не хранят: читают отсюда и сообщают о выборе через select().

import { createContext, useContext } from 'react';
import type { Focus, Sel } from '../selection';
import type { Engineering, RunSummary } from '../types';

/** Вкладки дока под 3D-видом. */
export type DockTab = 'route' | 'reqs' | 'control' | 'machines' | 'refs' | 'changes' | 'options' | 'questions' | 'log';

/** Общее состояние окна: прогон, инженерные данные, выбор и связанное с ним, действия окна. */
export interface Workspace {
  run: RunSummary | null;
  eng: Engineering | null;
  sel: Sel;
  focus: Focus;
  /** Выбрать объект: его покажут «Свойства», связанное подсветится во всех панелях. */
  select: (sel: Sel) => void;
  /** Открыть вкладку дока. */
  openTab: (tab: DockTab) => void;
  /** Открыть (или вернуть закрытую) вкладку центральной области: 3D-модель или вибрации. */
  openView: (view: CenterPinned) => void;
}

/** Вкладки центральной области, кроме документов: их тоже можно закрыть крестиком и открыть снова. */
export type CenterPinned = 'model' | 'vibro';

const EMPTY_SET: ReadonlySet<string> = new Set();

/** Контекст окна; значение по умолчанию — окно без прогона, ничего не выбрано. */
export const WorkspaceContext = createContext<Workspace>({
  run: null, eng: null, sel: { t: 'part' },
  focus: { fids: EMPTY_SET, seqs: EMPTY_SET, reqs: EMPTY_SET, machines: EMPTY_SET, tools: EMPTY_SET },
  select: () => {}, openTab: () => {}, openView: () => {},
});

/** Состояние окна для панели. */
export const useWorkspace = (): Workspace => useContext(WorkspaceContext);

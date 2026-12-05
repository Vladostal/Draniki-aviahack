// Общий контракт визуализаций хода агентов: пропсы сцены.
// Каждая сцена сама ведёт проигрыватель useAgentPlayback по events.

import type { StageState } from '../../format';
import type { JobEvent, RunSummary } from '../../types';

export interface StageProps {
  /** Состояние сцены: running — идёт живой расчёт (события приходят), done — прогон показан. */
  stage: StageState;
  /** Журнал: живой job.events во время расчёта и после ошибки, run.events после завершения. */
  events: JobEvent[];
  /** Показанный прогон (только при stage = done), для сводок агентов, если журнала нет. */
  run: RunSummary | null;
  /** Перезапуск (rerun): часть агентов придёт из кэша базового прогона. */
  isRerun: boolean;
  /** performance.now() старта живого расчёта: реальный таймер, не зависит от темпа показа. */
  timerStart: number | null;
  /** Секунды на таймере вне расчёта: длительность прогона или время до остановки; null — «—». */
  timerSeconds: number | null;
  /** Сцена сообщает, идёт ли показ живого расчёта: true — расчёт идёт или очередь событий ещё доигрывается
   *  после его конца; false — сцена показала всё. */
  onShowChange?: (showing: boolean) => void;
}

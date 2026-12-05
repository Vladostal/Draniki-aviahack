// Общий контракт визуализаций хода агентов (graph, conveyor, orbit): пропсы сцены и регистрация повтора.
// Каждая сцена сама ведёт проигрыватель useAgentPlayback по events и отдаёт его replay наружу.

import { useEffect } from 'react';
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
  /** Сцена сообщает функцию повтора; AgentStage вызывает её кнопкой «Показать ещё раз». */
  onReplayReady?: (replay: () => void) => void;
  /** Сцена сообщает, идёт ли показ живого расчёта: true — расчёт идёт или очередь событий ещё доигрывается
   *  после его конца; false — сцена показала всё. Повтор кнопкой показом расчёта не считается. */
  onShowChange?: (showing: boolean) => void;
}

/** Передаёт replay проигрывателя наверх (AgentStage) при монтировании и смене функции. */
export function useReplayReady(onReplayReady: StageProps['onReplayReady'], replay: (speed?: number) => void): void {
  useEffect(() => {
    onReplayReady?.(() => replay());
  }, [onReplayReady, replay]);
}

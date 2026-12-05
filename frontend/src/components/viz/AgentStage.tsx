// Сцена хода агентов в секции #hero: граф передачи результатов между агентами (StageProps). Под сценой — «Показать ещё раз», когда прогон показан,
// у него есть журнал и граф доиграл живой расчёт; живая область диктора — здесь, общая для всех визуализаций.
// Атрибут data-showing="on" — граф ещё показывает живой расчёт: Hero.css по нему прячет готовые числа.

import { useCallback, useEffect, useRef, useState, type ComponentType } from 'react';
import { Icon } from '../../icons';
import { GraphStage } from './graph/Stage';
import type { StageProps } from './StageProps';
import './AgentStage.css';

/** Имя визуализации из ?viz=. */
export type VizName = 'graph';

export const VIZ_NAMES: readonly VizName[] = ['graph'];
export const DEFAULT_VIZ: VizName = 'graph';

const STAGES: Record<VizName, ComponentType<StageProps>> = {
  graph: GraphStage,
};

/** Визуализация по адресу страницы: ?viz=<имя>; неизвестное имя или его отсутствие — graph. */
export function vizFromSearch(search: string): VizName {
  const value = new URLSearchParams(search).get('viz');
  return (VIZ_NAMES as readonly string[]).includes(value ?? '') ? (value as VizName) : DEFAULT_VIZ;
}

export interface AgentStageProps extends Omit<StageProps, 'onReplayReady' | 'onShowChange'> {
  viz: VizName;
  /** Текст для экранного диктора (App.announceAgents): role=status, aria-live=polite. */
  announcement: string;
  /** Граф доиграл живой расчёт до конца (один раз на расчёт): по нему можно переходить к «Изменениям». */
  onShowEnd?: () => void;
  /** Идёт ли показ живого расчёта (см. StageProps.onShowChange): для Hero «Идёт расчёт», пока граф не доиграл. */
  onShowChange?: (showing: boolean) => void;
}

export function AgentStage({ viz, announcement, onShowEnd, onShowChange, ...props }: AgentStageProps) {
  const replayRef = useRef<(() => void) | null>(null);
  // Стабильная функция: сцена не перерегистрирует повтор на каждом рендере
  const onReplayReady = useCallback((replay: () => void) => { replayRef.current = replay; }, []);
  const [showing, setShowing] = useState(false);
  const onStageShow = useCallback((value: boolean) => setShowing(value), []);
  // Был ли живой расчёт с последнего конца показа: onShowEnd — только после него, не при открытии из истории
  const sawLive = useRef(false);
  if (props.stage === 'running') sawLive.current = true;
  if (props.stage === 'failed') sawLive.current = false;
  const endRef = useRef(onShowEnd);
  endRef.current = onShowEnd;
  const changeRef = useRef(onShowChange);
  changeRef.current = onShowChange;

  useEffect(() => {
    changeRef.current?.(showing);
    if (!showing && props.stage === 'done' && sawLive.current) {
      sawLive.current = false;
      endRef.current?.();
    }
  }, [showing, props.stage]);

  const Stage = STAGES[viz];
  const canReplay = props.stage === 'done' && props.events.length > 0 && !showing;

  return (
    <div className="agent-stage" data-viz={viz} data-showing={showing ? 'on' : 'off'}>
      <Stage key={viz} {...props} onReplayReady={onReplayReady} onShowChange={onStageShow} />
      {canReplay ? (
        <button
          type="button" className="btn-mid stage-replay" data-testid="replay-button"
          onClick={() => replayRef.current?.()}
        >
          <Icon name="replay" />
          Показать ещё раз
        </button>
      ) : (
        // Место кнопки занято и без неё: граф не прыгает по высоте, когда кнопка появляется
        <span className="btn-mid stage-replay stage-replay-slot" aria-hidden="true">
          <Icon name="replay" />
          Показать ещё раз
        </span>
      )}
      <p className="sr" role="status" aria-live="polite">{announcement}</p>
    </div>
  );
}

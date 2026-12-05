// Временная сцена-заглушка: шаги агентов списком по проигрывателю и реальный таймер.
// Нужна, пока graph и conveyor не нарисованы; состояние шага — атрибутом data-kind, не пилюлей.

import { agentName, stepText, useAgentPlayback } from '../../agentflow';
import { StageClock } from './StageClock';
import { useReplayReady, type StageProps } from './StageProps';
import './AgentStage.css';

export function StepList({ name, ...props }: StageProps & { name: string }) {
  const { stage, events, run, timerStart, timerSeconds, onReplayReady } = props;
  const playback = useAgentPlayback({ events, live: stage === 'running' });
  useReplayReady(onReplayReady, playback.replay);

  return (
    <div className="viz-stub" data-testid={`stage-${name}`} data-viz={name}>
      <p className="viz-stub-clock" aria-hidden="true">
        <StageClock stage={stage} events={events} run={run} timerStart={timerStart} timerSeconds={timerSeconds} />
        <span className="unit">с</span>
      </p>
      <ol className="viz-stub-steps">
        {playback.steps.map((s) => (
          <li key={s.key} data-kind={s.kind}>
            <span className="viz-stub-agent">{s.agent} {agentName(s.agent)}</span>
            <span className="viz-stub-text">{stepText(s)}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

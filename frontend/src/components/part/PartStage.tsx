// 3D-вид детали на экране «Маршрут»: обработка по маршруту A3 на модели из STEP.
// Операция за операцией снимается припуск заготовки и объёмы элементов, инструмент идёт по элементу.
// Связь со схемой маршрута в обе стороны:
// - выбор операции на схеме (selectedSeq) проигрывает обработку этой операции;
// - при проигрывании всего маршрута текущая операция сообщается наверх (onStep), и схема с карточкой
//   операции идут вслед за анимацией.
// Весь маршрут проигрывается при первом показе прогона; пока экран скрыт, анимация стоит.
// Деталь крутится мышью в любую сторону, колесо приближает; «Исходный вид» или двойной щелчок возвращают ракурс.
// Справа от модели — короткая карточка выбранной операции (aside) и кнопка «Весь маршрут».
// Сцена (three.js) грузится отдельным чанком; без WebGL или в режиме ?mock блока нет.

import { useEffect, useRef, useState, type ReactNode } from 'react';
import type { Api } from '../../api';
import { haltIndex, leftovers, offsetAt, pose, stepDuration, stockLeft, toolAt, type Pose, type ToolPose } from '../../partplan';
import type { PartModel, RunSummary } from '../../types';
import { Icon } from '../../icons';
import { Facts } from '../ui';
import type { PartScene, PoseLook, StockLook } from './scene';
import './PartStage.css';

export interface PartStageProps {
  api: Api;
  /** Показанный прогон: модель его STEP и шаги его маршрута. */
  run: RunSummary;
  /** Номер позиции (seq), выбранной на схеме маршрута; её обработка проигрывается. */
  selectedSeq: string | null;
  /** Анимация всего маршрута дошла до позиции seq. */
  onStep?: (seq: string) => void;
  /** Короткая карточка выбранной операции справа от модели (над кнопкой «Весь маршрут»). */
  aside?: ReactNode;
  /** Что показать без модели (?mock, нет WebGL, модель ещё грузится): подробная карточка операции. */
  fallback?: ReactNode;
}

/** Пауза на заготовке перед первой операцией, мс. */
const LEAD_MS = 700;

/** Что сейчас показывает анимация; start — момент начала с учётом пауз, пока экран скрыт. */
type Play =
  | { kind: 'final' }
  | { kind: 'route'; start: number }
  | { kind: 'step'; index: number; start: number };

const reducedMotion = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
const easeInOut = (t: number) => (t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2);

/** Ответ похож на модель: сетка детали, элементы и шаги — массивы (иначе сервер старый или ответил не тем). */
export function isModel(value: unknown): value is PartModel {
  const m = value as PartModel | null;
  return Boolean(
    m && typeof m === 'object' && m.part && Array.isArray(m.part.positions) && Array.isArray(m.part.indices)
    && Array.isArray(m.features) && Array.isArray(m.steps) && m.bbox && typeof m.sha256 === 'string',
  );
}

export function PartStage({ api, run, selectedSeq, onStep, aside, fallback = null }: PartStageProps) {
  const [model, setModel] = useState<PartModel | null>(null);
  const [broken, setBroken] = useState(false);
  // Шаг анимации: -1 — заготовка, номер шага — операция, null — анимация закончилась
  const [current, setCurrent] = useState<number | null>(null);

  const canvasRef = useRef<HTMLCanvasElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const modelRef = useRef<PartModel | null>(null);
  const sceneRef = useRef<PartScene | null>(null);
  const playRef = useRef<Play>({ kind: 'final' });
  const currentRef = useRef<number | null>(null);
  // Последняя позиция, о которой сообщила анимация: такой выбор на схеме не перезапускает обработку
  const reportedRef = useRef<string | null>(null);
  const onStepRef = useRef(onStep);
  onStepRef.current = onStep;
  const selectedRef = useRef(selectedSeq);
  selectedRef.current = selectedSeq;

  // Модель прогона. Ошибку не показываем: 3D — дополнение к схеме и картам
  useEffect(() => {
    let alive = true;
    api.getModel('runs', run.id).then(
      (m) => { if (alive) setModel(isModel(m) ? m : null); },
      () => { if (alive) setModel(null); },
    );
    return () => { alive = false; };
  }, [api, run.id]);

  modelRef.current = model;
  const sha = model?.sha256 ?? '';

  // Новый прогон — весь маршрут с начала (стоит, пока экран скрыт)
  useEffect(() => {
    if (!model) return;
    // Выбор, который уже стоял на схеме до загрузки модели, — не щелчок: маршрут играет целиком
    reportedRef.current = selectedRef.current;
    playRef.current = model.steps.length && !reducedMotion()
      ? { kind: 'route', start: performance.now() }
      : { kind: 'final' };
    // Только при смене прогона, а не при каждом новом объекте модели
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model?.sha256, run.id]);

  // Выбор на схеме: проигрываем обработку выбранной операции
  useEffect(() => {
    const m = modelRef.current;
    if (!m || !selectedSeq || selectedSeq === reportedRef.current) return;
    reportedRef.current = selectedSeq;
    const index = m.steps.findIndex((s) => s.seq === selectedSeq);
    if (index >= 0) playRef.current = { kind: 'step', index, start: performance.now() };
  }, [selectedSeq, model]);

  // Сцена: создаётся на STEP (sha256) и живёт, пока деталь та же
  useEffect(() => {
    const canvas = canvasRef.current;
    const box = boxRef.current;
    if (!sha || !canvas || !box) return;
    let disposed = false;
    let frame = 0;
    let last = 0;
    let scene: PartScene | null = null;
    let observer: ResizeObserver | null = null;
    let themeWatch: MutationObserver | null = null;

    void import('./scene').then(({ PartScene, readPalette }) => {
      const first = modelRef.current;
      if (disposed || !first) return;
      try {
        scene = new PartScene(canvas, first, readPalette());
      } catch {
        setBroken(true);
        return;
      }
      const s = scene;
      sceneRef.current = s;
      setBroken(false);
      observer = new ResizeObserver(() => s.resize(box.clientWidth, box.clientHeight));
      observer.observe(box);
      s.resize(box.clientWidth, box.clientHeight);
      themeWatch = new MutationObserver(() => s.setPalette(readPalette()));
      themeWatch.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'data-palette'] });

      const tick = (now: number) => {
        frame = requestAnimationFrame(tick);
        const dt = last ? now - last : 0;
        last = now;
        const play = playRef.current;
        // Экран скрыт: время анимации не идёт, при показе она продолжится с того же места
        if (document.hidden || !box.clientWidth) {
          if (play.kind !== 'final') play.start += dt;
          return;
        }
        const m = modelRef.current;
        if (!m) return;
        const shown = frameAt(m, play, now);
        if (play.kind !== 'final' && shown.step === null) playRef.current = { kind: 'final' };
        s.setPose(shown.pose, shown.tool, shown.look);
        s.setAutoRotate(shown.rotate && !reducedMotion());
        s.render();
        if (currentRef.current !== shown.step) {
          currentRef.current = shown.step;
          setCurrent(shown.step);
          // Весь маршрут: схема и карточка операции идут за анимацией
          const step = shown.step !== null && shown.step >= 0 ? m.steps[shown.step] : null;
          if (play.kind === 'route' && step) {
            reportedRef.current = step.seq;
            onStepRef.current?.(step.seq);
          }
        }
      };
      frame = requestAnimationFrame(tick);
    }, () => setBroken(true));

    return () => {
      disposed = true;
      cancelAnimationFrame(frame);
      observer?.disconnect();
      themeWatch?.disconnect();
      scene?.dispose();
      sceneRef.current = null;
    };
  }, [sha]);

  if (!model || broken) return <>{fallback}</>;

  const replay = () => {
    reportedRef.current = null;
    playRef.current = { kind: 'route', start: performance.now() };
  };
  const caption = captionOf(model, current);
  return (
    <div className="part-stage" data-testid="part-stage">
      <div className="part-view" ref={boxRef}>
        <canvas ref={canvasRef} className="part-canvas" role="img" aria-label={`3D-модель детали ${run.part ?? ''}`.trim()} />
        <button
          type="button" className="part-home" data-testid="part-home" onClick={() => sceneRef.current?.resetView()}
          title="Вернуть деталь в исходный вид (или двойной щелчок по модели)"
        >
          <Icon name="box" />Исходный вид
        </button>
        {caption.length > 0 && <Facts className="part-caption" testId="part-caption" items={caption} live />}
      </div>
      <div className="part-side">
        {aside}
        {model.steps.length > 0 && (
          <button type="button" className="btn-mid part-play" data-testid="part-play" onClick={replay} title="Обработка по маршруту операция за операцией">
            <Icon name="play" />Весь маршрут
          </button>
        )}
      </div>
    </div>
  );
}

/**
 * Подпись на модели — только когда без неё не понять картинку: маршрут остановлен на заблокированной
 * операции (вся деталь красная) или к концу остался несрезанный материал.
 */
function captionOf(model: PartModel, current: number | null): ReactNode[] {
  const halt = haltIndex(model);
  if (halt >= 0 && (current === null || current >= halt)) {
    return [<span className="tx-bad" key="halt">Обработка остановлена: {model.steps[halt].seq} заблокирована</span>];
  }
  if (current !== null && current < model.steps.length) return [];
  return leftovers(model).length || stockLeft(model).length
    ? [<span className="tx-bad" key="left">Материал не снят</span>]
    : [];
}

interface FrameState {
  pose: Pose;
  tool: ToolPose | null;
  /** Шаг для подписи и схемы; null — анимация закончилась (показ готовой детали). */
  step: number | null;
  /** Как показать деталь: несрезанные элементы, припуск, остановка маршрута, сдвиг при перемещении. */
  look: PoseLook;
  rotate: boolean;
}

/**
 * Припуск, который маршрут не снимет, становится полупрозрачным с первой операции, снимающей элементы:
 * иначе он закрыл бы обработку под собой. В конце маршрута — цветом ошибки.
 */
function stockLook(model: PartModel, step: number | null): StockLook {
  if (!stockLeft(model).length) return 'solid';
  if (step === null) return 'blocked';
  const firstCut = model.steps.findIndex((s) => s.cut.length > 0);
  return firstCut >= 0 && step >= firstCut ? 'ghost' : 'solid';
}

/** Кадр шага i в доле t (0…1); после первой заблокированной операции — остановленная красная деталь. */
function stepFrame(model: PartModel, i: number, t: number, rotate: boolean): FrameState {
  const halt = haltIndex(model);
  if (halt >= 0 && i >= halt) {
    return { pose: pose(model, halt), tool: null, step: i, look: { halted: true }, rotate: true };
  }
  return {
    pose: pose(model, i, t), tool: t < 1 ? toolAt(model, i, t) : null, step: i,
    look: { stock: stockLook(model, i), offset: offsetAt(model, i, t) }, rotate,
  };
}

/** Кадр анимации в момент now. */
function frameAt(model: PartModel, play: Play, now: number): FrameState {
  const halt = haltIndex(model);
  const end = halt >= 0 ? halt : model.steps.length;
  const final: FrameState = halt >= 0
    ? { pose: pose(model, halt), tool: null, step: null, look: { halted: true }, rotate: true }
    : {
      pose: pose(model, end), tool: null, step: null, rotate: true,
      look: { blocked: new Set(leftovers(model)), stock: stockLook(model, null) },
    };
  if (play.kind === 'final') return final;
  if (play.kind === 'step') {
    const s = model.steps[play.index];
    if (!s) return final;
    const t = Math.min(1, (now - play.start) / stepDuration(s, model));
    return stepFrame(model, play.index, easeInOut(t), t >= 1);
  }
  // Весь маршрут: операции по очереди до первой заблокированной, на ней — остановка
  let elapsed = now - play.start - LEAD_MS;
  if (elapsed < 0) return { pose: pose(model, -1), tool: null, step: -1, look: {}, rotate: false };
  for (let i = 0; i < end; i++) {
    const d = stepDuration(model.steps[i], model);
    if (elapsed < d) return stepFrame(model, i, easeInOut(elapsed / d), false);
    elapsed -= d;
  }
  if (halt >= 0 && elapsed < stepDuration(model.steps[halt], model)) return stepFrame(model, halt, 1, false);
  return halt >= 0 ? { ...final, step: halt } : final;
}

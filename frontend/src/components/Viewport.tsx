// 3D-вид детали — рабочий инструмент окна, а не иллюстрация.
// - До расчёта показывает модель выбранного комплекта, после — модель прогона.
// - Выбрана операция: деталь сразу показана в состоянии после неё, без анимации резания.
// - Выбран элемент, требование или переход: готовая деталь, связанные элементы подсвечены.
// - Выбрана база A/B/C: показана её плоскость. Оси X, Y, Z идут из нуля системы баз.
// - Щелчок по полости на модели выбирает элемент STEP; перетаскивание вращает, колесо приближает.
// - Полоса этапов внизу: заготовка, каждая операция маршрута, готовая деталь. Щелчок по этапу сразу показывает
//   деталь после него и подписывает, что этап сделал; операция этапа выбирается в окне (onStep).
// Сцена (three.js) грузится отдельным чанком; без WebGL или модели — текстовая заглушка.

import { useEffect, useRef, useState, type ReactNode } from 'react';
import type { Api } from '../api';
import { haltIndex, leftovers, pose, stockLeft, type Pose } from '../partplan';
import type { Axis, ModelStep, PartModel } from '../types';
import type { PartScene, PoseLook, StockLook, ViewName } from './part/scene';

/** Свойства 3D-вида: источник модели, выбранная операция, подсветка и выбор элемента щелчком. */
export interface ViewportProps {
  api: Api;
  /** Что показывать: модель прогона или комплекта; null — нечего. */
  source: { scope: 'runs' | 'kits'; id: string } | null;
  /** Номер позиции (seq) выбранной операции: деталь показывается в состоянии после неё. */
  selectedSeq: string | null;
  /** Элементы, связанные с выбранным объектом. */
  highlight: ReadonlySet<string>;
  /** Плоскость выбранной базы: «z=0», «x=0»… */
  datum: string | null;
  /** Щелчок по модели: элемент под курсором или null (мимо элементов). */
  onPick?: (fid: string | null) => void;
  /** Выбран этап обработки: позиция операции (seq) или null — заготовка либо готовая деталь. */
  onStep?: (seq: string | null) => void;
}

/** Сдвиг указателя, после которого жест считается вращением, а не щелчком, px. */
const CLICK_SLOP = 4;

/** Показанный этап: -1 — заготовка, номер шага маршрута, null — готовая деталь. */
type Stage = number | null;

const VIEW_BUTTONS: readonly (readonly [ViewName, string])[] = [
  ['iso', 'Изометрия'], ['top', 'Сверху'], ['front', 'Спереди'], ['right', 'Справа'], ['bottom', 'Снизу'],
];

/** Что этап сделал с деталью, словами: снятый припуск, полученные или доработанные элементы. */
function stageWork(step: ModelStep): string {
  const parts: string[] = [];
  if (step.axes.length) parts.push(`снят припуск по ${step.axes.map((a) => a.toUpperCase()).join(', ')}`);
  if (step.cut.length) parts.push(`${step.cut.length > 1 ? 'получены элементы' : 'получен элемент'} ${step.cut.join(', ')}`);
  const rework = step.features.filter((fid) => !step.cut.includes(fid));
  if (rework.length) parts.push(`${step.cut.length ? 'доработаны' : rework.length > 1 ? 'обработаны элементы' : 'обработан элемент'} ${rework.join(', ')}`);
  return parts.join('; ');
}

/** Ответ похож на модель: сетка детали, элементы и шаги — массивы. */
function isModel(value: unknown): value is PartModel {
  const m = value as PartModel | null;
  return Boolean(
    m && typeof m === 'object' && m.part && Array.isArray(m.part.positions) && Array.isArray(m.part.indices)
    && Array.isArray(m.features) && Array.isArray(m.steps) && m.bbox && typeof m.sha256 === 'string',
  );
}

/** Плоскость базы из текста «z=0». */
export function datumPlane(text: string | null): { axis: Axis; at: number } | null {
  const m = /^\s*([xyz])\s*=\s*(-?\d+(?:[.,]\d+)?)/i.exec(text ?? '');
  return m ? { axis: m[1].toLowerCase() as Axis, at: Number(m[2].replace(',', '.')) } : null;
}

/** 3D-вид детали с ходом обработки по маршруту. */
export function Viewport({ api, source, selectedSeq, highlight, datum, onPick, onStep }: ViewportProps) {
  const [model, setModel] = useState<PartModel | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'none' | 'broken'>('loading');
  // «Заготовка» выбрана в полосе этапов: операция в окне при этом не выбрана
  const [blank, setBlank] = useState(false);

  const canvasRef = useRef<HTMLCanvasElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const modelRef = useRef<PartModel | null>(null);
  const sceneRef = useRef<PartScene | null>(null);
  const stageRef = useRef<Stage>(null);
  const onPickRef = useRef(onPick);
  onPickRef.current = onPick;
  const highlightRef = useRef(highlight);
  highlightRef.current = highlight;
  const datumRef = useRef(datum);
  datumRef.current = datum;

  const scope = source?.scope ?? null;
  const id = source?.id ?? null;

  useEffect(() => {
    if (!scope || !id) { setModel(null); setState('none'); return undefined; }
    let alive = true;
    setState('loading');
    api.getModel(scope, id).then(
      (m) => { if (alive) { const ok = isModel(m); setModel(ok ? m : null); setState(ok ? 'ready' : 'none'); } },
      () => { if (alive) { setModel(null); setState('none'); } },
    );
    return () => { alive = false; };
  }, [api, scope, id]);

  modelRef.current = model;

  // Этап: выбранная операция — деталь после неё; иначе заготовка (если выбрана в полосе) или готовая деталь
  const index = model && selectedSeq ? model.steps.findIndex((s) => s.seq === selectedSeq) : -1;
  const stage: Stage = index >= 0 ? index : blank && model?.steps.length ? -1 : null;
  stageRef.current = stage;
  useEffect(() => { if (selectedSeq) setBlank(false); }, [selectedSeq]);
  useEffect(() => { setBlank(false); }, [model]);

  useEffect(() => { sceneRef.current?.setDatum(datumPlane(datum)); }, [datum, model]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const box = boxRef.current;
    if (!model || !canvas || !box) return undefined;
    let disposed = false;
    let frame = 0;
    let scene: PartScene | null = null;
    let observer: ResizeObserver | null = null;
    let themeWatch: MutationObserver | null = null;
    let down: { x: number; y: number } | null = null;

    const onDown = (e: PointerEvent) => { down = { x: e.clientX, y: e.clientY }; };
    const onUp = (e: PointerEvent) => {
      const from = down;
      down = null;
      if (!from || !scene || e.button !== 0) return;
      if (Math.hypot(e.clientX - from.x, e.clientY - from.y) > CLICK_SLOP) return;
      onPickRef.current?.(scene.pick(e.clientX, e.clientY));
    };

    void import('./part/scene').then(({ PartScene, readPalette }) => {
      const first = modelRef.current;
      if (disposed || !first) return;
      try {
        scene = new PartScene(canvas, first, readPalette());
      } catch {
        setState('broken');
        return;
      }
      const s = scene;
      sceneRef.current = s;
      s.setDatum(datumPlane(datumRef.current));
      observer = new ResizeObserver(() => s.resize(box.clientWidth, box.clientHeight));
      observer.observe(box);
      s.resize(box.clientWidth, box.clientHeight);
      themeWatch = new MutationObserver(() => s.setPalette(readPalette()));
      themeWatch.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
      canvas.addEventListener('pointerdown', onDown);
      canvas.addEventListener('pointerup', onUp);

      const tick = () => {
        frame = requestAnimationFrame(tick);
        const m = modelRef.current;
        if (document.hidden || !box.clientWidth || !m) return;
        // Состояние детали на этапе — сразу конечное: резание не проигрывается
        const shown = stageFrame(m, stageRef.current);
        s.setPose(shown.pose, null, { ...shown.look, highlight: highlightRef.current });
        s.setAutoRotate(false);
        s.render();
      };
      frame = requestAnimationFrame(tick);
    }, () => setState('broken'));

    return () => {
      disposed = true;
      cancelAnimationFrame(frame);
      observer?.disconnect();
      themeWatch?.disconnect();
      canvas.removeEventListener('pointerdown', onDown);
      canvas.removeEventListener('pointerup', onUp);
      scene?.dispose();
      sceneRef.current = null;
    };
    // Зависимость — сама модель, а не её хэш: у перезапуска та же деталь, но холст уже новый
  }, [model]);

  // Пока грузится модель другого прогона, на экране остаётся прежняя: холст не пересоздаётся
  if (!model || state === 'broken') {
    return (
      <div className="view" data-testid="viewport" data-state={state}>
        <div className="view-empty">
          {(state === 'loading' || (state === 'ready' && !model)) && <span>Строю 3D-модель из STEP…</span>}
          {state === 'none' && (
            <>
              <b>3D-модель недоступна</b>
              <span>{source ? 'Сервер не отдал модель детали. Таблицы и свойства работают без неё.' : 'Выберите комплект и нажмите «Рассчитать».'}</span>
            </>
          )}
          {state === 'broken' && <><b>3D-вид не запустился</b><span>Браузер не дал WebGL. Таблицы и свойства работают без модели.</span></>}
        </div>
      </div>
    );
  }

  const steps = model.steps;
  const step = stage !== null && stage >= 0 ? steps[stage] : null;
  const halt = haltIndex(model);
  const unfinished = leftovers(model).length > 0 || stockLeft(model).length > 0;
  const pickStage = (next: Stage) => {
    setBlank(next === -1);
    onStep?.(next !== null && next >= 0 ? steps[next].seq : null);
  };
  // Подпись этапа: что показано и что этап сделал с деталью
  let caption: ReactNode;
  if (step) {
    const work = stageWork(step);
    const stopped = halt >= 0 && stage !== null && stage >= halt;
    caption = (
      <>
        Этап {(stage ?? 0) + 1} из {steps.length}: <span className="c">{step.seq}</span> {step.name}
        {step.machine_id && <> · <span className="c">{step.machine_id}</span></>}
        {stopped
          ? <span className="bad"> · обработка остановлена: операция {steps[halt].seq} заблокирована</span>
          : work && <> · {work}</>}
      </>
    );
  } else if (stage === -1) caption = 'Заготовка до обработки';
  else if (halt >= 0) caption = <span className="bad">Обработка остановлена: операция {steps[halt].seq} заблокирована</span>;
  else if (unfinished) caption = <span className="bad">Маршрут снимает не весь материал</span>;
  else caption = 'Готовая деталь после всех операций';
  return (
    <div className="view" ref={boxRef} data-testid="viewport" data-state="ready">
      <canvas ref={canvasRef} role="img" aria-label="3D-модель детали" />
      <div className="view-tools">
        <div className="seg" role="group" aria-label="Вид">
          {VIEW_BUTTONS.map(([name, label]) => (
            <button key={name} type="button" data-testid={`view-${name}`} onClick={() => sceneRef.current?.setView(name)}>{label}</button>
          ))}
        </div>
      </div>
      {steps.length > 0 && (
        <div className="view-foot">
          <div className="view-step" role="status" data-testid="view-step">{caption}</div>
          <div className="seg view-stages" role="group" aria-label="Этапы обработки" data-testid="view-stages">
            <button type="button" aria-pressed={stage === -1} data-testid="stage-blank" onClick={() => pickStage(-1)}>Заготовка</button>
            {steps.map((s, i) => (
              <button
                key={s.seq} type="button" className={`c${s.status === 'blocked' ? ' bad' : ''}`} aria-pressed={stage === i}
                data-testid={`stage-${s.seq}`} title={`${s.seq} ${s.name ?? ''}: деталь после операции`} onClick={() => pickStage(i)}
              >
                {s.seq}
              </button>
            ))}
            <button type="button" aria-pressed={stage === null} data-testid="stage-final" onClick={() => pickStage(null)}>Готовая деталь</button>
          </div>
        </div>
      )}
      <div className="view-axes" aria-hidden="true"><span className="x">X</span><span className="y">Y</span><span className="z">Z</span><span>от баз A, B, C</span></div>
    </div>
  );
}

/** Что показано в кадре: поза хода обработки и её вид. */
interface FrameState {
  pose: Pose;
  look: PoseLook;
}

/** Припуск, который маршрут не снимет: полупрозрачный с первой операции, снимающей элементы; в конце — цветом ошибки. */
function stockLook(model: PartModel, step: number | null): StockLook {
  if (!stockLeft(model).length) return 'solid';
  if (step === null) return 'blocked';
  const firstCut = model.steps.findIndex((s) => s.cut.length > 0);
  return firstCut >= 0 && step >= firstCut ? 'ghost' : 'solid';
}

/**
 * Деталь на этапе: -1 — заготовка, i — после шага i, null — после всего маршрута.
 * После первой заблокированной операции деталь не меняется и показана цветом ошибки.
 */
function stageFrame(model: PartModel, stage: Stage): FrameState {
  const halt = haltIndex(model);
  if (stage === -1) return { pose: pose(model, -1), look: {} };
  if (stage === null) {
    return halt >= 0
      ? { pose: pose(model, halt), look: { halted: true } }
      : { pose: pose(model, model.steps.length), look: { blocked: new Set(leftovers(model)), stock: stockLook(model, null) } };
  }
  if (halt >= 0 && stage >= halt) return { pose: pose(model, halt), look: { halted: true } };
  return { pose: pose(model, stage), look: { stock: stockLook(model, stage) } };
}

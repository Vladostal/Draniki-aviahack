// 3D-сцена детали на three.js: деталь, снимаемые объёмы элементов, припуск заготовки и инструмент.
//
// Координаты — мм в системе баз A/B/C, ось Z вверх (как в STEP и 02_geometry.json).
// Снимаемый объём элемента при снятии сжимается к дну со стороны доступа: остаётся замкнутым телом,
// поэтому видна глубина, на которую уже прошёл инструмент. Припуск заготовки — шесть плит вокруг
// габарита детали; их толщина уменьшается, когда операция снимает припуск по своей оси.
// Модуль грузится отдельным чанком (import()) только при показе 3D-вида.

import * as THREE from 'three';
import { TrackballControls } from 'three/examples/jsm/controls/TrackballControls.js';
import type { Axis, Mesh, PartModel } from '../../types';
import { accessOf, type Pose, type ToolPose } from '../../partplan';

/** Цвета сцены из переменных темы. */
export interface Palette {
  metal: string;
  edge: string;
  active: string;
  blocked: string;
  tool: string;
  holder: string;
  /** Оси системы баз: X, Y, Z. */
  axes: [string, string, string];
}

/** Цвета текущей темы из CSS-переменных страницы (styles/tokens.css). */
export function readPalette(root: HTMLElement = document.documentElement): Palette {
  const css = getComputedStyle(root);
  const v = (name: string, fallback: string) => css.getPropertyValue(name).trim() || fallback;
  return {
    metal: v('--metal', '#c3c9d1'),
    edge: v('--edge', '#353c45'),
    active: v('--accent-fill', '#0b8fd6'),
    blocked: v('--bad', '#c22525'),
    tool: v('--tool', '#5b6672'),
    holder: v('--holder', '#8a929d'),
    axes: [v('--axis-x', '#c9302c'), v('--axis-y', '#2f8f3a'), v('--axis-z', '#2c62c9')],
  };
}

/** Стандартные виды: направление от центра детали к камере и «верх» камеры. */
export type ViewName = 'iso' | 'top' | 'bottom' | 'front' | 'back' | 'left' | 'right';

/** Как рисовать припуск заготовки (см. PartScene.setPose). */
export type StockLook = 'solid' | 'ghost' | 'blocked';

/** Как показать состояние детали (см. PartScene.setPose). */
export interface PoseLook {
  blocked?: ReadonlySet<string>;
  /** Элементы, выбранные в окне: подсвечиваются акцентом, снятый объём показывается полупрозрачным. */
  highlight?: ReadonlySet<string>;
  stock?: StockLook;
  halted?: boolean;
  offset?: [number, number, number];
}

/** Скорость автоповорота, рад/с. */
const AUTO_ROTATE = 0.25;
/** Исходный вид: направление от центра детали к камере (спереди-справа-сверху, ~30° над горизонтом). */
const HOME_DIR = new THREE.Vector3(0.95, -1.45, 1.05).normalize();
/** Поле вокруг описанной сферы заготовки: меньше 1 — плоская деталь крупнее; в худшем повороте край чуть подходит к рамке. */
const FRAME_MARGIN = 0.92;
const Z_AXIS = new THREE.Vector3(0, 0, 1);
const VIEWS: Record<ViewName, { dir: [number, number, number]; up: [number, number, number] }> = {
  iso: { dir: [HOME_DIR.x, HOME_DIR.y, HOME_DIR.z], up: [0, 0, 1] },
  top: { dir: [0, 0, 1], up: [0, 1, 0] },
  bottom: { dir: [0, 0, -1], up: [0, 1, 0] },
  front: { dir: [0, -1, 0], up: [0, 0, 1] },
  back: { dir: [0, 1, 0], up: [0, 0, 1] },
  left: { dir: [-1, 0, 0], up: [0, 0, 1] },
  right: { dir: [1, 0, 0], up: [0, 0, 1] },
};
/** Запас при выборе элемента щелчком, мм: точка на стенке или дне полости лежит на границе её габарита. */
const PICK_EPS = 0.15;

/** Порог EdgesGeometry, °: ребро рисуется, где нормали соседних граней расходятся больше чем на него. */
const EDGE_ANGLE = 28;

/** Геометрия three.js из сетки сервера: вершины, треугольники и нормали. */
function geometryOf(mesh: Mesh): THREE.BufferGeometry {
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(mesh.positions, 3));
  g.setIndex(mesh.indices);
  g.computeVertexNormals();
  return g;
}

/** Матовый материал тела детали заданного цвета. */
function solidMaterial(color: string): THREE.MeshStandardMaterial {
  // Сдвиг глубины: линии рёбер рисуются поверх граней без мерцания
  return new THREE.MeshStandardMaterial({
    color, roughness: 0.62, metalness: 0.12, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1,
  });
}

/** Тело с рёбрами: рёбра — дочерний объект, поэтому масштабируются вместе с телом. */
function solid(geometry: THREE.BufferGeometry, material: THREE.Material, edges: THREE.LineBasicMaterial): THREE.Mesh {
  const body = new THREE.Mesh(geometry, material);
  body.add(new THREE.LineSegments(new THREE.EdgesGeometry(geometry, EDGE_ANGLE), edges));
  return body;
}

/** Снимаемый объём элемента на сцене: сетка, материал и ось, к дну которой он сжимается. */
interface FeatureBody {
  mesh: THREE.Mesh;
  material: THREE.MeshStandardMaterial;
  axis: Axis;
  /** Координата дна по оси доступа: к ней сжимается снимаемый объём. */
  anchor: number;
}

/** Оси модели по порядку координат. */
const AXIS_KEYS: readonly Axis[] = ['x', 'y', 'z'];

/** Сцена three.js одной детали: строится по PartModel, показывает позу хода обработки и выбор элемента. */
export class PartScene {
  private readonly renderer: THREE.WebGLRenderer;
  private readonly scene = new THREE.Scene();
  private readonly camera: THREE.PerspectiveCamera;
  private readonly controls: TrackballControls;
  private readonly root = new THREE.Group();
  private readonly metal: THREE.MeshStandardMaterial;
  /** Припуск заготовки — свой материал: несрезанный в конце маршрута подсвечивается цветом ошибки. */
  private readonly stock: THREE.MeshStandardMaterial;
  private readonly edges: THREE.LineBasicMaterial;
  private readonly features = new Map<string, FeatureBody>();
  private readonly slabs: THREE.Mesh[] = [];
  private readonly stockOutline: THREE.LineSegments;
  private readonly tool = new THREE.Group();
  private readonly toolBody: THREE.Mesh;
  private readonly holder: THREE.Mesh;
  private readonly toolLength: number;
  private palette: Palette;
  private readonly model: PartModel;
  /** До какого момента автоповорот выключен: пользователь держит или только что отпустил деталь. */
  private userUntil = 0;
  private readonly canvas: HTMLCanvasElement;
  /** Центр габарита детали: вокруг него вращение и к нему возвращает исходный вид. */
  private readonly center: THREE.Vector3;
  /** Углы заготовки относительно центра: по ним подбирается расстояние камеры. */
  private readonly corners: THREE.Vector3[];
  /** Пользователь менял вид: при изменении размера холста вид не сбрасывается. */
  private touched = false;
  private readonly onDoubleClick = () => this.resetView();
  // Холст мог сдвинуться вместе со страницей: трекбол пересчитывает его положение перед каждым жестом
  private readonly onPointerDown = () => this.controls.handleResize();
  private autoRotate = false;
  private lastFrame = 0;
  private readonly partMesh: THREE.Mesh;
  private readonly axisLines: THREE.Line[] = [];
  /** Плоскость выбранной базы (A, B или C): полупрозрачный прямоугольник по габариту детали. */
  private readonly datumPlane: THREE.Mesh;
  private readonly raycaster = new THREE.Raycaster();

  constructor(canvas: HTMLCanvasElement, model: PartModel, palette: Palette) {
    this.model = model;
    this.palette = palette;
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setClearColor(0x000000, 0);

    const { bbox } = model;
    const size = model.blank?.size ?? bbox;
    const center = new THREE.Vector3(bbox.x / 2, bbox.y / 2, bbox.z / 2);
    const radius = 0.5 * Math.hypot(size.x, size.y, size.z);

    this.camera = new THREE.PerspectiveCamera(26, 1, radius / 50, radius * 40);
    this.camera.up.set(0, 0, 1);
    this.center = center.clone();
    // Заготовка стоит вокруг габарита детали (припуск поровну), её центр совпадает с центром детали
    this.corners = [];
    for (const sx of [-1, 1]) for (const sy of [-1, 1]) for (const sz of [-1, 1]) {
      this.corners.push(new THREE.Vector3((sx * size.x) / 2, (sy * size.y) / 2, (sz * size.z) / 2));
    }
    const distance = this.fitDistance();
    this.camera.position.copy(center).addScaledVector(HOME_DIR, distance);
    this.canvas = canvas;
    // Свет закреплён за камерой: при вращении деталь освещена одинаково
    const key = new THREE.DirectionalLight(0xffffff, 2.1);
    key.position.set(-0.6, 1.2, 1.4);
    this.camera.add(key);
    this.scene.add(this.camera);
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x3a332b, 1.15));

    // Трекбол: вращение без ограничений в любую сторону (через верх и низ, видно дно детали),
    // колесо — приближение в пределах, правая кнопка — сдвиг. Исходный вид и пределы задаёт home()
    this.controls = new TrackballControls(this.camera, canvas);
    this.controls.target.copy(center);
    // Спокойное вращение: полный оборот — примерно на ширину области, без рывков на небольшом движении мыши
    this.controls.rotateSpeed = 1.1;
    this.controls.zoomSpeed = 0.5;
    this.controls.panSpeed = 0.6;
    // Без инерции: деталь идёт ровно за мышью и не докручивается после отпускания
    this.controls.staticMoving = true;
    // Клавиши A/S/D трекбола выключены: клавиатура остаётся за экраном (1–4 — вкладки, поля условий)
    this.controls.keys = ['', '', ''];
    this.controls.update();
    // Пока деталь держат и ещё 6 с после — сама не вращается, чтобы не уводить выбранный вид
    this.controls.addEventListener('start', () => { this.userUntil = Infinity; this.touched = true; });
    this.controls.addEventListener('end', () => { this.userUntil = performance.now() + 6000; });
    canvas.addEventListener('dblclick', this.onDoubleClick);
    canvas.addEventListener('pointerdown', this.onPointerDown, { capture: true });

    this.metal = solidMaterial(palette.metal);
    this.stock = solidMaterial(palette.metal);
    this.edges = new THREE.LineBasicMaterial({ color: palette.edge });
    this.partMesh = solid(geometryOf(model.part), this.metal, this.edges);
    this.root.add(this.partMesh);

    // Оси системы баз из её нуля: X, Y, Z цветами темы; длина — доля наибольшего габарита
    const axisLength = Math.max(bbox.x, bbox.y, bbox.z) * 0.32;
    const ends: [number, number, number][] = [[axisLength, 0, 0], [0, axisLength, 0], [0, 0, axisLength]];
    ends.forEach((end, i) => {
      const geometry = new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(0, 0, 0), new THREE.Vector3(...end)]);
      const line = new THREE.Line(geometry, new THREE.LineBasicMaterial({ color: palette.axes[i], depthTest: false }));
      line.renderOrder = 2;
      this.axisLines.push(line);
      this.root.add(line);
    });
    this.datumPlane = new THREE.Mesh(
      new THREE.PlaneGeometry(1, 1),
      new THREE.MeshBasicMaterial({ color: palette.active, transparent: true, opacity: 0.28, side: THREE.DoubleSide, depthWrite: false }),
    );
    this.datumPlane.visible = false;
    this.root.add(this.datumPlane);

    for (const f of model.features) {
      if (!f.mesh) continue;
      const material = solidMaterial(palette.metal);
      const mesh = solid(geometryOf(f.mesh), material, this.edges);
      const { axis, sign } = accessOf(f);
      const i = AXIS_KEYS.indexOf(axis);
      this.features.set(f.fid, { mesh, material, axis, anchor: sign > 0 ? f.bounds.lower[i] : f.bounds.upper[i] });
      this.root.add(mesh);
    }

    // Припуск: верх, низ, ±X, ±Y вокруг габарита детали; размеры задаёт setPose
    const unit = new THREE.BoxGeometry(1, 1, 1);
    for (let i = 0; i < 6; i++) {
      const slab = new THREE.Mesh(unit, this.stock);
      this.slabs.push(slab);
      this.root.add(slab);
    }
    this.stockOutline = new THREE.LineSegments(new THREE.EdgesGeometry(unit), this.edges);
    this.root.add(this.stockOutline);

    // Инструмент вдоль +Y от вершины в нуле; поворачивается по направлению к шпинделю
    this.toolLength = Math.max(16, Math.max(size.x, size.y, size.z) * 0.24);
    const cylinder = new THREE.CylinderGeometry(1, 1, 1, 32);
    this.toolBody = new THREE.Mesh(cylinder, new THREE.MeshStandardMaterial({ color: palette.tool, roughness: 0.35, metalness: 0.6 }));
    this.holder = new THREE.Mesh(cylinder, new THREE.MeshStandardMaterial({ color: palette.holder, roughness: 0.5, metalness: 0.4 }));
    this.tool.add(this.toolBody, this.holder);
    this.tool.visible = false;
    this.root.add(this.tool);

    this.scene.add(this.root);
  }

  /** Автоповорот, пока анимация не идёт; мышью деталь вращается в любой момент и в любую сторону, в том числе во время обработки. */
  setAutoRotate(on: boolean): void {
    this.autoRotate = on && performance.now() > this.userUntil;
  }

  /**
   * Расстояние камеры, при котором заготовка целиком в кадре при любом повороте (вращение без ограничений):
   * вписывается описанная сфера заготовки по меньшему из углов обзора — по высоте или по ширине.
   */
  private fitDistance(): number {
    const radius = Math.max(...this.corners.map((p) => p.length()));
    const halfV = THREE.MathUtils.degToRad(this.camera.fov / 2);
    const halfH = Math.atan(Math.tan(halfV) * this.camera.aspect);
    return (radius * FRAME_MARGIN) / Math.sin(Math.min(halfV, halfH));
  }

  /** Исходный вид: деталь по центру и целиком в кадре при текущем размере холста. */
  private home(): void {
    const distance = this.fitDistance();
    this.camera.up.copy(Z_AXIS);
    this.camera.position.copy(this.center).addScaledVector(HOME_DIR, distance);
    this.controls.target.copy(this.center);
    this.camera.lookAt(this.center);
    this.controls.minDistance = distance * 0.35;
    this.controls.maxDistance = distance * 2.5;
    this.controls.update();
  }

  /** Исходный вид детали: кнопка «Исходный вид» или двойной щелчок по модели. */
  resetView(): void {
    this.touched = false;
    this.userUntil = 0;
    this.home();
  }

  /** Стандартный вид: сверху, спереди, справа… или изометрия; деталь целиком в кадре. */
  setView(name: ViewName): void {
    const view = VIEWS[name];
    const distance = this.fitDistance();
    this.touched = true;
    this.camera.up.set(...view.up);
    this.camera.position.copy(this.center).addScaledVector(new THREE.Vector3(...view.dir).normalize(), distance);
    this.controls.target.copy(this.center);
    this.camera.lookAt(this.center);
    this.controls.update();
  }

  /** Плоскость базы: ось и координата («z», 0) или null — скрыть. */
  setDatum(plane: { axis: Axis; at: number } | null): void {
    this.datumPlane.visible = Boolean(plane);
    if (!plane) return;
    const b = this.model.bbox;
    const pad = 1.12;
    this.datumPlane.rotation.set(0, 0, 0);
    if (plane.axis === 'z') {
      this.datumPlane.scale.set(b.x * pad, b.y * pad, 1);
      this.datumPlane.position.set(b.x / 2, b.y / 2, plane.at);
    } else if (plane.axis === 'x') {
      this.datumPlane.rotation.y = Math.PI / 2;
      this.datumPlane.scale.set(b.z * pad, b.y * pad, 1);
      this.datumPlane.position.set(plane.at, b.y / 2, b.z / 2);
    } else {
      this.datumPlane.rotation.x = Math.PI / 2;
      this.datumPlane.scale.set(b.x * pad, b.z * pad, 1);
      this.datumPlane.position.set(b.x / 2, plane.at, b.z / 2);
    }
  }

  /**
   * Элемент под курсором: clientX/clientY — координаты щелчка в окне. Луч ищет точку на детали;
   * выбран элемент, в габарите полости которого лежит эта точка (из вложенных — наименьший).
   * Луч прошёл сквозь деталь, не задев её (сквозное отверстие) — ближайшая к камере полость на луче.
   */
  pick(clientX: number, clientY: number): string | null {
    const rect = this.canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const point = new THREE.Vector2(((clientX - rect.left) / rect.width) * 2 - 1, -((clientY - rect.top) / rect.height) * 2 + 1);
    this.raycaster.setFromCamera(point, this.camera);
    const hit = this.raycaster.intersectObject(this.partMesh, false)[0]?.point ?? null;
    let best: { fid: string; score: number } | null = null;
    const entry = new THREE.Vector3();
    for (const f of this.model.features) {
      const box = new THREE.Box3(new THREE.Vector3(...f.bounds.lower), new THREE.Vector3(...f.bounds.upper)).expandByScalar(PICK_EPS);
      let score: number;
      if (hit) {
        if (!box.containsPoint(hit)) continue;
        const size = box.getSize(new THREE.Vector3());
        score = size.x * size.y * size.z;
      } else {
        if (!this.raycaster.ray.intersectBox(box, entry)) continue;
        score = entry.distanceTo(this.raycaster.ray.origin);
      }
      if (!best || score < best.score) best = { fid: f.fid, score };
    }
    return best?.fid ?? null;
  }

  /** Новые цвета темы. */
  setPalette(palette: Palette): void {
    this.palette = palette;
    this.axisLines.forEach((line, i) => (line.material as THREE.LineBasicMaterial).color.set(palette.axes[i]));
    (this.datumPlane.material as THREE.MeshBasicMaterial).color.set(palette.active);
    this.metal.color.set(palette.metal);
    this.stock.color.set(palette.metal);
    this.edges.color.set(palette.edge);
    (this.toolBody.material as THREE.MeshStandardMaterial).color.set(palette.tool);
    (this.holder.material as THREE.MeshStandardMaterial).color.set(palette.holder);
  }

  /**
   * Состояние детали и инструмента.
   * blocked — несрезанные элементы (подсветка цветом ошибки); stock — как рисовать припуск: solid — металл,
   * ghost — полупрозрачный (его операция заблокирована, а под ним уже обрабатывают), blocked — то же цветом
   * ошибки; halted — маршрут остановлен на заблокированной операции: вся деталь цветом ошибки;
   * offset — сдвиг всей детали (перемещение между рабочими местами).
   */
  setPose(pose: Pose, tool: ToolPose | null, look: PoseLook = {}): void {
    const { blocked = new Set<string>(), stock = 'solid', halted = false, offset = [0, 0, 0], highlight } = look;
    const active = new Set(highlight ? [...pose.active, ...highlight] : pose.active);
    const accent = new THREE.Color(this.palette.active);
    const danger = new THREE.Color(this.palette.blocked);
    // Остановленный маршрут: металл всей детали подкрашен цветом ошибки
    const base = new THREE.Color(this.palette.metal).lerp(danger, halted ? 0.7 : 0);
    this.metal.color.copy(base);
    for (const [fid, body] of this.features) {
      const p = pose.removed[fid] ?? 0;
      const keep = 1 - p;
      // Элемент уже снят, но операция снова по нему идёт (развёртывание, контроль): объём показывается
      // полупрозрачной подсветкой — видно, какую поверхность обрабатывают
      const ghost = keep <= 0.002 && active.has(fid);
      body.mesh.visible = keep > 0.002 || ghost;
      body.mesh.scale.set(1, 1, 1);
      body.mesh.position.set(0, 0, 0);
      if (!ghost) {
        body.mesh.scale[body.axis] = Math.max(keep, 0.002);
        body.mesh.position[body.axis] = body.anchor * (1 - keep);
      }
      if (body.material.transparent !== ghost) {
        body.material.transparent = ghost;
        body.material.depthWrite = !ghost;
        body.material.needsUpdate = true;
      }
      body.material.opacity = ghost ? 0.55 : 1;
      body.mesh.children.forEach((child) => { child.visible = !ghost; });
      const color = blocked.has(fid) && !halted ? danger : active.has(fid) ? accent : base;
      body.material.color.copy(base).lerp(color, color === base ? 0 : ghost ? 1 : 0.75);
      // Элемент, выбранный в навигаторе или таблице: весь его объём ярко поверх детали (без проверки глубины),
      // чтобы отверстие или карман внутри металла было видно с любого ракурса
      const picked = Boolean(highlight?.has(fid));
      if (body.material.depthTest === picked) {
        body.material.depthTest = !picked;
        body.material.needsUpdate = true;
      }
      body.mesh.renderOrder = picked ? 5 : 0;
      if (picked) {
        body.mesh.visible = true;
        body.mesh.scale.set(1, 1, 1);
        body.mesh.position.set(0, 0, 0);
        if (!body.material.transparent) {
          body.material.transparent = true;
          body.material.depthWrite = false;
          body.material.needsUpdate = true;
        }
        body.material.opacity = 0.7;
        body.material.color.copy(accent);
        body.mesh.children.forEach((child) => { child.visible = false; });
      }
    }
    const see = stock !== 'solid' && !halted;
    if (this.stock.transparent !== see) {
      this.stock.transparent = see;
      this.stock.depthWrite = !see;
      this.stock.needsUpdate = true;
    }
    this.stock.opacity = see ? 0.38 : 1;
    this.stock.color.copy(base).lerp(danger, stock === 'blocked' && !halted ? 0.85 : 0);
    this.placeStock(pose.stock);
    this.placeTool(tool);
    this.root.position.set(...offset);
  }

  private placeStock(stock: Record<Axis, number>): void {
    const b = this.model.bbox;
    const c = [b.x / 2, b.y / 2, b.z / 2];
    const s = [stock.x, stock.y, stock.z];
    const lo = s.map((v, i) => c[i] - v / 2);
    const hi = s.map((v, i) => c[i] + v / 2);
    const bb = [b.x, b.y, b.z];
    // [нижний угол, верхний угол] каждой плиты; вместе плиты занимают «заготовка − габарит детали»
    const boxes: [number[], number[]][] = [
      [[lo[0], lo[1], bb[2]], [hi[0], hi[1], hi[2]]],
      [[lo[0], lo[1], lo[2]], [hi[0], hi[1], 0]],
      [[bb[0], lo[1], 0], [hi[0], hi[1], bb[2]]],
      [[lo[0], lo[1], 0], [0, hi[1], bb[2]]],
      [[0, bb[1], 0], [bb[0], hi[1], bb[2]]],
      [[0, lo[1], 0], [bb[0], 0, bb[2]]],
    ];
    boxes.forEach(([l, h], i) => {
      const slab = this.slabs[i];
      const d = h.map((v, k) => v - l[k]);
      slab.visible = d.every((v) => v > 0.01);
      if (!slab.visible) return;
      slab.scale.set(d[0], d[1], d[2]);
      slab.position.set((l[0] + h[0]) / 2, (l[1] + h[1]) / 2, (l[2] + h[2]) / 2);
    });
    const extra = s.some((v, i) => v - bb[i] > 0.01);
    this.stockOutline.visible = extra;
    this.stockOutline.scale.set(s[0], s[1], s[2]);
    this.stockOutline.position.set(c[0], c[1], c[2]);
  }

  private placeTool(tool: ToolPose | null): void {
    this.tool.visible = Boolean(tool);
    if (!tool) return;
    const r = Math.max(0.6, tool.radius);
    const length = this.toolLength;
    this.toolBody.scale.set(r, length, r);
    this.toolBody.position.set(0, length / 2, 0);
    const hr = Math.max(r * 1.7, 4);
    this.holder.scale.set(hr, length * 0.55, hr);
    this.holder.position.set(0, length + length * 0.275, 0);
    this.tool.position.set(...tool.tip);
    this.tool.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), new THREE.Vector3(...tool.dir).normalize());
  }

  /** Размер холста в CSS-пикселях. */
  resize(width: number, height: number): void {
    if (width < 1 || height < 1) return;
    this.renderer.setSize(width, height, false);
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
    this.controls.handleResize();
    // Пока вид не меняли — подгоняем кадр под новый размер холста
    if (!this.touched) this.home();
    // Смена размера очищает холст, а наблюдатель размера срабатывает после кадра отрисовки:
    // без рисования здесь модель пропадает на всё время, пока тянут рамку панели
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
  }

  render(): void {
    const now = performance.now();
    const dt = this.lastFrame ? Math.min(0.1, (now - this.lastFrame) / 1000) : 0;
    this.lastFrame = now;
    if (this.autoRotate && dt) {
      // Поворот камеры вокруг вертикали детали (ось Z) через центр; «верх» камеры поворачивается вместе с ней
      const z = new THREE.Vector3(0, 0, 1);
      const angle = AUTO_ROTATE * dt;
      const offset = this.camera.position.clone().sub(this.controls.target).applyAxisAngle(z, angle);
      this.camera.position.copy(this.controls.target).add(offset);
      this.camera.up.applyAxisAngle(z, angle);
    }
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
  }

  dispose(): void {
    this.canvas.removeEventListener('dblclick', this.onDoubleClick);
    this.canvas.removeEventListener('pointerdown', this.onPointerDown, { capture: true });
    this.controls.dispose();
    this.scene.traverse((object) => {
      if (object instanceof THREE.Mesh || object instanceof THREE.LineSegments) {
        object.geometry.dispose();
        const materials = Array.isArray(object.material) ? object.material : [object.material];
        materials.forEach((m: THREE.Material) => m.dispose());
      }
    });
    this.renderer.dispose();
  }
}

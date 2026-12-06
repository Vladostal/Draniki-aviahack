// Панель «Детали» (левая панель, рядом с «Навигатором») — как список файлов проекта в редакторе: все детали, между
// которыми можно переключаться, и очередь заказа. Заказ цеха — архив с несколькими деталями: детали проверяются и
// считаются на сервере по очереди, здесь видно состояние каждой. Щелчок по детали открывает её последний расчёт
// (или модель, если её ещё не считали). Строка поиска сверху отбирает детали по обозначению; стрелки листают строки.
// data-testid: parts-panel, parts-find, part-row-<комплект|заказ:номер>, order-<id>, order-stop-<id>, order-resume-<id>.

import { useMemo, useState, type KeyboardEvent } from 'react';
import { kitOfRun, STATUS_RU } from '../format';
import { Icon, type IconName } from '../icons';
import type { Kit, Order, OrderPart, OrderPartState, RunListItem } from '../types';
import { vars } from './kit';

/** Комплекты по алфавиту, числа в названии — как числа (NP-2 раньше NP-10); при равном номере выданный раньше своего. */
const sortKits = (kits: readonly Kit[]): Kit[] => [...kits].sort((a, b) => (
  (a.part ?? a.label).localeCompare(b.part ?? b.label, 'ru', { numeric: true }) || Number(Boolean(a.uploaded)) - Number(Boolean(b.uploaded)) || a.id.localeCompare(b.id)
));

/** Свойства панели «Детали»: комплекты, прогоны, заказы и действия выбора. */
export interface PartsPanelProps {
  kits: Kit[];
  /** Выбранный комплект и открытый прогон: их строка отмечена. */
  kitId: string;
  runId: string | null;
  runs: RunListItem[];
  orders: Order[];
  onKit: (id: string) => void;
  onRun: (id: string) => void;
  onStop: (orderId: string) => void;
  onResume: (orderId: string) => void;
  /** «Рассчитать все» у заказа: все его детали заново; undefined — кнопки нет. */
  onRunOrder?: (orderId: string) => void;
  /** «Рассчитать все» у комплектов: одним заказом, детали по очереди; undefined — кнопки нет. */
  onRunKits?: (kitIds: string[]) => void;
  /** Открыть окно загрузки (детали или архив заказа); undefined — загрузка недоступна. */
  onUpload?: () => void;
  /** Идёт расчёт: загрузка недоступна (загруженная деталь не встала бы в расчёт). */
  uploadDisabled?: boolean;
  /** Удалить свою загруженную деталь, заказ целиком или деталь заказа; undefined — удаление недоступно. */
  onDeleteKit?: (kit: Kit) => void;
  onDeleteOrder?: (order: Order) => void;
  onDeletePart?: (order: Order, index: number) => void;
  /** Дополнить непринятую деталь заказа недостающими файлами (окно PartFix). */
  onFixPart?: (order: Order, index: number) => void;
}

type Tone = 'ok' | 'warn' | 'bad' | 'off';

/** Состояние детали заказа словами; значок и оттенок. */
const PART_STATE: Record<OrderPartState, readonly [text: string, tone: Tone, icon: IconName | 'spin']> = {
  checking: ['проверка', 'off', 'spin'],
  queued: ['в очереди', 'off', 'clock'],
  running: ['считается', 'off', 'spin'],
  done: ['готово', 'ok', 'okc'],
  failed: ['сбой расчёта', 'bad', 'ban'],
  rejected: ['не принята', 'bad', 'ban'],
  stopped: ['остановлена', 'warn', 'alert'],
};

/** Детали заказа, расчёт которых закончился (успешно или нет), и сколько их всего в очереди. */
export function orderProgress(order: Order): { finished: number; total: number } {
  const queued = order.parts.filter((p) => p.state !== 'rejected');
  return { finished: queued.filter((p) => p.state === 'done' || p.state === 'failed').length, total: queued.length };
}

/** Состояние посчитанной детали: статус её прогона (заблокирован, частично), иначе «готово». */
function runState(run: RunListItem | undefined): readonly [string, Tone, IconName] {
  const [text, tone] = (run?.status && STATUS_RU[run.status]) || ['готово', 'ok'];
  const mark: Tone = tone === 'bad' ? 'bad' : tone === 'warn' ? 'warn' : 'ok';
  return [mark === 'ok' ? 'готово' : text, mark, mark === 'ok' ? 'okc' : mark === 'warn' ? 'alert' : 'ban'];
}

/** Панель «Детали»: детали заказов и отдельные комплекты с состоянием расчёта. */
export function PartsPanel({
  kits, kitId, runId, runs, orders, onKit, onRun, onStop, onResume, onRunOrder, onRunKits, onUpload, uploadDisabled = false, onDeleteKit, onDeleteOrder, onDeletePart, onFixPart,
}: PartsPanelProps) {
  const [query, setQuery] = useState('');
  const [closed, setClosed] = useState<ReadonlySet<string>>(() => new Set());
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const matches = (text: string) => words.every((w) => text.toLowerCase().includes(w));
  const toggle = (group: string) => setClosed((prev) => {
    const next = new Set(prev);
    if (next.has(group)) next.delete(group); else next.add(group);
    return next;
  });
  // Поиск раскрывает все группы: найденное не должно прятаться в свёрнутой
  const opened = (group: string) => words.length > 0 || !closed.has(group);

  // Комплекты заказов показаны в своих заказах; в «Комплектах» — выданные и загруженные по одному
  const inOrders = useMemo(() => new Set(orders.flatMap((o) => o.parts.map((p) => p.kit).filter(Boolean))), [orders]);
  const single = useMemo(() => sortKits(kits.filter((k) => !inOrders.has(k.id))), [kits, inOrders]);
  const latestRun = (kit: Kit) => {
    const own = runs.filter((r) => kitOfRun({ kit: r.kit ?? null }, [kit]));
    return own.find((r) => !r.base) ?? own[0];
  };

  // Кнопки группы («Рассчитать все», «Остановить», удаление) — отдельной строкой под заголовком:
  // в узкой панели название заказа остаётся целиком
  const head = (group: string, label: string, meta: string, icon: IconName, tools?: React.ReactNode) => (
    <div className="plist-group" key={`head-${group}`}>
      <button type="button" className="tree-row head" aria-expanded={opened(group)} data-testid={group} onClick={() => toggle(group)} style={vars({ '--lvl': 0 })} title={label}>
        <Icon name="chevron" className="caret" />
        <Icon name={icon} className="k-doc" />
        <span className="lbl">{label}</span>
        <span className="meta">{meta}</span>
      </button>
      {tools && <div className="plist-tools">{tools}</div>}
    </div>
  );

  /** Крестик удаления справа от строки; строка и крестик — соседние кнопки (кнопка в кнопке недопустима). */
  const withDelete = (row: React.ReactNode, label: string, testId: string, onDelete?: () => void) => (
    onDelete ? (
      <div className="plist-item">
        {row}
        <button type="button" className="btn flat ibtn plist-del" aria-label={`Удалить ${label}`} title={`Удалить ${label}`} data-testid={testId} onClick={onDelete}>
          <Icon name="close" />
        </button>
      </div>
    ) : row
  );

  const mark = (icon: IconName | 'spin', tone: Tone) => (icon === 'spin' ? <i className="spin" /> : <Icon name={icon} className={tone === 'off' ? undefined : tone} />);

  const orderRow = (order: Order, part: OrderPart, index: number) => {
    const run = part.run_id ? runs.find((r) => r.id === part.run_id) : undefined;
    const [text, tone, icon] = part.state === 'done' ? runState(run) : PART_STATE[part.state];
    const selected = (part.run_id !== null && part.run_id === runId) || (part.kit !== null && part.kit === kitId && !runId);
    // Непринятая деталь (не хватает файлов) открывает окно «Дополнить деталь»: что уже есть и что догрузить
    const rejected = part.state === 'rejected' && !part.kit && !part.run_id;
    const fix = !rejected ? undefined : onFixPart ? () => onFixPart(order, index) : onUpload;
    const open = () => { if (part.run_id) onRun(part.run_id); else if (part.kit) onKit(part.kit); else fix?.(); };
    // Деталь в очереди или в расчёте не удаляется: сначала остановить заказ
    const removable = onDeletePart && !['checking', 'queued', 'running'].includes(part.state);
    return (
      <div key={`${order.id}:${index}`}>
        {withDelete(<button
          type="button" className={`tree-row${tone === 'bad' ? ' bad' : ''}`} aria-selected={selected} disabled={!part.kit && !part.run_id && !fix}
          data-testid={`part-row-${order.id}:${index}`} data-state={part.state} style={vars({ '--lvl': 1 })} onClick={open}
          title={fix ? `${part.error ?? 'Деталь не принята'}. Щёлкните, чтобы догрузить недостающие файлы` : part.error ?? undefined}
        >
          {mark(icon, tone)}
          <span className="lbl">{part.part}</span>
          <span className={`meta ${tone === 'off' ? '' : tone}`}>{text}</span>
        </button>, `деталь ${part.part} из заказа`, `part-del-${order.id}:${index}`, removable ? () => onDeletePart(order, index) : undefined)}
        {part.error && (part.state === 'rejected' || part.state === 'failed') && (
          <p className="plist-error">
            {part.error}
            {fix && <> <button type="button" className="link" data-testid={`part-fix-${order.id}:${index}`} onClick={fix}>Догрузить</button></>}
          </p>
        )}
      </div>
    );
  };

  const kitRow = (kit: Kit) => {
    const run = latestRun(kit);
    const [text, tone, icon] = run ? runState(run) : (['не считалась', 'off', 'box'] as const);
    const row = (
      <button
        key={kit.id} type="button" className="tree-row" aria-selected={kit.id === kitId} data-testid={`part-row-${kit.id}`}
        style={vars({ '--lvl': 1 })} onClick={() => onKit(kit.id)} title={kit.uploaded ? 'Загружена через «Свой комплект»' : undefined}
      >
        {mark(icon, tone)}
        <span className="lbl">{kit.part ?? kit.label}{kit.uploaded && <span className="dim"> свой</span>}</span>
        <span className={`meta ${tone === 'off' ? '' : tone}`}>{text}</span>
      </button>
    );
    // Удаляются только свои загруженные детали: выданные из data/ остаются всегда
    return kit.uploaded && onDeleteKit
      ? <div key={kit.id}>{withDelete(row, `деталь ${kit.part ?? kit.label}`, `kit-del-${kit.id}`, () => onDeleteKit(kit))}</div>
      : row;
  };

  // Стрелки листают строки, как в списке файлов; из поля поиска «вниз» — на первую строку
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const rows = [...e.currentTarget.querySelectorAll<HTMLElement>('.tree-row:not(:disabled)')];
    const at = rows.indexOf(document.activeElement as HTMLElement);
    const next = e.key === 'ArrowDown' ? rows[at + 1] : at > 0 ? rows[at - 1] : e.currentTarget.querySelector<HTMLElement>('input');
    if (!next) return;
    e.preventDefault();
    next.focus();
  };

  const groups = orders.map((order) => ({ order, parts: order.parts.map((part, index) => ({ part, index })).filter(({ part }) => matches(part.part)) }));
  const found = single.filter((k) => matches(k.part ?? k.label));
  const nothing = words.length > 0 && !found.length && groups.every((g) => !g.parts.length);

  return (
    <div className="plist" data-testid="parts-panel" onKeyDown={onKeyDown}>
      <div className="plist-find">
        <input
          className="field" type="search" value={query} placeholder="Найти деталь" aria-label="Найти деталь" data-testid="parts-find"
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.closest('.plist')?.querySelector<HTMLElement>('.tree-row:not(.head):not(:disabled)')?.click(); }}
        />
        {onUpload && (
          <button type="button" className="btn ibtn" data-testid="parts-upload" disabled={uploadDisabled} onClick={onUpload} aria-label="Загрузить деталь или архив заказа" title="Загрузить деталь или архив заказа (.zip с несколькими деталями)">
            <Icon name="upload" />
          </button>
        )}
      </div>
      <div className="tree" role="tree" aria-label="Детали">
        {groups.map(({ order, parts }) => {
          if (words.length && !parts.length) return null;
          const { finished, total } = orderProgress(order);
          const canResume = order.state !== 'running' && order.parts.some((p) => (p.state === 'stopped' || p.state === 'failed') && p.kit);
          const tools = order.state === 'running'
            ? <button type="button" className="btn flat" data-testid={`order-stop-${order.id}`} onClick={() => onStop(order.id)} title="Идущий расчёт досчитается, остальные детали не запустятся">Остановить</button>
            : (
              <>
                {canResume && <button type="button" className="btn flat" data-testid={`order-resume-${order.id}`} onClick={() => onResume(order.id)} title="Посчитать остановленные и упавшие детали">Досчитать</button>}
                {onRunOrder && order.parts.some((p) => p.kit) && (
                  <button type="button" className="btn flat" data-testid={`order-run-${order.id}`} disabled={uploadDisabled} onClick={() => onRunOrder(order.id)} title="Рассчитать все детали заказа заново, по очереди">
                    <Icon name="play" />Рассчитать все
                  </button>
                )}
                {onDeleteOrder && (
                  <button type="button" className="btn flat ibtn plist-del" data-testid={`order-del-${order.id}`} onClick={() => onDeleteOrder(order)} aria-label={`Удалить заказ ${order.name}`} title={`Удалить заказ «${order.name}» и его детали`}>
                    <Icon name="close" />
                  </button>
                )}
              </>
            );
          return (
            <div key={order.id}>
              {head(`order-${order.id}`, order.name, `${finished} из ${total}`, 'folder', tools)}
              {opened(`order-${order.id}`) && parts.map(({ part, index }) => orderRow(order, part, index))}
              {opened(`order-${order.id}`) && !words.length && order.skipped.length > 0 && (
                <details className="plist-skipped">
                  <summary>Не вошло в заказ: {order.skipped.length}</summary>
                  {order.skipped.map((line) => <p key={line}>{line}</p>)}
                </details>
              )}
            </div>
          );
        })}
        {found.length > 0 && head('kits', 'Комплекты', String(found.length), 'box', onRunKits && (
          <button
            type="button" className="btn flat" data-testid="kits-run-all" disabled={uploadDisabled}
            onClick={() => onRunKits(found.map((k) => k.id))}
            title={words.length ? 'Рассчитать найденные детали одним заказом, по очереди' : 'Рассчитать все детали одним заказом, по очереди'}
          >
            <Icon name="play" />Рассчитать все
          </button>
        ))}
        {opened('kits') && found.map(kitRow)}
        {nothing && <p className="empty">Деталей с таким обозначением нет.</p>}
        {!kits.length && !orders.length && <p className="empty">Деталей нет.</p>}
      </div>
    </div>
  );
}

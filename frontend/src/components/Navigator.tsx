// Навигатор: одно дерево на всё окно — деталь (базы, элементы STEP), техпроцесс (операции → переходы),
// станки и документы. Щелчок выбирает объект: его показывают «Свойства», связанное подсвечивается в таблицах и на модели.
// Переходы есть только здесь (отдельной таблицы переходов нет): инструмент, режим и источники чисел перехода — в «Свойствах».
// Операция раскрывается сама, когда выбрана она или её переход (выбор мог прийти из таблицы, поиска по коду или с 3D).

import { useEffect, useState, type ReactNode } from 'react';
import { dimsText, kindRu } from '../eng';
import { cardDocs, docLabel, levelRu, num, sortDocs } from '../format';
import { Icon, featureIcon, type IconName } from '../icons';
import { sameSel, type Sel } from '../selection';
import { useWorkspace } from './ctx';
import { useReveal, vars } from './kit';

/** Строка дерева навигатора: уровень, объект выбора, подписи и состояние. */
interface RowProps {
  level: number;
  to: Sel | null;
  label: ReactNode;
  code?: string;
  meta?: ReactNode;
  /** Ключ раскрываемого узла; undefined — лист. */
  node?: string;
  head?: boolean;
  related?: boolean;
  bad?: boolean;
  title?: string;
  /** Значок вида объекта и его цвет: геометрия, техпроцесс, станки, документы. */
  icon?: IconName;
  tone?: 'k-geo' | 'k-proc' | 'k-mach' | 'k-doc';
  /** Действие вместо выбора объекта (например, открыть вкладку «Вибрации»). */
  onPick?: () => void;
}

/** Дерево навигатора: деталь, техпроцесс, станки и документы открытого прогона. */
export function Navigator() {
  const { run, eng, sel, focus, select, openView } = useWorkspace();
  const [open, setOpen] = useState<ReadonlySet<string>>(() => new Set(['part', 'features', 'process', 'machines']));
  const ref = useReveal<HTMLDivElement>(JSON.stringify(sel));

  // Выбранная операция (или операция выбранного перехода) раскрыта
  const openOp = sel.t === 'op' ? sel.id : sel.t === 'tr' ? sel.op : null;
  useEffect(() => {
    if (!openOp) return;
    setOpen((prev) => (prev.has(`op:${openOp}`) && prev.has('process') ? prev : new Set([...prev, 'process', `op:${openOp}`])));
  }, [openOp]);
  useEffect(() => {
    if (sel.t === 'feature') setOpen((prev) => (prev.has('features') ? prev : new Set([...prev, 'part', 'features'])));
  }, [sel.t]);

  const toggle = (node: string) => setOpen((prev) => {
    const next = new Set(prev);
    if (next.has(node)) next.delete(node); else next.add(node);
    return next;
  });

  const row = ({ level, to, label, code, meta, node, head, related, bad, title, icon, tone, onPick }: RowProps) => {
    const selected = to !== null && sameSel(to, sel);
    const expanded = node ? open.has(node) : undefined;
    const className = `tree-row${head ? ' head' : ''}${related && !selected ? ' rel' : ''}${bad ? ' bad' : ''}`;
    return (
      <button
        key={node ?? (to ? JSON.stringify(to) : String(label))} type="button" role="treeitem" className={className}
        aria-selected={selected} aria-expanded={expanded} aria-level={level + 1} style={vars({ '--lvl': level })}
        title={title ?? (typeof label === 'string' ? [code, label].filter(Boolean).join(' ') : undefined)}
        onClick={() => { onPick?.(); if (to) select(to); if (node && (!to || selected || !expanded)) toggle(node); }}
      >
        <Icon name="chevron" className={`caret${node ? '' : ' none'}`} />
        {icon && <Icon name={bad ? 'ban' : icon} className={bad ? 'bad' : tone} />}
        {code && <span className="c">{code}</span>}
        <span className="lbl">{label}</span>
        {meta != null && <span className="meta">{meta}</span>}
      </button>
    );
  };

  const part = eng?.order?.part_id ?? run?.part ?? null;
  const geometry = eng?.geometry ?? null;
  const ops = eng?.ops ?? [];
  const summaryOps = !eng ? run?.route?.ops ?? [] : [];
  const machines = eng?.machines ?? [];
  const summaryMachines = !eng ? run?.machines ?? [] : [];
  // Документы: МК, ОК, ОК ТК, сводки и вопросы — разделы одного файла, комплекта ТД (HTML); КЭ — отдельные PDF.
  // В дереве комплект — один документ с разделами внутри, операционные карты собраны в свою группу.
  const docs = run ? sortDocs(cardDocs(run)) : [];
  const kitFile = run?.docs.find((d) => /\.html?$/i.test(d.name)) ?? null;
  const separate = docs.filter((d) => /\.pdf$/i.test(d.name));
  const sections = docs.filter((d) => !separate.includes(d));
  const isOk = (d: (typeof docs)[number]) => /^ОК-\d/.test(d.card_id ?? '');
  const okCards = sections.filter(isOk);
  const firstOk = sections.findIndex(isOk);
  const riskOf = (id: string) => run?.forecast?.machines.find((m) => m.machine_id === id) ?? null;

  if (!run) return <p className="empty">Прогона нет. Выберите комплект и нажмите «Рассчитать».</p>;

  return (
    <div className="tree" role="tree" aria-label="Навигатор" ref={ref} data-testid="navigator">
      {row({ level: 0, to: { t: 'part' }, label: `Деталь ${part ?? ''}`.trim(), node: 'part', head: true, icon: 'box', tone: 'k-geo', meta: eng?.order?.material ?? undefined })}
      {open.has('part') && geometry && (
        <>
          {row({ level: 1, to: null, label: 'Базы', node: 'datums', icon: 'datum', tone: 'k-geo' })}
          {open.has('datums') && (['A', 'B', 'C'] as const).map((id) => geometry.datum?.[id] && row({
            level: 2, to: { t: 'datum', id }, code: id, label: geometry.datum[id], icon: 'datum', tone: 'k-geo',
          }))}
          {row({ level: 1, to: null, label: 'Элементы', node: 'features', meta: geometry.features.length, icon: 'pocket', tone: 'k-geo' })}
          {open.has('features') && geometry.features.map((f) => row({
            level: 2, to: { t: 'feature', id: f.fid }, code: f.fid, label: `${kindRu(f.kind)} ${dimsText(f)}`, icon: featureIcon(f.kind), tone: 'k-geo',
            meta: f.element_id ?? undefined, related: focus.fids.has(f.fid),
            bad: geometry.unmatched_features.includes(f.fid),
          }))}
        </>
      )}

      {row({
        level: 0, to: null, label: 'Техпроцесс', node: 'process', head: true, icon: 'route', tone: 'k-proc',
        meta: run.route?.total_planned_minutes != null ? `${num(run.route.total_planned_minutes, 1)} мин` : undefined,
      })}
      {open.has('process') && ops.map((op) => [
        row({
          level: 1, to: { t: 'op', id: op.seq }, code: op.seq, label: op.name, node: op.transitions.length ? `op:${op.seq}` : undefined, icon: 'op', tone: 'k-proc',
          meta: op.machine_id ?? undefined, related: focus.seqs.has(op.seq), bad: op.status === 'blocked',
          title: op.op_code ? `${op.op_code} ${op.name}` : op.name,
        }),
        open.has(`op:${op.seq}`) && op.transitions.map((tr) => row({
          level: 2, to: { t: 'tr', op: op.seq, id: tr.tr_no }, code: String(Number(tr.tr_no) || tr.tr_no), label: tr.text, icon: 'tr', tone: 'k-proc',
          meta: tr.tool_id ?? undefined, title: tr.text,
        })),
      ])}
      {open.has('process') && summaryOps.map((op) => row({
        level: 1, to: { t: 'op', id: op.seq }, code: op.seq, label: op.name, meta: op.machine_id ?? undefined, bad: op.status === 'blocked', icon: 'op', tone: 'k-proc',
      }))}

      {row({ level: 0, to: null, label: 'Станки', node: 'machines', head: true, icon: 'machine', tone: 'k-mach' })}
      {open.has('machines') && machines.map((m) => {
        const risk = riskOf(m.id);
        return row({
          level: 1, to: { t: 'machine', id: m.id }, code: m.id, label: m.model ?? m.equipment_type ?? '', icon: 'machine', tone: 'k-mach',
          meta: !m.available ? 'выключен' : risk?.level && risk.level !== 'low' ? levelRu(risk.level) : undefined,
          related: focus.machines.has(m.id), bad: !m.available || risk?.level === 'high',
        });
      })}
      {open.has('machines') && summaryMachines.map((m) => row({
        level: 1, to: { t: 'machine', id: m.id }, code: m.id, label: m.model ?? '', meta: m.available ? undefined : 'выключен', bad: !m.available, icon: 'machine', tone: 'k-mach',
      }))}

      {row({
        level: 0, to: null, label: 'Вибрации шпинделя', head: true, icon: 'activity', tone: 'k-mach', onPick: () => openView('vibro'),
        title: 'Записи осциллографа data/vibro: виброскорость, СКЗ, пики, пик-фактор; открыть вкладку «Вибрации»',
      })}

      {row({ level: 0, to: null, label: 'Документы', node: 'docs', head: true, meta: (kitFile ? 1 : 0) + separate.length || undefined, icon: 'folder', tone: 'k-doc' })}
      {open.has('docs') && kitFile && row({
        level: 1, to: { t: 'doc', url: kitFile.url }, label: 'Комплект ТД', node: 'docs:kit', icon: 'file', tone: 'k-doc',
        meta: '.docx', title: `Один файл Комплект_ТД.docx (${sections.length} разделов): МК, ОК, ОК ТК, сводки и вопросы технологу. Скачать: «Свойства» → «Скачать Комплект_ТД.docx»`,
      })}
      {open.has('docs') && open.has('docs:kit') && sections.map((d, i) => {
        const section = (level: number) => row({ level, to: { t: 'doc', url: d.url }, label: docLabel(d), title: `Раздел комплекта ТД (исходная карта ${d.name})`, icon: 'file', tone: 'k-doc' });
        if (!isOk(d)) return section(2);
        // Операционные карты — одной группой на месте первой из них
        if (i !== firstOk) return open.has('docs:ok') ? section(3) : null;
        return [
          row({ level: 2, to: null, label: 'Операционные карты', node: 'docs:ok', meta: okCards.length, icon: 'folder', tone: 'k-doc' }),
          open.has('docs:ok') && section(3),
        ];
      })}
      {open.has('docs') && separate.map((d) => row({ level: 1, to: { t: 'doc', url: d.url }, label: docLabel(d), title: `Отдельный файл ${d.name}`, icon: 'file', tone: 'k-doc' }))}
      {open.has('docs') && !kitFile && sections.map((d) => row({ level: 1, to: { t: 'doc', url: d.url }, label: docLabel(d), title: `Файл ${d.name}`, icon: 'file', tone: 'k-doc' }))}
    </div>
  );
}

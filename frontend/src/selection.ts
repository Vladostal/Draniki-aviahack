// Выбранный объект окна и то, что с ним связано.
// В окне всегда выбран один объект (деталь, элемент, операция, переход, станок, требование…).
// Его показывает панель «Свойства», а связанные с ним строки подсвечиваются во всех таблицах,
// в навигаторе и на 3D-модели: элемент ↔ требования ↔ операции ↔ станок.

import type { Engineering } from './types';

/** Выбранный объект. id операции — номер позиции маршрута (seq). */
export type Sel =
  | { t: 'part' }
  | { t: 'datum'; id: string }
  | { t: 'feature'; id: string }
  | { t: 'op'; id: string }
  | { t: 'tr'; op: string; id: string }
  | { t: 'machine'; id: string }
  | { t: 'req'; id: string }
  | { t: 'feas'; op: string; machine: string }
  | { t: 'tool'; id: string }
  | { t: 'rule'; id: string }
  /** Документ прогона; anchor — карта внутри HTML-комплекта («ОК-040»). */
  | { t: 'doc'; url: string; anchor?: string };

/** Связанное с выбранным объектом: что подсветить в других панелях. */
export interface Focus {
  fids: ReadonlySet<string>;
  seqs: ReadonlySet<string>;
  reqs: ReadonlySet<string>;
  machines: ReadonlySet<string>;
  tools: ReadonlySet<string>;
}

/** Выбор по умолчанию — деталь целиком. */
export const PART: Sel = { t: 'part' };

/** Ключ объекта строкой: для сравнения и адреса. */
export function selKey(sel: Sel): string {
  switch (sel.t) {
    case 'part': return 'part';
    case 'tr': return `tr:${sel.op}:${sel.id}`;
    case 'feas': return `feas:${sel.op}:${sel.machine}`;
    case 'doc': return `doc:${sel.url}`;
    default: return `${sel.t}:${sel.id}`;
  }
}

/** Один и тот же объект окна. */
export const sameSel = (a: Sel, b: Sel): boolean => selKey(a) === selKey(b);

/** Объект есть в данных прогона: после смены прогона выбор исчезнувшего объекта сбрасывается на деталь. */
export function selExists(sel: Sel, eng: Engineering): boolean {
  const op = (seq: string) => eng.ops.find((o) => o.seq === seq);
  switch (sel.t) {
    case 'part': case 'doc': return true;
    case 'datum': return Boolean(eng.geometry?.datum?.[sel.id as 'A' | 'B' | 'C']);
    case 'feature': return Boolean(eng.geometry?.features.some((f) => f.fid === sel.id));
    case 'op': return Boolean(op(sel.id));
    case 'tr': return Boolean(op(sel.op)?.transitions.some((tr) => tr.tr_no === sel.id));
    case 'machine': return eng.machines.some((m) => m.id === sel.id);
    case 'req': return eng.requirements.some((r) => r.requirement_id === sel.id);
    case 'feas': return eng.feasibility.some((c) => c.seq === sel.op && c.machine_id === sel.machine);
    case 'tool': return eng.tooling.some((t) => t.id === sel.id);
    case 'rule': return eng.rules.some((r) => r.rule_id === sel.id);
  }
}

const EMPTY: Focus = { fids: new Set(), seqs: new Set(), reqs: new Set(), machines: new Set(), tools: new Set() };

/** Что связано с выбранным объектом по данным прогона. */
export function focusOf(sel: Sel, eng: Engineering | null): Focus {
  if (!eng) return EMPTY;
  const fids = new Set<string>();
  const seqs = new Set<string>();
  const reqs = new Set<string>();
  const machines = new Set<string>();
  const tools = new Set<string>();
  const features = eng.geometry?.features ?? [];

  const addOp = (seq: string, whole = true) => {
    const op = eng.ops.find((o) => o.seq === seq);
    if (!op) return;
    seqs.add(op.seq);
    if (op.machine_id) machines.add(op.machine_id);
    if (!whole) return;
    op.features.forEach((f) => fids.add(f));
    op.requirement_ids.forEach((r) => reqs.add(r));
    for (const tr of op.transitions) {
      if (tr.tool_id) tools.add(tr.tool_id);
      if (tr.holder_id) tools.add(tr.holder_id);
      tr.fixture_ids.forEach((f) => tools.add(f));
    }
  };

  switch (sel.t) {
    case 'part':
      break;
    case 'datum': {
      // Требования, заданные от этой базы, и сама строка базы в A02
      for (const r of eng.requirements) if (r.element_id === sel.id || r.bases.includes(sel.id)) reqs.add(r.requirement_id);
      break;
    }
    case 'feature': {
      const f = features.find((x) => x.fid === sel.id);
      if (!f) break;
      fids.add(f.fid);
      f.requirement_ids.forEach((r) => reqs.add(r));
      f.ops.forEach((s) => addOp(s, false));
      break;
    }
    case 'op':
      addOp(sel.id);
      break;
    case 'tr': {
      addOp(sel.op, false);
      const op = eng.ops.find((o) => o.seq === sel.op);
      const tr = op?.transitions.find((x) => x.tr_no === sel.id);
      op?.features.forEach((f) => fids.add(f));
      if (tr) {
        if (tr.tool_id) tools.add(tr.tool_id);
        if (tr.holder_id) tools.add(tr.holder_id);
        tr.fixture_ids.forEach((f) => tools.add(f));
        tr.requirement_refs.forEach((r) => reqs.add(r));
      }
      break;
    }
    case 'machine':
      machines.add(sel.id);
      for (const op of eng.ops) if (op.machine_id === sel.id) seqs.add(op.seq);
      break;
    case 'req': {
      const r = eng.requirements.find((x) => x.requirement_id === sel.id);
      if (!r) break;
      reqs.add(r.requirement_id);
      if (r.fid) fids.add(r.fid);
      r.ops.forEach((s) => addOp(s, false));
      break;
    }
    case 'feas': {
      addOp(sel.op, false);
      machines.clear();
      machines.add(sel.machine);
      const cell = eng.feasibility.find((c) => c.seq === sel.op && c.machine_id === sel.machine);
      cell?.checks.forEach((c) => c.fids.forEach((f) => fids.add(f)));
      break;
    }
    case 'tool': {
      tools.add(sel.id);
      for (const op of eng.ops) {
        if (op.transitions.some((tr) => tr.tool_id === sel.id || tr.holder_id === sel.id || tr.fixture_ids.includes(sel.id))) seqs.add(op.seq);
      }
      break;
    }
    case 'rule': {
      const rule = eng.rules.find((x) => x.rule_id === sel.id);
      rule?.ops.forEach((s) => seqs.add(s));
      break;
    }
    case 'doc':
      break;
  }
  return { fids, seqs, reqs, machines, tools };
}

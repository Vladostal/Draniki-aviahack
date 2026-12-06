// Вкладка «Маршрут»: операции по порядку со станком, установом, нормами времени и риском станка.
// Строка выбирает операцию; строки, связанные с выбранным элементом, требованием или станком, подсвечены.

import { cardSel, machineRisk, setupText } from '../../eng';
import { DASH, OP_STATUS_RU, labeled, num, risk } from '../../format';
import { useWorkspace } from '../ctx';
import { Level, Mark, Ref, Refs, Val, rowState, useReveal, vars } from '../kit';

/** Вкладка «Маршрут»: операции по порядку. */
export function RouteTab() {
  const { run, eng, sel, focus, select } = useWorkspace();
  const ref = useReveal<HTMLDivElement>(JSON.stringify(sel));
  if (!eng) return <p className="empty">Маршрут появится после расчёта.</p>;
  const selected = sel.t === 'op' ? sel.id : sel.t === 'tr' ? sel.op : null;
  const total = eng.ops.reduce((sum, op) => sum + (op.status === 'blocked' ? 0 : op.t_batch ?? 0), 0);
  // Полоса под временем операции — её доля от самой длинной операции маршрута
  const longest = Math.max(0, ...eng.ops.map((op) => op.t_batch ?? 0));
  return (
    <div ref={ref} className="sub-body" data-testid="route-tab">
      <table className="grid">
        <thead>
          <tr>
            <th className="fit">№</th><th className="main">Операция</th><th className="fit extra">Код</th><th className="fit extra">Карта</th><th className="fit">Станок</th><th className="fit extra">Установ</th>
            <th className="mid extra2">Элементы</th><th className="n fit extra">Тпз, мин</th><th className="n fit extra">Тшт, мин</th><th className="n fit">Т парт., мин</th>
            <th className="n fit">Риск, 24 ч</th><th className="fit">Статус</th>
          </tr>
        </thead>
        <tbody>
          {eng.ops.map((op) => {
            const [status, tone] = labeled(OP_STATUS_RU, op.status);
            const forecast = machineRisk(run, op.machine_id);
            const card = cardSel(run, op.card_id);
            const state = rowState(selected === op.seq, focus.seqs.has(op.seq));
            return (
              <tr
                key={op.seq} {...state} className={`${state.className}${op.status === 'blocked' ? ' blocked' : ''}`}
                data-testid={`op-row-${op.seq}`} onClick={() => select({ t: 'op', id: op.seq })}
              >
                <td className="c fit">{op.seq}</td>
                <td title={op.name}>{op.name}</td>
                <td className="c fit extra">{op.op_code ?? DASH}</td>
                <td className="fit extra">{card ? <Ref to={card} title="Открыть карту в окне">{op.card_id}</Ref> : <span className="c">{op.card_id ?? DASH}</span>}</td>
                <td className="fit">{op.machine_id ? <Ref to={{ t: 'machine', id: op.machine_id }}>{op.machine_id}</Ref> : <span className="bad">нет</span>}</td>
                <td className="c fit extra">{setupText(op.setup_id)}</td>
                <td className="extra2"><Refs ids={op.features} to={(id) => ({ t: 'feature', id })} /></td>
                <td className="n fit extra"><Val q={op.t_pz} /></td>
                <td className="n fit extra"><Val q={op.t_sht} /></td>
                <td className="n fit bar" style={vars({ '--p': longest ? `${Math.round(((op.t_batch ?? 0) / longest) * 100)}%` : '0%' })}>{num(op.t_batch, 1)}</td>
                <td className="n fit">{forecast ? <><Level level={forecast.level} text={false} />{risk(forecast.risk)}</> : DASH}</td>
                <td className="fit"><Mark tone={tone === 'ok' || tone === 'warn' ? tone : 'bad'}>{status}</Mark></td>
              </tr>
            );
          })}
        </tbody>
        <tfoot>
          <tr>
            <td /><td>Итого на партию {eng.order?.batch_size ?? run?.route?.batch_size ?? DASH} шт</td>
            {/* По ячейке на столбец: при скрытых столбцах итог остаётся под «Т парт.» */}
            <td className="extra" /><td className="extra" /><td /><td className="extra" /><td className="extra2" /><td className="extra" /><td className="extra" />
            <td className="n fit"><b>{num(total, 1)}</b></td><td /><td />
          </tr>
        </tfoot>
      </table>
    </div>
  );
}

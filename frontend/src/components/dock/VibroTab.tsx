// Вкладка «Вибрации» (центральная область, рядом с «Моделью»): записи осциллографа DiSco из data/vibro и их расчёт по заданию эксперта (05.12.2026):
// виброскорость из виброускорения, сигналы СКЗ и пиковых значений виброскорости по окнам, пик-фактор, зона.
// Исходный сигнал не показывается — только производные (просьба эксперта). Расчёт — на сервере
// (cncplan/vibro/analysis.py); источник каждого параметра — строкой под графиками.

import { useEffect, useRef, useState, type DragEvent } from 'react';
import type { Api } from '../../api';
import { DASH, num } from '../../format';
import type { VibroChannel, VibroMode, VibroRecord, VibroResult } from '../../types';
import { Icon } from '../../icons';
import { toUpload } from '../../uploadkit';
import { Mark, rowState } from '../kit';
import './VibroTab.css';

/** Зона по СКЗ виброскорости → цвет отметки: A, B — работа без ограничений, C — внимание, D: опасно. */
const ZONE_TONE: Record<string, 'ok' | 'warn' | 'bad'> = { A: 'ok', B: 'ok', C: 'warn', D: 'bad' };
const ZONE_TEXT: Record<string, string> = {
  A: 'новый станок', B: 'работа без ограничений', C: 'длительная работа недопустима', D: 'опасно',
};

const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Ось канала коротко — для таблицы итогов (полностью — в подписи графика). */
const AXIS_SHORT: Record<string, string> = { 'вдоль оси шпинделя': 'осевой', радиально: 'радиальный' };

/** Записи по папкам data/vibro: корень — первым, дальше папки по алфавиту. */
function byFolder(records: VibroRecord[]): [string, VibroRecord[]][] {
  const groups = new Map<string, VibroRecord[]>();
  for (const r of records) groups.set(r.folder, [...(groups.get(r.folder) ?? []), r]);
  return [...groups.entries()].sort(([a], [b]) => (a === '' ? -1 : b === '' ? 1 : a.localeCompare(b)));
}

/** Пик-фактор по записи, от которого выбросы считаем резкими ударами (у ровной синусоиды — 1,4). */
const CREST_SHOCK = 6;

/** Вывод по каналу одной строкой: зона, есть ли удары и когда пик-фактор подскакивал; ненадёжный — почему. */
export function verdict(c: VibroChannel): { tone: 'ok' | 'warn' | 'bad' | 'off'; text: string } {
  const name = `Канал ${c.name} (${AXIS_SHORT[c.axis] ?? c.axis})`;
  if (!c.reliable) return { tone: 'off', text: `${name}: числам не доверять, ${c.notes[0] ?? 'сигнал непригоден'}.` };
  const zone = `зона ${c.zone}, ${ZONE_TEXT[c.zone] ?? ''} (СКЗ ${num(c.vel_rms_mm_s, 2)} мм/с)`;
  const crest = c.series.crest;
  const sorted = [...crest].sort((a, b) => a - b);
  const median = sorted.length ? sorted[Math.floor(sorted.length / 2)] : 0;
  const top = crest.length ? Math.max(...crest) : 0;
  const at = c.series.t[crest.indexOf(top)];
  const shocks = (c.crest ?? 0) >= CREST_SHOCK
    ? `есть резкие удары: пик-фактор ${num(c.crest, 1)}`
    : 'резких ударов нет';
  const burst = median > 0 && top > 1.5 * median ? `; всплеск пик-фактора до ${num(top, 1)} около ${num(at, 1)} с` : '';
  return { tone: ZONE_TONE[c.zone] ?? 'off', text: `${name}: ${zone}; ${shocks}${burst}.` };
}

/** Режим словами: обороты, зубья, диаметр, подача; частоты вращения и зубцовая. */
export function modeText(mode: VibroMode): string {
  const parts = [
    mode.rpm !== undefined && `${num(mode.rpm, 0)} об/мин`,
    mode.teeth !== undefined && `z = ${mode.teeth}`,
    mode.diameter_mm !== undefined && `Ø${num(mode.diameter_mm, 0)} мм`,
    mode.feed_mm_min !== undefined && `подача ${num(mode.feed_mm_min, 0)} мм/мин`,
    mode.depth_mm !== undefined && `глубина ${num(mode.depth_mm, 1)} мм`,
  ].filter(Boolean);
  const freq = [
    mode.rotation_hz !== undefined && `вращение ${num(mode.rotation_hz, 2)} Гц`,
    mode.tooth_hz !== undefined && `зубцовая ${num(mode.tooth_hz, 2)} Гц`,
  ].filter(Boolean);
  if (!parts.length) return 'режим не указан';
  return `${parts.join(', ')}${freq.length ? `; ${freq.join(', ')}` : ''}${mode.source ? ` (${mode.source})` : ''}`;
}

/** «Круглый» шаг делений оси: 1, 2 или 5 × 10^k, чтобы делений было около target. */
export function niceStep(range: number, target = 5): number {
  if (!(range > 0)) return 1;
  const raw = range / target;
  const power = 10 ** Math.floor(Math.log10(raw));
  const unit = raw / power;
  return (unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 5 ? 5 : 10) * power;
}

const W = 640;
const H = 150;
const PAD = { l: 40, r: 12, t: 10, b: 22 };

/** Линия графика: значения по окнам, подпись и класс цвета. */
interface Line { values: number[]; label: string; className: string }

/** График во времени: линии по окнам, деления осей, горизонтальные границы зон (если попадают в диапазон). */
function Trend({ t, lines, duration, bounds = [], label, testId }: {
  t: number[]; lines: Line[]; duration: number; bounds?: { value: number; text: string }[]; label: string; testId: string;
}) {
  const top = Math.max(...lines.flatMap((l) => l.values), ...bounds.map((b) => b.value * 0.6), 1e-6) * 1.12;
  const x = (v: number) => PAD.l + (v / (duration || 1)) * (W - PAD.l - PAD.r);
  const y = (v: number) => H - PAD.b - (v / top) * (H - PAD.t - PAD.b);
  // Границы в диапазоне; подпись — только если до соседней подписанной хватает места (иначе налезут друг на друга)
  const shown = bounds.filter((b) => b.value <= top).sort((a, b) => b.value - a.value);
  let lastLabel = -Infinity;
  const labeled = new Set(shown.filter((b) => {
    const ok = y(b.value) - lastLabel >= 13;
    if (ok) lastLabel = y(b.value);
    return ok;
  }).map((b) => b.text));
  const yStep = niceStep(top, 4);
  const xStep = niceStep(duration, 7);
  const yTicks = Array.from({ length: Math.floor(top / yStep) + 1 }, (_, i) => i * yStep);
  const xTicks = Array.from({ length: Math.floor(duration / xStep) + 1 }, (_, i) => i * xStep);
  const digits = yStep < 1 ? 1 : 0;
  return (
    <svg className="vib-chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} data-testid={testId}>
      {yTicks.map((v) => (
        <g key={`y${v}`}>
          <line className="grid-l" x1={PAD.l} x2={W - PAD.r} y1={y(v)} y2={y(v)} />
          <text className="tick" x={PAD.l - 5} y={y(v) + 4} textAnchor="end">{num(v, digits)}</text>
        </g>
      ))}
      {xTicks.map((v) => (
        <text key={`x${v}`} className="tick" x={x(v)} y={H - 6} textAnchor="middle">{num(v, xStep < 1 ? 1 : 0)}</text>
      ))}
      <text className="tick" x={W - PAD.r} y={H - 6} textAnchor="end">с</text>
      {shown.map((b) => (
        <g key={b.text}>
          <line className="zone-l" x1={PAD.l} x2={W - PAD.r} y1={y(b.value)} y2={y(b.value)} />
          {labeled.has(b.text) && <text className="zone-t" x={W - PAD.r - 2} y={y(b.value) - 3} textAnchor="end">{b.text}</text>}
        </g>
      ))}
      {lines.map((l) => (
        <polyline key={l.label} className={l.className} fill="none"
          points={l.values.map((v, i) => `${x(t[i]).toFixed(1)},${y(v).toFixed(1)}`).join(' ')} />
      ))}
    </svg>
  );
}

/** Графики канала: СКЗ и пик виброскорости с границами зон; пик-фактор. */
function ChannelCharts({ channel, result }: { channel: VibroChannel; result: VibroResult }) {
  const { t, rms, peak, crest } = channel.series;
  const [ab, bc, cd] = result.method.zones_mm_s;
  const bounds = [
    { value: ab, text: `граница A/B ${num(ab, 1)}` },
    { value: bc, text: `граница B/C ${num(bc, 1)}` },
    { value: cd, text: `граница C/D ${num(cd, 1)}` },
  ];
  return (
    <div className={`vib-row${channel.reliable ? '' : ' unreliable'}`} data-testid={`vibro-charts-${channel.name}`}>
      <div className="vib-cell">
        <div className="vib-cap">
          <span title="Каждая точка: окно 0,5 с; пунктир: границы зон по СКЗ"><b>Канал {channel.name}</b> ({channel.axis}): виброскорость, мм/с</span>
          <span className="key rms">СКЗ</span><span className="key peak">пик</span>
        </div>
        <Trend
          t={t} duration={result.duration_s} bounds={bounds} testId={`vibro-rms-${channel.name}`}
          label={`Канал ${channel.name}: СКЗ и пик виброскорости по окнам ${num(result.method.window_s, 1)} с`}
          lines={[{ values: peak, label: 'пик', className: 'peak' }, { values: rms, label: 'СКЗ', className: 'rms' }]}
        />
      </div>
      <div className="vib-cell">
        <div className="vib-cap"><span title={`Скачок вверх при ровном СКЗ: удар или врезание; от ${CREST_SHOCK}: резкие удары`}><b>Канал {channel.name}</b>: пик-фактор = пик / СКЗ</span></div>
        <Trend
          t={t} duration={result.duration_s} testId={`vibro-crest-${channel.name}`}
          label={`Канал ${channel.name}: пик-фактор по окнам`}
          lines={[{ values: crest, label: 'пик-фактор', className: 'crest' }]}
        />
      </div>
      {!channel.reliable && <p className="vib-note bad">Канал {channel.name} ненадёжен: {channel.notes.join('; ')}.</p>}
    </div>
  );
}

/** Вкладка «Вибрации»: список записей, итоги каналов и графики по окнам. */
export function VibroTab({ api }: { api: Api }) {
  const [records, setRecords] = useState<VibroRecord[] | null>(null);
  const [listError, setListError] = useState('');
  const [selected, setSelected] = useState<string | null>(null);
  const [result, setResult] = useState<VibroResult | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState('');
  const [over, setOver] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  /** Загружает файлы .dat по одному; после — обновлённый список и последняя загруженная запись выбрана. */
  const upload = async (files: FileList | File[]) => {
    const list = [...files];
    if (!list.length) return;
    setUploading(true);
    setUploadError('');
    const errors: string[] = [];
    let last: VibroRecord | null = null;
    for (const file of list) {
      try {
        last = await api.uploadVibro(await toUpload(file));
      } catch (e) {
        errors.push(errorText(e));
      }
    }
    try {
      setRecords(await api.getVibroRecords());
    } catch (e) {
      errors.push(errorText(e));
    }
    if (last) setSelected(last.id);
    setUploadError(errors.join('; '));
    setUploading(false);
  };
  const onDrop = (e: DragEvent<HTMLElement>) => {
    e.preventDefault();
    setOver(false);
    if (e.dataTransfer.files.length) void upload(e.dataTransfer.files);
  };
  const uploadButton = (
    <>
      <button type="button" className="btn" data-testid="vibro-upload" disabled={uploading}
        title="Загрузить запись осциллографа DiSco (.dat): файл можно и перетащить на список"
        onClick={() => inputRef.current?.click()}>
        <Icon name="upload" />{uploading ? 'Загрузка…' : 'Загрузить .dat'}
      </button>
      <input ref={inputRef} type="file" accept=".dat" multiple hidden data-testid="vibro-upload-input"
        onChange={(e) => { if (e.target.files) void upload(e.target.files); e.target.value = ''; }} />
    </>
  );

  useEffect(() => {
    let alive = true;
    api.getVibroRecords().then((list) => {
      if (!alive) return;
      setRecords(list);
      setSelected((current) => current ?? list.find((r) => !r.error)?.id ?? null);
    }, (e) => { if (alive) setListError(errorText(e)); });
    return () => { alive = false; };
  }, [api]);

  useEffect(() => {
    if (!selected) return;
    let alive = true;
    setLoading(true);
    setError('');
    api.getVibro(selected).then((r) => { if (alive) setResult(r); }, (e) => {
      if (alive) { setResult(null); setError(errorText(e)); }
    }).finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [api, selected]);

  if (listError) return <p className="empty bad">Записи вибраций не прочитаны: {listError}</p>;
  if (!records) return <p className="empty">Загрузка записей…</p>;
  if (!records.length) {
    return (
      <div className="empty vib-none" onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={onDrop}>
        <p>Записей нет: загрузите файлы .dat осциллографа DiSco или положите их в папку data/vibro.</p>
        {uploadButton}
        {uploadError && <p className="bad" role="alert">{uploadError}</p>}
      </div>
    );
  }
  const record = records.find((r) => r.id === selected) ?? null;
  const shown = result && record && result.name === record.name ? result : null;

  return (
    <div className="cols vibro-cols" data-testid="vibro-tab">
      <section className={over ? 'vib-drop over' : 'vib-drop'}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={onDrop}>
        <div className="sub-head"><span className="vib-title" title="Записи осциллографа">Записи</span><span className="grow" />{uploadButton}</div>
        {uploadError && <p className="vib-upload-error bad" role="alert" data-testid="vibro-upload-error">{uploadError}</p>}
        <div className="sub-body">
          <table className="grid" data-testid="vibro-records">
            <thead>
              <tr><th>Файл</th><th className="n fit">fs, кГц</th><th className="n fit">Длит., с</th></tr>
            </thead>
            <tbody>
              {byFolder(records).map(([folder, list]) => [
                <tr key={`g-${folder}`} className="vib-group"><td colSpan={3}>{folder || 'data/vibro'}</td></tr>,
                ...list.map((r) => (
                  <tr key={r.id} {...rowState(r.id === selected, false)}
                    data-testid={`vibro-record-${r.id}`} onClick={() => setSelected(r.id)}
                    title={`${r.folder ? `${r.folder}/` : ''}${r.name}\n${modeText(r.mode)}`}>
                    <td className="vib-name">{r.name}</td>
                    <td className="n fit">{r.fs_hz ? num(r.fs_hz / 1000, 1) : DASH}</td>
                    <td className="n fit">{r.error ? <Mark tone="bad">ошибка</Mark> : r.duration_s ? num(r.duration_s, 1) : DASH}</td>
                  </tr>
                )),
              ])}
            </tbody>
          </table>
        </div>
      </section>
      <section>
        <div className="sub-head">
          {record
            ? <><b className="vib-title" title={record.name}>{record.name}</b><span className="grow" /><span className="dim vib-mode" title={modeText(record.mode)}>{modeText(record.mode)}</span></>
            : 'Запись не выбрана'}
        </div>
        <div className="sub-body vib-body" data-testid="vibro-result">
          {loading && !shown && <p className="empty">Расчёт записи: виброскорость, СКЗ и пики по окнам…</p>}
          {error && <p className="empty bad">Запись не рассчитана: {error}</p>}
          {shown && (
            <>
              <div className="vib-verdict" data-testid="vibro-verdict">
                {shown.channels.map((c) => {
                  const v = verdict(c);
                  return <p key={c.name}><Mark tone={v.tone}>{v.text}</Mark></p>;
                })}
              </div>
              <table className="grid vib-summary" data-testid="vibro-summary">
                <thead>
                  <tr>
                    <th className="fit" title="A: вдоль оси шпинделя, B: радиально">Канал, ось</th>
                    <th className="n fit vib-extra" title="Среднеквадратичное виброускорение по записи">a СКЗ, м/с²</th>
                    <th className="n fit" title="Среднеквадратичная виброскорость, главный показатель по ГОСТ Р 72040.1-2025">v СКЗ, мм/с</th>
                    <th className="n fit vib-extra" title="Наибольший по модулю выброс виброскорости за запись">v пик, мм/с</th>
                    <th className="n fit" title={`Пик / СКЗ: около 1,4: ровные колебания, от ${CREST_SHOCK}: резкие удары (дефект подшипника, врезание)`}>Пик-фактор</th>
                    <th title="По СКЗ виброскорости: A: новый станок, B: без ограничений, C: длительная работа недопустима, D: опасно">Зона по СКЗ v</th>
                    <th title="Ненадёжна: сигнал похож на шум разряда или на отметчик оборотов, а не на вибрацию">Оценка канала</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.channels.map((c) => (
                    <tr key={c.name} data-testid={`vibro-channel-${c.name}`} className={c.reliable ? '' : 'dim'}>
                      {/* Канал и его ось — в одной ячейке: таблица уже, оценка канала помещается */}
                      <td className="wrap vib-axis"><span className="c">{c.name}</span> {AXIS_SHORT[c.axis] ?? c.axis}</td>
                      <td className="n fit vib-extra">{num(c.acc_rms_m_s2, 2)}</td>
                      <td className="n fit"><b>{num(c.vel_rms_mm_s, 2)}</b></td>
                      <td className="n fit vib-extra">{num(c.vel_peak_mm_s, 2)}</td>
                      <td className="n fit"><b>{num(c.crest, 2)}</b></td>
                      <td className="wrap vib-zone">{c.reliable ? <Mark tone={ZONE_TONE[c.zone] ?? 'off'}>{c.zone}: {ZONE_TEXT[c.zone] ?? ''}</Mark> : DASH}</td>
                      {/* Причина ненадёжности длинная: она стоит под оценкой и переносится, а не обрезается */}
                      <td className="wrap vib-rate" title={c.notes.join('\n') || undefined}>
                        {c.reliable
                          ? <Mark tone="ok">надёжна</Mark>
                          : <><Mark tone="bad">ненадёжна:</Mark>{' '}<span className="bad vib-why">{c.notes[0]?.split(':')[0]}</span></>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {shown.channels.map((c) => <ChannelCharts key={c.name} channel={c} result={shown} />)}
              {/* Формулы и источники чисел свёрнуты: под графиками одна строка, по щелчку — четыре коротких пункта.
                  Источник обрезан до ссылки на пункт (текст после двоеточия повторяет сказанное в пункте) */}
              <details className="vib-how" data-testid="vibro-sources">
                <summary>Как посчитано: формулы и источники</summary>
                <ul>
                  <li>Ускорение: a = (U − Ū) / Ba; {shown.method.sources.sensitivity}.</li>
                  <li>
                    Виброскорость: интегрирование a в полосе {num(shown.method.band_hz[0], 0)}…{num(shown.method.band_hz[1], 0)} Гц;
                    {' '}{shown.method.sources.band.split(':')[0]}.
                  </li>
                  <li>
                    СКЗ и пик: окно {num(shown.method.window_s, 1)} с, шаг {num(shown.method.step_s, 1)} с;
                    {' '}{shown.method.sources.crest.split(':')[0]}.
                  </li>
                  <li>Зоны: {shown.method.sources.zones}; при резании зона только ориентир.</li>
                </ul>
              </details>
            </>
          )}
        </div>
      </section>
    </div>
  );
}

// Прогноз отказов: карточки станков — крупно уровень риска, ниже оценка A6 и главные факторы с единицами.
// Выключенный в расчёте станок помечен словом; метрики модели — одной понятной оператору фразой (без пилюль).
// Строка над карточками — отдельными фактами, подпись фактора «вибрация, максимум за 24 ч» — двумя строками без запятой.
// Источник: clay: index.html 84–89; app.js renderForecast (577–609).

import { Fragment, type ReactNode } from 'react';
import type { ForecastFactor, ForecastMachine, ForecastSummary, Machine, RiskLevel } from '../types';
import { cap, factorValue, levelRu, moment, num, showKey } from '../format';
import { Facts, Risk, cssVars } from './ui';
import './Forecast.css';

export interface ForecastProps {
  /** Прогноз прогона; App не показывает блок, если станков нет. */
  forecast: ForecastSummary;
  /** Станки A05_01 прогона: выключенный (available=false) помечается на карточке. */
  machines?: readonly Machine[];
}

/** Фактор со знаком вклада; feature — ключ признака A6, если сервер его передаёт. */
type Factor = ForecastFactor & { feature?: string | null };

/** Главное слово карточки: уровень риска, отказ, нехватка данных или выключенный станок. Цвет — по классу карточки. */
function levelWord(m: ForecastMachine, failure: boolean, off: boolean): string {
  if (off) return 'Выключен';
  if (failure) return 'В отказе';
  if (m.status === 'insufficient_data') return 'Мало данных';
  const lv: RiskLevel = m.level || 'unknown';
  if (lv === 'unknown') return 'Нет оценки';
  const word = levelRu(lv);
  return `${word.charAt(0).toUpperCase()}${word.slice(1)} риск`;
}

/**
 * Подпись признака A6 по-русски: коды состояний A08 (RUN, IDLE) — словами; короткое последнее слово («ч», «ТО») не отрывается.
 * Части через запятую («вибрация, максимум за 24 ч») — отдельными строками: «Вибрация» и «максимум за 24 ч».
 */
function factorLabel(f: Factor): ReactNode {
  const text = (f.label_ru ?? '').replace(/\bRUN\b/, 'работы').replace(/\bIDLE\b/, 'простоя').replace(/ (\S{1,3})$/, '\u00a0$1');
  const parts = text.split(/,\s+/);
  return parts.map((part, i) => <Fragment key={i}>{i > 0 && <br />}{i === 0 ? cap(part) : part}</Fragment>);
}

/**
 * Значение признака с единицами A08: доля — в процентах, вибрация — мм/с (vibration_rms_mm_s),
 * нагрузка — % (spindle_load_pct), температура — °C (spindle_temp_c), часы — ч.
 * Ключ признака (feature) приоритетнее; без него единицы определяются по русской подписи A6 (features.RU).
 */
function factorText(f: Factor): string {
  const v = f.value;
  if (typeof v !== 'number') return factorValue(v);
  const key = f.feature || '';
  const label = f.label_ru || '';
  const has = (prefix: string, word: string) => key.startsWith(prefix) || label.startsWith(word);
  if (/slope|ratio|delta/.test(key) || /наклон|к медиане|изменение/.test(label)) return factorValue(v);
  if (has('share_', 'доля')) return `${num(v * 100, 0)} %`;
  if (has('vib', 'вибрация')) return `${num(v, 2)} мм/с`;
  if (has('load', 'нагрузка')) return `${num(v, 0)} %`;
  if (has('temp', 'температура')) return `${num(v, 1)} °C`;
  if (has('hours_', 'часов') || has('d_hours', 'прирост наработки')) return `${num(v, 0)} ч`;
  return factorValue(v);
}

/** Метрика модели для оператора: «На проверке модель заранее отметила высоким риском 4 из 4 отказов». */
function metricsText(forecast: ForecastSummary): string {
  const recall = /^(\d+)\s*\/\s*(\d+)$/.exec(forecast.metrics?.event_recall_high ?? '');
  if (!recall) return '';
  return `На проверке модель заранее отметила высоким риском ${recall[1]} из ${recall[2]} отказов`;
}

export function Forecast({ forecast, machines: runMachines = [] }: ForecastProps) {
  const machines = forecast.machines || [];
  const offIds = new Set(runMachines.filter((m) => m.available === false).map((m) => m.id));
  // Факторы, повышающие риск (вклад > 0), — не больше трёх; снижающие риск не рисуются
  const factorsOf = (m: ForecastMachine): Factor[] => (m.top_factors || []).filter((f) => (f.contribution ?? 0) > 0).slice(0, 3);
  // Длина полоски фактора — доля от самого сильного положительного вклада среди всех станков
  const maxC = Math.max(...machines.flatMap((m) => factorsOf(m).map((f) => f.contribution ?? 0)), 1e-9);
  // Конец горизонта общий у всех станков — в строке над карточками, иначе — на карточке станка
  const ends = new Set(machines.map((m) => m.horizon_end));
  const commonEnd = ends.size === 1 ? machines[0]?.horizon_end ?? null : null;
  return (
    <>
      <div className="block-head">
        <h2>Прогноз отказов</h2>
        {/* Пометка синтетических данных (правило 7): по-русски и исходным словом */}
        <Facts
          className="block-line" id="forecast-line"
          items={[
            'Риск отказа за 24 ч',
            commonEnd ? `С ${moment(forecast.as_of)} до ${moment(commonEnd)}` : `От ${moment(forecast.as_of)}`,
            forecast.data_type && (forecast.data_type === 'SYNTHETIC'
              ? <>Синтетические данные <b className="fc-data">SYNTHETIC</b></>
              : <>Данные <b className="fc-data">{forecast.data_type}</b></>),
          ]}
        />
      </div>
      <div className="forecast" id="forecast" data-testid="forecast" key={showKey(forecast)}>
        {machines.map((m, i) => {
          const failure = m.in_failure_at_as_of || m.status === 'in_failure';
          const off = offIds.has(m.machine_id);
          const lv = m.level || 'unknown';
          const factors = off ? [] : factorsOf(m);
          return (
            <div
              key={m.machine_id} className={`fc lv-${lv} ${failure ? 'failure' : ''} ${m.status === 'insufficient_data' ? 'nodata' : ''} ${off ? 'off' : ''}`}
              style={cssVars({ '--i': i })} data-testid={`forecast-${m.machine_id}`}
            >
              <p className="fc-id">{m.machine_id}</p>
              <p className="fc-risk">{levelWord(m, failure, off)}</p>
              {off
                ? <p className="fc-sub">Не участвует в расчёте</p>
                : (
                  <Facts
                    className="fc-sub"
                    items={[
                      m.risk != null && <>Риск <Risk value={m.risk} /></>,
                      !commonEnd && m.horizon_end && `До ${moment(m.horizon_end)}`,
                    ]}
                  />
                )}
              {factors.map((f, j) => (
                <div className="factor" key={j}>
                  <div className="factor-row"><span>{factorLabel(f)}</span><b>{factorText(f)}</b></div>
                  <div className="factor-track">
                    <div
                      className="factor-fill"
                      style={cssVars({ '--w': `${(((f.contribution ?? 0) / maxC) * 100).toFixed(1)}%`, '--i': j })}
                    />
                  </div>
                </div>
              ))}
            </div>
          );
        })}
      </div>
      {metricsText(forecast) && <p className="model-metrics" id="model-metrics">{metricsText(forecast)}</p>}
    </>
  );
}

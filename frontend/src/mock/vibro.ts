// SYNTHETIC: запись вибраций для режима образцов (?mock) и тестов вкладки «Вибрации». Сигнал — синус ускорения
// 53,3 Гц с ударом на 4-й секунде; числа посчитаны так же, как на сервере (cncplan/vibro/analysis.py), но не из файла.

import type { VibroRecord, VibroResult } from '../types';

/** SYNTHETIC: запись в списке вкладки «Вибрации». */
export const MOCK_VIBRO_RECORD: VibroRecord = {
  id: 'mock00000001',
  name: 'SYNTHETIC_фреза_40мм_4_зуба_обороты_800.dat',
  folder: '',
  size_bytes: 703_250,
  mode: { rpm: 800, teeth: 4, diameter_mm: 40, rotation_hz: 13.33, tooth_hz: 53.33, source: 'имя файла' },
  fs_hz: 11111.111,
  samples: 86_000,
  channels: ['A'],
  duration_s: 7.74,
};

/** SYNTHETIC: расчёт записи MOCK_VIBRO_RECORD — сигналы по окнам и итог канала. */
export function mockVibro(): VibroResult {
  const t: number[] = [];
  const rms: number[] = [];
  const peak: number[] = [];
  const crest: number[] = [];
  for (let i = 0; i < 70; i += 1) {
    const time = 0.35 + i * 0.1;
    const level = 2.1 + 0.15 * Math.sin(i / 6);
    const hit = time > 3.75 && time < 4.25;
    const p = level * (hit ? 4.2 : Math.SQRT2 * 1.1);
    t.push(Number(time.toFixed(2)));
    rms.push(Number(level.toFixed(3)));
    peak.push(Number(p.toFixed(3)));
    crest.push(Number((p / level).toFixed(3)));
  }
  return {
    name: MOCK_VIBRO_RECORD.name,
    fs_hz: 11111.111,
    samples: 86_000,
    duration_s: 7.74,
    mode: MOCK_VIBRO_RECORD.mode,
    method: {
      sensitivity_mv_per_ms2: 3.9,
      band_hz: [10, 5000],
      window_s: 0.5,
      step_s: 0.1,
      edge_s: 0.1,
      zones_mm_s: [1.1, 2.8, 7.1],
      sources: {
        sensitivity: 'KD13 с кабелем, Ba = 3,9 мВ/(м/с²), слайд 4 задания',
        band: 'ГОСТ Р 72040.1-2025, п. 6.1: СКЗ скорости в полосе 10 Гц…5 кГц',
        crest: 'ГОСТ Р 72040.1-2025, А.2.3: пик-фактор: пик на интервале / СКЗ',
        zones: 'слайд 6 задания: 1,1 / 2,8 / 7,1 мм/с (пример по ГОСТ Р 72040.1-2025)',
      },
    },
    channels: [{
      name: 'A', axis: 'вдоль оси шпинделя', reliable: true, notes: [],
      acc_rms_m_s2: 2.359, vel_rms_mm_s: 2.127, vel_peak_mm_s: 8.82, crest: 4.147, zone: 'B',
      series: { t, rms, peak, crest },
    }],
  };
}

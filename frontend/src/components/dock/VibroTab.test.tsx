// Вкладка «Вибрации»: список записей, итоги по каналам, графики СКЗ и пика с границами зон и пик-фактора,
// источники; ненадёжный канал помечен; без записей — подсказка, куда положить файлы. Данные — SYNTHETIC (mock/vibro.ts).

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Api } from '../../api';
import { MOCK_VIBRO_RECORD, mockVibro } from '../../mock/vibro';
import type { VibroRecord } from '../../types';
import { VibroTab, modeText, niceStep, verdict } from './VibroTab';

function apiWith(records: VibroRecord[], result = mockVibro()) {
  return { getVibroRecords: vi.fn().mockResolvedValue(records), getVibro: vi.fn().mockResolvedValue(result) } as unknown as Api;
}

describe('VibroTab', () => {
  afterEach(cleanup);

  it('первая запись выбрана сама: итоги канала, графики СКЗ/пика и пик-фактора, источники', async () => {
    const api = apiWith([MOCK_VIBRO_RECORD]);
    render(<VibroTab api={api} />);
    await waitFor(() => expect(screen.getByTestId('vibro-channel-A')).toBeTruthy());
    expect(api.getVibro).toHaveBeenCalledWith(MOCK_VIBRO_RECORD.id);
    const row = screen.getByTestId('vibro-channel-A').textContent ?? '';
    expect(row).toContain('2,13');
    expect(row).toContain('4,15');
    expect(row).toContain('B: работа без ограничений');
    expect(screen.getByTestId('vibro-rms-A').querySelectorAll('polyline')).toHaveLength(2);
    expect(screen.getByTestId('vibro-rms-A').textContent).toContain('граница A/B 1,1');
    expect(screen.getByTestId('vibro-crest-A').querySelectorAll('polyline')).toHaveLength(1);
    const sources = screen.getByTestId('vibro-sources').textContent ?? '';
    expect(sources).toContain('ГОСТ Р 72040.1-2025, п. 6.1');
    expect(sources).toContain('слайд 4 задания');
  });

  it('ненадёжный канал: зона не ставится, причина словами', async () => {
    const result = mockVibro();
    result.channels[0] = { ...result.channels[0], reliable: false, notes: ['всего 16 уровней квантования: сигнал на уровне шума'] };
    render(<VibroTab api={apiWith([MOCK_VIBRO_RECORD], result)} />);
    await waitFor(() => expect(screen.getByTestId('vibro-channel-A')).toBeTruthy());
    expect(screen.getByTestId('vibro-channel-A').textContent).toContain('ненадёжна: всего 16 уровней квантования');
    expect(screen.getByTestId('vibro-charts-A').textContent).toContain('Канал A ненадёжен');
  });

  it('щелчок по другой записи пересчитывает её', async () => {
    const second = { ...MOCK_VIBRO_RECORD, id: 'mock00000002', name: 'второй.dat', mode: {} };
    const api = apiWith([MOCK_VIBRO_RECORD, second]);
    render(<VibroTab api={api} />);
    await waitFor(() => expect(api.getVibro).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByTestId('vibro-record-mock00000002'));
    await waitFor(() => expect(api.getVibro).toHaveBeenLastCalledWith('mock00000002'));
  });

  it('записей нет — подсказка, куда положить файлы', async () => {
    render(<VibroTab api={apiWith([])} />);
    await waitFor(() => expect(screen.getByText(/положите их в папку data\/vibro/)).toBeTruthy());
  });

  it('режим словами и шаг делений осей', () => {
    expect(modeText(MOCK_VIBRO_RECORD.mode)).toBe('800 об/мин, z = 4, Ø40 мм; вращение 13,33 Гц, зубцовая 53,33 Гц (имя файла)');
    expect(modeText({})).toBe('режим не указан');
    expect(niceStep(7.74, 7)).toBe(2);
    expect(niceStep(0.9, 4)).toBe(0.5);
    expect(niceStep(230, 4)).toBe(100);
  });

  it('вывод словами: зона, удары и всплеск пик-фактора; ненадёжный канал — не доверять', () => {
    const channel = mockVibro().channels[0];
    const text = verdict(channel).text;
    expect(text).toContain('Канал A (осевой): зона B');
    expect(text).toContain('резких ударов нет');
    expect(text).toMatch(/всплеск пик-фактора до 4,2 около (3|4),\d с/);
    expect(verdict({ ...channel, crest: 8.2 }).text).toContain('есть резкие удары: пик-фактор 8,2');
    const bad = verdict({ ...channel, reliable: false, notes: ['всего 16 уровней квантования: шум'] });
    expect(bad).toEqual({ tone: 'off', text: 'Канал A (осевой): числам не доверять, всего 16 уровней квантования: шум.' });
  });

  it('загрузка .dat: файл уходит на сервер, список обновляется и новая запись выбрана; ошибка сервера — текстом', async () => {
    const added = { ...MOCK_VIBRO_RECORD, id: 'new000000001', name: 'новая.dat', folder: 'загружено' };
    const api = apiWith([MOCK_VIBRO_RECORD]);
    (api.getVibroRecords as ReturnType<typeof vi.fn>).mockResolvedValueOnce([MOCK_VIBRO_RECORD]).mockResolvedValue([MOCK_VIBRO_RECORD, added]);
    (api as unknown as { uploadVibro: unknown }).uploadVibro = vi.fn()
      .mockResolvedValueOnce(added)
      .mockRejectedValueOnce(new Error('x.dat: это не запись DiSco (нет заголовка 0xA0)'));
    render(<VibroTab api={api} />);
    await waitFor(() => expect(screen.getByTestId('vibro-upload')).toBeTruthy());
    const input = screen.getByTestId('vibro-upload-input') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File([new Uint8Array([0xa0, 1, 2])], 'новая.dat')] } });
    await waitFor(() => expect(api.getVibro).toHaveBeenLastCalledWith('new000000001'));
    expect(api.uploadVibro).toHaveBeenCalledWith({ name: 'новая.dat', content: 'oAEC' });
    expect(screen.getByTestId('vibro-record-new000000001')).toBeTruthy();
    fireEvent.change(input, { target: { files: [new File([new Uint8Array([1])], 'x.dat')] } });
    await waitFor(() => expect(screen.getByTestId('vibro-upload-error').textContent).toContain('не запись DiSco'));
  });
});

// Значок проверки данных комплекта: нет расхождений — значка нет; есть — число и список с местом в файле.

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Api } from '../api';
import type { KitCheck as Check } from '../types';
import { KitCheck, findingPlace } from './KitCheck';

const clean: Check = { ok: true, errors: 0, warnings: 0, findings: [] };
const mismatch: Check = {
  ok: false, errors: 1, warnings: 1,
  findings: [
    { level: 'error', text: 'RQ-25 H04 «Сквозное отверстие», Диаметр: в CSV 11 мм, в STEP 10 мм', file: 'NP-03_Требования.csv', row: 'RQ-25', column: 'nominal_or_limit', csv: '11', step: '10' },
    { level: 'warn', text: 'В STEP есть карман F007, а в CSV требований строк для него нет', file: 'NP-03.step', row: '', column: '', csv: null, step: 'F007' },
  ],
};

describe('KitCheck: проверка данных комплекта до расчёта', () => {
  afterEach(cleanup);

  it('без расхождений значка нет', async () => {
    const getKitCheck = vi.fn().mockResolvedValue(clean);
    render(<KitCheck api={{ getKitCheck } as unknown as Api} kitId="Команда_3" />);
    await waitFor(() => expect(getKitCheck).toHaveBeenCalledWith('Команда_3'));
    expect(screen.queryByTestId('kit-check-open')).toBeNull();
  });

  it('ошибка: красный значок с числом, по щелчку — что не сходится и где', async () => {
    render(<KitCheck api={{ getKitCheck: vi.fn().mockResolvedValue(mismatch) } as unknown as Api} kitId="NP-03_свой" />);
    const open = await screen.findByTestId('kit-check-open');
    expect(open.className).toContain('bad');
    expect(open.textContent).toBe('1');
    fireEvent.click(open);
    const items = screen.getAllByTestId('kit-check-item');
    expect(items).toHaveLength(2);
    expect(items[0].textContent).toContain('в CSV 11 мм, в STEP 10 мм');
    expect(items[0].textContent).toContain('NP-03_Требования.csv · RQ-25 · nominal_or_limit');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByTestId('kit-check')).toBeNull();
  });

  it('место находки без пустых частей', () => {
    expect(findingPlace(mismatch.findings[1])).toBe('NP-03.step');
  });
});

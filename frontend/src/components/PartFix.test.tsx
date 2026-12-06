// Окно «Дополнить деталь»: что уже пришло в архиве — галочкой, недостающее догружается в ту же деталь заказа.

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Api } from '../api';
import type { Order } from '../types';
import { PartFix } from './PartFix';

const ORDER: Order = {
  id: 'a1b2c3d4e5f6', name: 'Заказ_цеха', created: '2026-12-06T10:00:00+03:00', state: 'done', skipped: [],
  parts: [{
    part: 'NP-99', state: 'rejected', kit: null, path: null, job_id: null, run_id: null, elapsed_s: null,
    error: 'Не хватает: Требования A02', pid: 'p1', missing: ['Требования A02'],
    files: [{ name: 'NP-99.step', kind: 'step', title: '3D-модель STEP' }, { name: 'NP-99_Задание.docx', kind: 'order', title: 'Производственное задание' }],
  }],
};

describe('PartFix', () => {
  afterEach(cleanup);

  it('показывает, что есть, и отправляет только недостающее', async () => {
    const completeOrderPart = vi.fn().mockResolvedValue({ ...ORDER, parts: [{ ...ORDER.parts[0], state: 'queued' }] });
    const onDone = vi.fn();
    render(<PartFix api={{ completeOrderPart } as unknown as Api} order={ORDER} index={0} onClose={vi.fn()} onDone={onDone} />);
    expect(screen.getByTestId('part-fix-row-step').textContent).toContain('NP-99.step (из архива)');
    expect(screen.getByTestId('part-fix-row-order').textContent).toContain('из архива');
    expect(screen.getByTestId('part-fix-row-A02').textContent).toContain('нужно загрузить');
    const send = screen.getByTestId('part-fix-send') as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    const file = new File(['﻿requirement_id,part_id,element_id,parameter\nRQ-01,NP-99,A,x\n'], 'треб.csv', { type: 'text/csv' });
    fireEvent.change(screen.getByTestId('part-fix-input'), { target: { files: [file] } });
    await waitFor(() => expect(screen.getByTestId('part-fix-row-A02').textContent).toContain('треб.csv (новый)'));
    expect(send.disabled).toBe(false);
    fireEvent.click(send);
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(completeOrderPart).toHaveBeenCalledWith(ORDER.id, 0, [expect.objectContaining({ name: 'треб.csv' })]);
  });
});

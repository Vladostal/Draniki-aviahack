// Шапка: список комплектов, деталь рядом с брендом, блокировка на время расчёта.

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Kit } from '../types';
import { Header } from './Header';

const KITS: Kit[] = [
  { id: 'Команда_3', label: 'Команда_3', path: '/kits/Команда_3', part: 'NP-03' },
  { id: 'Новая', label: 'Новая', path: '/kits/Новая', part: null },
];

describe('Header', () => {
  afterEach(cleanup);

  it('показывает комплекты с деталью и меняет выбор', () => {
    const onKitChange = vi.fn();
    render(<Header kits={KITS} kitId="Команда_3" onKitChange={onKitChange} busy={false} onRun={() => {}} />);
    const select = screen.getByTestId('kit-select') as HTMLSelectElement;
    // В списке — только деталь; имя папки — в подсказке опции
    expect([...select.options].map((o) => o.textContent)).toEqual(['NP-03', 'Новая']);
    expect(select.options[0].title).toBe('Команда_3');
    expect(select.value).toBe('Команда_3');
    expect(screen.getByTestId('topbar').textContent).toContain('Draniki');
    expect(screen.queryByTestId('part-pill')).toBeNull();
    fireEvent.change(select, { target: { value: 'Новая' } });
    expect(onKitChange).toHaveBeenCalledWith('Новая');
  });

  it('свой комплект — кнопкой «+» рядом со списком, а не пунктом списка; загруженный — с пометкой', () => {
    const onKitChange = vi.fn();
    const onUpload = vi.fn();
    const kits: Kit[] = [...KITS, { id: 'NP-05_x', label: 'NP-05_x', path: '/up/NP-05_x', part: 'NP-05', uploaded: true }];
    render(<Header kits={kits} kitId="Команда_3" onKitChange={onKitChange} busy={false} onRun={() => {}} onUpload={onUpload} />);
    const select = screen.getByTestId('kit-select') as HTMLSelectElement;
    expect([...select.options].map((o) => o.textContent)).toEqual(['NP-03', 'Новая', 'NP-05 · свой']);
    fireEvent.click(screen.getByTestId('kit-upload'));
    expect(onUpload).toHaveBeenCalledTimes(1);
    expect(onKitChange).not.toHaveBeenCalled();
  });

  it('без комплектов показывает «комплектов нет»', () => {
    render(<Header kits={[]} kitId="" onKitChange={() => {}} busy={false} onRun={() => {}} />);
    const select = screen.getByTestId('kit-select') as HTMLSelectElement;
    expect(select.options).toHaveLength(1);
    expect(select.options[0].textContent).toBe('комплектов нет');
    expect(select.value).toBe('');
  });

  it('во время расчёта блокирует выбор и кнопку', () => {
    const onRun = vi.fn();
    const { rerender } = render(<Header kits={KITS} kitId="Команда_3" onKitChange={() => {}} busy={false} onRun={onRun} />);
    fireEvent.click(screen.getByTestId('run-button'));
    expect(onRun).toHaveBeenCalledTimes(1);
    rerender(<Header kits={KITS} kitId="Команда_3" onKitChange={() => {}} busy onRun={onRun} />);
    expect((screen.getByTestId('run-button') as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByTestId('kit-select') as HTMLSelectElement).disabled).toBe(true);
  });
});

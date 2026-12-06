// Окно «Свой комплект»: файлы встают галочками в свои строки, справочники цеха — «стандартный» или свой,
// чего не хватает — словами у кнопки; файл можно убрать.

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import type { Api } from '../api';
import { UploadKit } from './UploadKit';

const file = (name: string, text: string) => new File([text], name);

beforeAll(() => {
  // jsdom без <dialog>.showModal: окно открывается атрибутом open
  HTMLDialogElement.prototype.showModal ??= function showModal(this: HTMLDialogElement) { this.setAttribute('open', ''); };
  HTMLDialogElement.prototype.close ??= function close(this: HTMLDialogElement) { this.removeAttribute('open'); };
});

function setup() {
  const order = { id: 'a1b2c3d4e5f6', name: 'Заказ', created: '', state: 'running', parts: [], skipped: [] };
  const api = { getTemplates: vi.fn().mockResolvedValue([]), uploadKit: vi.fn(), uploadOrder: vi.fn().mockResolvedValue(order) } as unknown as Api;
  const onOrder = vi.fn();
  render(<UploadKit open api={api} onClose={() => {}} onUploaded={() => {}} onOrder={onOrder} />);
  const drop = (...files: File[]) => fireEvent.drop(screen.getByTestId('upload-drop'), { dataTransfer: { files } });
  return { drop, api, onOrder, order };
}

describe('UploadKit', () => {
  afterEach(cleanup);

  it('архив .zip — это заказ цеха: файлы одной детали не нужны, архив уходит на сервер целиком', async () => {
    const { drop, api, onOrder, order } = setup();
    drop(file('Заказ.zip', 'PK'));
    await waitFor(() => expect(screen.getByTestId('upload-archive').textContent).toContain('Заказ.zip'));
    expect(screen.getByTestId('upload-status').textContent).toBe('Детали из архива встанут в очередь на расчёт');
    const send = screen.getByTestId('upload-send') as HTMLButtonElement;
    expect(send.disabled).toBe(false);
    expect(send.textContent).toBe('Загрузить заказ');
    fireEvent.click(send);
    await waitFor(() => expect(onOrder).toHaveBeenCalledWith(order));
    expect(api.uploadOrder).toHaveBeenCalledWith({ name: 'Заказ.zip', content: btoa('PK') });
    expect(api.uploadKit).not.toHaveBeenCalled();
  });

  it('без файлов: всё обязательное «нужно», справочники стандартные, кнопка закрыта с причиной', () => {
    setup();
    expect(screen.getByTestId('upload-status').textContent)
      .toBe('Не хватает: 3D-модель STEP, Требования A02, Производственное задание');
    expect((screen.getByTestId('upload-send') as HTMLButtonElement).disabled).toBe(true);
    const shop = within(screen.getByTestId('upload-shop')).getAllByRole('listitem');
    expect(shop).toHaveLength(7);
    expect(shop.every((li) => li.textContent?.includes('стандартный'))).toBe(true);
  });

  it('один файл — галочка в его строке и ещё не хватает остальных; справочник встаёт в свою строку', async () => {
    const { drop } = setup();
    drop(file('модель.stp', 'ISO-10303-21;'), file('станки.csv', 'machine_id,model,equipment_type,available\n'));
    await waitFor(() => expect(screen.getByTestId('upload-required').textContent).toContain('модель.stp'));
    expect(screen.getByTestId('upload-status').textContent).toBe('Не хватает: Требования A02, Производственное задание');
    expect(screen.getByTestId('upload-shop').textContent).toContain('станки.csv');
  });

  it('все три обязательных — «Всё на месте», кнопка открыта; убрать файл — снова не хватает', async () => {
    const { drop } = setup();
    drop(
      file('m.step', 'ISO-10303-21;'), file('r.csv', 'requirement_id,element_id,parameter\n'),
      file('o.csv', 'Параметр,Значение\nДеталь,NP-05\n'),
    );
    await waitFor(() => expect(screen.getByTestId('upload-status').textContent).toBe('Всё на месте'));
    expect((screen.getByTestId('upload-send') as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(screen.getByLabelText('Убрать o.csv'));
    expect(screen.getByTestId('upload-status').textContent).toBe('Не хватает: Производственное задание');
  });

  it('нераспознанный файл — отдельной строкой, кнопка закрыта, пока его не убрать', async () => {
    const { drop } = setup();
    drop(file('m.step', 'ISO-10303-21;'), file('r.csv', 'requirement_id,element_id,parameter\n'),
      file('o.csv', 'Параметр,Значение\n'), file('фото.jpg', 'x'));
    await waitFor(() => expect(screen.getByTestId('upload-unknown').textContent).toContain('фото.jpg'));
    expect(screen.getByTestId('upload-status').textContent).toBe('Уберите нераспознанные файлы');
    fireEvent.click(screen.getByLabelText('Убрать фото.jpg'));
    expect(screen.getByTestId('upload-status').textContent).toBe('Всё на месте');
  });
});

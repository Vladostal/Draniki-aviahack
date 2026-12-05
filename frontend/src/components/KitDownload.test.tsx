// Комплект ТД одним .docx: кнопка в «Свойствах» документа, ошибка — словами для технолога.

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import rerunJson from '../mock/mock-rerun.json';
import type { RunSummary } from '../types';
import { KIT_FILE, KitButton, fetchKit } from './KitDownload';

const run = rerunJson as unknown as RunSummary;
const html = run.docs.find((d) => /\.html$/.test(d.name))!;

describe('KitDownload: комплект одним .docx', () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

  it('старый сервер (404) и не-docx дают причину, а не битый файл', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 404 })));
    await expect(fetchKit('/k.docx')).rejects.toThrow('перезапустите');
    vi.stubGlobal('fetch', vi.fn(async () => new Response('<html>', { status: 200 })));
    await expect(fetchKit('/k.docx')).rejects.toThrow('не .docx');
    vi.stubGlobal('fetch', vi.fn(async () => new Response(new Uint8Array([0x50, 0x4b, 3, 4]), { status: 200 })));
    expect((await fetchKit('/k.docx')).size).toBe(4);
  });

  it('по кнопке комплект скачивается одним .docx, ошибка пишется рядом с кнопкой', async () => {
    URL.createObjectURL = vi.fn(() => 'blob:kit');
    URL.revokeObjectURL = vi.fn();
    const saved: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function click(this: HTMLAnchorElement) {
      saved.push(this.download);
    });
    const fetchOk = vi.fn(async () => new Response(new Uint8Array([0x50, 0x4b]), { status: 200 }));
    vi.stubGlobal('fetch', fetchOk);
    localStorage.removeItem('cncplan-kit-format');
    render(<KitButton run={run} />);
    fireEvent.click(screen.getByTestId('doc-main'));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(fetchOk).toHaveBeenCalledWith(html.url.replace(/\.html$/, '.docx'), expect.anything());
    expect(saved).toEqual([KIT_FILE]);
    expect(screen.queryByTestId('doc-error')).toBeNull();
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 404 })));
    fireEvent.click(screen.getByTestId('doc-main'));
    expect((await screen.findByTestId('doc-error')).textContent).toContain('перезапустите');
    expect(click).toHaveBeenCalledTimes(1);
  });

  it('выбран PDF — скачивается Комплект_ТД.pdf по адресу с .pdf; выбор запоминается', async () => {
    URL.createObjectURL = vi.fn(() => 'blob:kit');
    URL.revokeObjectURL = vi.fn();
    const saved: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function click(this: HTMLAnchorElement) { saved.push(this.download); });
    const fetchPdf = vi.fn(async () => new Response(new TextEncoder().encode('%PDF-1.4'), { status: 200 }));
    vi.stubGlobal('fetch', fetchPdf);
    render(<KitButton run={run} />);
    fireEvent.change(screen.getByTestId('doc-format'), { target: { value: 'pdf' } });
    fireEvent.click(screen.getByTestId('doc-main'));
    await waitFor(() => expect(saved).toEqual(['Комплект_ТД.pdf']));
    expect(fetchPdf).toHaveBeenCalledWith(html.url.replace(/\.html$/, '.pdf'), expect.anything());
    expect(localStorage.getItem('cncplan-kit-format')).toBe('pdf');
    localStorage.removeItem('cncplan-kit-format');
  });

  it('без HTML-копии комплекта в прогоне кнопки нет', () => {
    render(<KitButton run={{ ...run, docs: run.docs.filter((d) => d !== html) }} />);
    expect(screen.queryByTestId('doc-main')).toBeNull();
  });
});

// Окно «Дополнить деталь» для детали заказа, которую сервер не принял: не хватило файлов.
// Видно, что уже пришло в архиве и годится (3D-модель STEP, задание — галочкой с именем файла), и чего нет.
// Оператор добавляет только недостающее; сервер сохраняет его к уже присланным файлам детали
// (POST /api/orders/<id>/parts/<n>/files). Когда всё на месте, комплект собирается и деталь встаёт в очередь заказа.
// data-testid: part-fix, part-fix-row-<вид>, part-fix-input, part-fix-send, part-fix-error.

import { useEffect, useRef, useState, type DragEvent } from 'react';
import type { Api } from '../api';
import { Icon } from '../icons';
import type { KitFileKind, Order } from '../types';
import { KIND_TITLES, REQUIRED_KINDS, kindOf, mergePicked, readHead, toUpload, type Picked } from '../uploadkit';
import './UploadKit.css';

/** Свойства окна «Дополнить деталь»: заказ и номер детали в нём. */
export interface PartFixProps {
  api: Api;
  order: Order;
  index: number;
  onClose: () => void;
  /** Ответ сервера: заказ с дополненной деталью. */
  onDone: (order: Order) => void;
}

const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Окно «Дополнить деталь»: что пришло, чего не хватает, и отправка недостающего. */
export function PartFix({ api, order, index, onClose, onDone }: PartFixProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [picked, setPicked] = useState<Picked[]>([]);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [over, setOver] = useState(false);
  const part = order.parts[index];

  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) {
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else dialog.setAttribute('open', '');
    }
  }, []);

  if (!part) return null;
  const present = (kind: KitFileKind) => part.files?.find((f) => f.kind === kind);
  const pickedOf = (kind: KitFileKind) => picked.find((p) => p.kind === kind);
  // Чего не хватает с учётом уже выбранных файлов
  const still = REQUIRED_KINDS.filter((kind) => !present(kind) && !pickedOf(kind));
  const wrong = picked.filter((p) => !p.kind || !REQUIRED_KINDS.includes(p.kind));

  const add = async (files: FileList | File[]) => {
    const list = await Promise.all([...files].map(async (file) => ({ file, kind: kindOf(file.name, await readHead(file)) })));
    setPicked((current) => mergePicked(current, list));
    setError('');
  };
  const onDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setOver(false);
    if (e.dataTransfer.files.length) void add(e.dataTransfer.files);
  };

  const send = async () => {
    setSending(true);
    setError('');
    try {
      const files = await Promise.all(picked.map((p) => toUpload(p.file)));
      onDone(await api.completeOrderPart(order.id, index, files));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setSending(false);
    }
  };

  const ready = picked.length > 0 && !still.length && !wrong.length && !sending;
  const status = wrong.length
    ? 'Уберите лишние файлы: сюда нужны только файлы этой детали'
    : still.length ? `Не хватает: ${still.map((k) => KIND_TITLES[k]).join(', ')}` : 'Всё на месте: деталь встанет в очередь заказа';

  return (
    <dialog ref={dialogRef} className="upload" data-testid="part-fix" aria-labelledby="part-fix-title" onClose={onClose}>
      <div className="up-head">
        <h2 id="part-fix-title">Дополнить деталь {part.part}</h2>
        <button type="button" className="up-x" aria-label="Закрыть" onClick={onClose}>×</button>
      </div>
      <p className="up-lead">
        {part.files?.length
          ? `Заказ «${order.name}». Что пришло в архиве, уже сохранено; добавьте только недостающее.`
          : `Заказ «${order.name}» загружен прежней версией: файлы этой детали из архива не сохранились, добавьте их здесь.`}
      </p>

      <ul className="up-list">
        {REQUIRED_KINDS.map((kind) => {
          const have = present(kind);
          const item = pickedOf(kind);
          return (
            <li key={kind} className={have || item ? 'ok' : 'need'} data-testid={`part-fix-row-${kind}`}>
              <span className="up-mark">{have || item ? '✓' : '–'}</span>
              <span className="up-kind">{KIND_TITLES[kind]}</span>
              <span className="up-file" title={item?.file.name ?? have?.name}>
                {item ? `${item.file.name} (новый)` : have ? `${have.name} (из архива)` : 'нужно загрузить'}
              </span>
              {item
                ? <button type="button" className="up-remove" aria-label={`Убрать ${item.file.name}`} onClick={() => setPicked((c) => c.filter((p) => p !== item))}>×</button>
                : <span />}
            </li>
          );
        })}
        {wrong.map((p) => (
          <li key={p.file.name} className="bad">
            <span className="up-mark">×</span>
            <span className="up-kind" title={p.file.name}>{p.file.name}</span>
            <span className="up-file">{p.kind ? `${KIND_TITLES[p.kind]}: справочники цеха общие для заказа` : 'не распознан'}</span>
            <button type="button" className="up-remove" aria-label={`Убрать ${p.file.name}`} onClick={() => setPicked((c) => c.filter((x) => x !== p))}>×</button>
          </li>
        ))}
      </ul>

      <div
        className={`up-drop${over ? ' over' : ''}`}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={onDrop}
      >
        <p>Перетащите сюда недостающие файлы</p>
        <button type="button" className="btn up-pick" onClick={() => inputRef.current?.click()}>Выбрать файлы</button>
        <input
          ref={inputRef} type="file" multiple hidden accept=".step,.stp,.csv,.docx" data-testid="part-fix-input"
          onChange={(e) => { if (e.target.files) void add(e.target.files); e.target.value = ''; }}
        />
      </div>

      {error && <p className="up-error" role="alert" data-testid="part-fix-error">{error}</p>}

      <div className="up-foot">
        <p className={`up-status${ready ? ' ok' : ''}`}>{status}</p>
        <button type="button" className="btn up-cancel" onClick={onClose}>Отмена</button>
        <button type="button" className="btn primary" data-testid="part-fix-send" disabled={!ready} onClick={() => { void send(); }}>
          <Icon name="play" />{sending ? 'Загрузка…' : 'Дополнить и рассчитать'}
        </button>
      </div>
    </dialog>
  );
}

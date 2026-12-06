// Окно «Свой комплект» (кнопка «Загрузить» в шапке). Оператор перетаскивает или выбирает файлы,
// каждый определяется по содержимому (uploadkit.ts) и встаёт галочкой в свою строку:
// - «Обязательно» — 3D-модель STEP, требования A02, задание: без всех трёх расчёт не запустить, и рядом
//   с кнопкой написано, чего не хватает;
// - «Справочники цеха по желанию» — у каждого своя строка: «стандартный» или имя своего файла, и шаблон
//   для скачивания. Свой справочник заменяет стандартный только в этом комплекте.
// Любой добавленный файл можно убрать. Сервер проверяет комплект целиком (POST /api/kits) и запускает расчёт.
// Архив .zip — заказ цеха: несколько деталей одной загрузкой (POST /api/orders). Сервер сам раскладывает файлы
// по деталям и считает детали по очереди; справочники цеха из архива — общие для всех деталей заказа.

import { useEffect, useRef, useState, type DragEvent } from 'react';
import type { Api } from '../api';
import type { Kit, KitFileKind, KitTemplate, Order } from '../types';
import { Icon } from '../icons';
import {
  KIND_TITLES, REQUIRED_KINDS, SHOP_KINDS, classifyPicked, kindOf, mergePicked, missingKinds, readHead, toUpload, type Picked,
} from '../uploadkit';
import './UploadKit.css';

/** Свойства окна «Свой комплект». */
export interface UploadKitProps {
  open: boolean;
  api: Api;
  onClose: () => void;
  /** Комплект принят сервером: родитель обновляет список и запускает расчёт. */
  onUploaded: (kit: Kit) => void;
  /** Архив заказа принят: детали стоят в очереди на расчёт. */
  onOrder: (order: Order) => void;
}

/** Размер файла словами: «1,4 МБ». */
const sizeText = (bytes: number) => (bytes < 1024 * 1024
  ? `${Math.max(1, Math.round(bytes / 1024))} КБ`
  : `${(bytes / 1024 / 1024).toFixed(1).replace('.', ',')} МБ`);

/** Что ждём в строке обязательного файла, пока его нет. */
const NEED: Partial<Record<KitFileKind, string>> = { step: 'нужен файл .step', A02: 'нужен CSV', order: 'нужен CSV или Word' };

/** Текст ошибки для оператора. */
const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Окно загрузки своего комплекта или архива заказа. */
export function UploadKit({ open, api, onClose, onUploaded, onOrder }: UploadKitProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [picked, setPicked] = useState<Picked[]>([]);
  /** Архив заказа: выбран вместо файлов одной детали. */
  const [archive, setArchive] = useState<File | null>(null);
  const [templates, setTemplates] = useState<KitTemplate[]>([]);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [over, setOver] = useState(false);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else dialog.setAttribute('open', '');
      setError('');
      api.getTemplates().then(setTemplates, () => setTemplates([]));
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open, api]);

  const add = async (files: FileList | File[]) => {
    const zip = [...files].find((file) => file.name.toLowerCase().endsWith('.zip'));
    if (zip) { setArchive(zip); setError(''); return; }
    const list = await Promise.all([...files].map(async (file) => {
      const head = await readHead(file);
      return { file, head, kind: kindOf(file.name, head) };
    }));
    // Профиль импорта меняет и виды уже выбранных заводских таблиц: пересчитываем все
    setPicked((current) => classifyPicked(mergePicked(current, list)));
    setError('');
  };
  const remove = (item: Picked) => setPicked((current) => classifyPicked(current.filter((p) => p !== item)));

  const onDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setOver(false);
    if (e.dataTransfer.files.length) void add(e.dataTransfer.files);
  };

  const missing = missingKinds(picked);
  const unknown = picked.filter((p) => !p.kind);
  const ready = archive ? !sending : !missing.length && !unknown.length && !sending;

  const send = async () => {
    setSending(true);
    setError('');
    try {
      if (archive) {
        const order = await api.uploadOrder(await toUpload(archive));
        setArchive(null);
        setPicked([]);
        onOrder(order);
        return;
      }
      const files = await Promise.all(picked.map((p) => toUpload(p.file)));
      const kit = await api.uploadKit(files);
      setPicked([]);
      onUploaded(kit);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setSending(false);
    }
  };

  const templateOf = (kind: KitFileKind) => templates.find((t) => t.kind === kind);
  const pickedOf = (kind: KitFileKind) => picked.find((p) => p.kind === kind);
  const sample = (kind: KitFileKind, word: string) => {
    const t = templateOf(kind);
    return t ? <a className="up-sample" href={`/api/templates/${encodeURIComponent(t.name)}`} download={t.name}>{word}</a> : <span />;
  };
  const drop = (item: Picked | undefined) => (item
    ? <button type="button" className="up-remove" aria-label={`Убрать ${item.file.name}`} title="Убрать файл" onClick={() => remove(item)}>×</button>
    : <span />);

  const status = archive
    ? 'Детали из архива встанут в очередь на расчёт'
    : missing.length
    ? `Не хватает: ${missing.map((k) => KIND_TITLES[k]).join(', ')}`
    : unknown.length ? 'Уберите нераспознанные файлы' : 'Всё на месте';

  return (
    <dialog ref={dialogRef} className="upload" data-testid="upload-kit" aria-labelledby="upload-title" onClose={onClose}>
      <div className="up-head">
        <h2 id="upload-title">{archive ? 'Заказ цеха' : 'Свой комплект'}</h2>
        <button type="button" className="up-x" aria-label="Закрыть" onClick={onClose}>×</button>
      </div>
      <p className="up-lead">
        {archive
          ? 'В архиве несколько деталей: у каждой 3D-модель STEP, требования A02 и задание. Сервер разложит файлы по деталям и посчитает детали по очереди.'
          : 'Добавьте файлы одной детали, каждый определится сам и встанет галочкой в свою строку. Несколько деталей сразу — архивом .zip.'}
      </p>

      <div
        className={`up-drop${over ? ' over' : ''}`} data-testid="upload-drop"
        onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={onDrop}
      >
        <p>Перетащите сюда файлы детали или архив .zip с несколькими деталями</p>
        <button type="button" className="btn up-pick" onClick={() => inputRef.current?.click()}>Выбрать файлы</button>
        <input
          ref={inputRef} type="file" multiple hidden accept=".step,.stp,.csv,.docx,.zip" data-testid="upload-input"
          onChange={(e) => { if (e.target.files) void add(e.target.files); e.target.value = ''; }}
        />
      </div>

      {archive && (
        <>
          <h3 className="up-group">Архив заказа</h3>
          <ul className="up-list" data-testid="upload-archive">
            <li className="ok">
              <span className="up-mark">✓</span>
              <span className="up-kind" title={archive.name}>{archive.name}</span>
              <span className="up-file">{sizeText(archive.size)}</span>
              <button type="button" className="up-remove" aria-label={`Убрать ${archive.name}`} title="Убрать архив" onClick={() => setArchive(null)}>×</button>
            </li>
          </ul>
          <p className="up-hint">
            Детали — по папкам или в одной папке с именами вида NP-01.step, NP-01_Требования.csv, NP-01_Задание.docx.
            Справочники цеха в архиве — одни на весь заказ; без них берутся стандартные.
          </p>
        </>
      )}
      <div hidden={Boolean(archive)}>
      <h3 className="up-group">Обязательно</h3>
      <ul className="up-list" data-testid="upload-required">
        {REQUIRED_KINDS.map((kind) => {
          const item = pickedOf(kind);
          return (
            <li key={kind} className={item ? 'ok' : 'need'}>
              <span className="up-mark">{item ? '✓' : '–'}</span>
              <span className="up-kind">{KIND_TITLES[kind]}</span>
              <span className="up-file" title={item?.file.name}>{item?.file.name ?? NEED[kind]}</span>
              {item ? drop(item) : sample(kind, 'пример')}
            </li>
          );
        })}
      </ul>

      <h3 className="up-group">Справочники цеха по желанию</h3>
      <p className="up-hint">Без своих берутся стандартные. Чтобы заменить: скачайте шаблон, поправьте и добавьте сюда.</p>
      <ul className="up-list up-shop" data-testid="upload-shop">
        {SHOP_KINDS.map((kind) => {
          const item = pickedOf(kind);
          return (
            <li key={kind} className={item ? 'ok' : 'std'}>
              <span className="up-mark">{item ? '✓' : ''}</span>
              <span className="up-kind">{KIND_TITLES[kind]}</span>
              <span className="up-file" title={item?.file.name}>{item?.file.name ?? 'стандартный'}</span>
              {item ? drop(item) : sample(kind, 'шаблон')}
            </li>
          );
        })}
      </ul>

      <h3 className="up-group">Профиль импорта по желанию</h3>
      <p className="up-hint">Если таблицы в формате цеха (свои названия столбцов, «Отв.» вместо «Сквозное отверстие»): профиль «что, было, стало» сопоставит их со схемой программы.</p>
      <ul className="up-list up-shop" data-testid="upload-profile">
        {(() => {
          const item = pickedOf('profile');
          return (
            <li className={item ? 'ok' : 'std'}>
              <span className="up-mark">{item ? '✓' : ''}</span>
              <span className="up-kind">{KIND_TITLES.profile}</span>
              <span className="up-file" title={item?.file.name}>{item?.file.name ?? 'нет: таблицы в схеме программы'}</span>
              {item ? drop(item) : sample('profile', 'пример')}
            </li>
          );
        })()}
      </ul>

      {unknown.length > 0 && (
        <ul className="up-list" data-testid="upload-unknown">
          {unknown.map((p) => (
            <li key={p.file.name} className="bad">
              <span className="up-mark">×</span>
              <span className="up-kind" title={p.file.name}>{p.file.name}</span>
              <span className="up-file">не распознан: это не STEP и не таблица комплекта</span>
              {drop(p)}
            </li>
          ))}
        </ul>
      )}

      </div>

      {error && <p className="up-error" role="alert" data-testid="upload-error">{error}</p>}

      <div className="up-foot">
        <p className={`up-status${ready ? ' ok' : ''}`} data-testid="upload-status">{status}</p>
        <button type="button" className="btn up-cancel" onClick={onClose}>Отмена</button>
        <button type="button" className="btn primary" data-testid="upload-send" disabled={!ready} onClick={() => { void send(); }}>
          <Icon name="play" />
          {sending ? 'Загрузка…' : archive ? 'Загрузить заказ' : 'Загрузить и рассчитать'}
        </button>
      </div>
    </dialog>
  );
}

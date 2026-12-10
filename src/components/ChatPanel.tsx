import { Fragment, useEffect, useRef, type ReactNode, type RefObject } from "react";
import type { Draft, RepairMode, Scene, Turn, TurnPreview, Usage } from "../types";
import {
  IconCheck,
  IconChevronLeft,
  IconChevronRight,
  IconClock,
  IconClose,
  IconItems,
  IconPin,
  IconRefresh,
  IconSearch,
  IconSend,
  IconSettings,
  IconSparkles,
  IconStop,
  IconWarning,
} from "./Icons";
import { Message } from "./Message";

function ItemNotices({ notices }: { notices: string[] }) {
  return (
    <div className="st-item-notices">
      <small>Пропущенные предметы</small>
      <ul className="st-item-notices-list" aria-label="Пропущенные предметы">
        {notices.map((notice, index) => (
          <li key={index}>
            <IconItems size={14} />
            <span>{notice}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function ChatPanel({
  scene,
  busy,
  pending,
  preview,
  input,
  search,
  finding,
  currentModel,
  repairMode,
  usage,
  stopping,
  errorNotice,
  threadRef,
  onToggleFinding,
  onSearchChange,
  onInputChange,
  onSend,
  onReplayTurn,
  onEditTurn,
  onSelectVariant,
  onFinishPreview,
  onRegenerate,
  onRepair,
  onStopRepairs,
  onNewGame,
  onShowSettings,
}: {
  scene: Scene | null;
  busy: boolean;
  pending: string;
  preview: TurnPreview | null;
  input: string;
  search: string;
  finding: boolean;
  currentModel: string;
  repairMode: RepairMode;
  usage: Usage;
  stopping: boolean;
  errorNotice: ReactNode;
  threadRef: RefObject<HTMLDivElement | null>;
  onToggleFinding: () => void;
  onSearchChange: (value: string) => void;
  onInputChange: (value: string) => void;
  onSend: () => void;
  onReplayTurn: (turn: Turn) => void;
  onEditTurn: (turn: Turn) => void;
  onSelectVariant: (index: number) => void;
  onFinishPreview: (accept: boolean) => void;
  onRegenerate: () => void;
  onRepair: (draft: Draft) => void;
  onStopRepairs: () => void;
  onNewGame: () => void;
  onShowSettings: () => void;
}) {
  const variant = preview?.variants[preview.selected];
  const query = search.trim().toLocaleLowerCase();
  const matches = (s: string) => s.toLocaleLowerCase().includes(query);
  const history = scene?.history.filter(t => matches(t.message) || matches(t.answer)) ?? [];
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 168) + "px";
  }, [input, preview]);

  return (
    <main id="sheld" className="chat st-sheld">
      <div className="bar st-chat-bar">
        <div className="st-chat-bar-title">
          <h1>{scene?.name ?? "LoreKernel"}</h1>
          {scene?.place && (
            <span className="st-pill st-chat-place">
              <IconPin size={12} />
              <span>{scene.place}</span>
            </span>
          )}
        </div>
        {scene && (
          <div className="tools st-chat-bar-actions">
            <button
              type="button"
              className="st-btn-ghost st-chat-search-btn"
              aria-label="Поиск в истории"
              aria-pressed={finding}
              title="Поиск в истории"
              onClick={onToggleFinding}
            >
              <IconSearch size={15} />
              <span className="st-chat-search-label">Поиск</span>
            </button>
          </div>
        )}
      </div>
      {finding && (
        <div className="st-search-bar">
          <IconSearch size={15} />
          <input
            className="search"
            autoFocus
            aria-label="Поиск в истории"
            placeholder="Найти в истории…"
            value={search}
            onChange={e => onSearchChange(e.target.value)}
          />
          {search && (
            <button
              type="button"
              className="st-icon-btn"
              aria-label="Очистить поиск"
              onClick={() => onSearchChange("")}
            >
              <IconClose size={15} />
            </button>
          )}
        </div>
      )}
      {errorNotice}
      <div id="chat" className="thread" ref={threadRef}>
        {scene ? (
          <>
            {!query && (
              <header className="st-cover">
                <div>
                  <small>{scene.world || "Пролог"}</small>
                  <h2>{scene.name}</h2>
                </div>
                {scene.place && (
                  <span className="st-pill">
                    <IconPin size={13} />
                    <span>{scene.place}</span>
                  </span>
                )}
              </header>
            )}
            {matches(scene.intro) && <Message meta="Пролог">{scene.intro}</Message>}
            {history.map(t => (
              <Fragment key={t.sequence}>
                <Message
                  player
                  playerName={scene.player_name}
                  meta={"Ход " + t.sequence}
                >
                  {t.message}
                </Message>
                <Message
                  meta={[t.model, t.pending_edit ? "Правка ожидает согласования" : null].filter(Boolean).join(" · ")}
                  controls={<>
                    <button className="st-mes-action" disabled={busy || !!preview}
                      onClick={() => onEditTurn(t)}>Изменить</button>
                    {t.action.kind !== "inventory" &&
                    (currentModel || t.action.kind === "give") && (
                      <button
                        type="button"
                        className="st-mes-action"
                        disabled={busy || !!preview}
                        onClick={() => onReplayTurn(t)}
                      >
                        <IconRefresh size={14} />
                        <span>Переиграть</span>
                      </button>
                    )}
                  </>}
                  footer={
                    t.action.notices?.length ? (
                      <ItemNotices notices={t.action.notices} />
                    ) : undefined
                  }
                >
                  {t.answer}
                </Message>
              </Fragment>
            ))}
            {query && !history.length && !matches(scene.intro) && (
              <p className="st-empty-note">Совпадений нет.</p>
            )}
            {!query && (pending || preview) && (
              <Message player playerName={scene.player_name}>
                {preview?.message ?? pending}
              </Message>
            )}
            {!query && pending && !preview && (
              <Message meta="Печатает…" isTyping>
                <span className="st-typing-dots" aria-label="Рассказчик отвечает">
                  <span />
                  <span />
                  <span />
                </span>
              </Message>
            )}
            {!query && preview && variant && (
              <Message
                meta="Черновик"
                isDraft
                footer={
                  <div className="swipes">
                    <button
                      type="button"
                      className="swipe_btn swipe_left"
                      aria-label="Предыдущий вариант"
                      disabled={busy || preview.selected <= 0}
                      onClick={() => onSelectVariant(preview.selected - 1)}
                    >
                      <IconChevronLeft size={16} />
                    </button>
                    <span className="swipe_counter">
                      {preview.selected + 1} / {preview.variants.length}
                    </span>
                    <button
                      type="button"
                      className="swipe_btn swipe_right"
                      aria-label="Следующий вариант"
                      disabled={
                        busy ||
                        (preview.selected >= preview.variants.length - 1 &&
                          preview.choice !== undefined)
                      }
                      onClick={() => {
                        if (preview.selected < preview.variants.length - 1) {
                          onSelectVariant(preview.selected + 1);
                        } else if (preview.choice === undefined) {
                          onRegenerate();
                        }
                      }}
                    >
                      <IconChevronRight size={16} />
                    </button>
                  </div>
                }
              >
                {variant.answer}
              </Message>
            )}
          </>
        ) : (
          !busy && (
            <div className="welcome">
              <h2>Новое прохождение</h2>
              <p>Создайте прохождение, чтобы начать историю с отслеживанием сцены, предметов и персонажей.</p>
              <button type="button" className="gold" onClick={onNewGame}>
                <IconSparkles size={16} />
                <span>Начать прохождение</span>
              </button>
            </div>
          )
        )}
      </div>
      {scene && (
        <div className="composer st-send-panel">
          {!currentModel && !preview && (
            <div className="st-offline-banner">
              <span>Модель не подключена — ответы ИИ недоступны.</span>
              <button type="button" className="st-btn-ghost" onClick={onShowSettings}>
                <IconSettings size={14} />
                <span>Подключить модель</span>
              </button>
            </div>
          )}
          {preview && variant ? (
            <div className="st-draft-bar">
              <div className="tools">
                <button
                  type="button"
                  className="gold"
                  disabled={busy || variant.blocked}
                  onClick={() => onFinishPreview(true)}
                >
                  <IconCheck size={15} />
                  <span>{preview.replaces ? "Принять в новой ветке" : "Принять"}</span>
                </button>
                {preview.choice === undefined && (
                  <button type="button" disabled={busy} onClick={onRegenerate}>
                    <IconRefresh size={15} />
                    <span>Другой вариант</span>
                  </button>
                )}
                {!!variant.warnings.length && (
                  <button type="button" disabled={busy} onClick={() => onRepair(variant)}>
                    <IconSparkles size={15} />
                    <span>Исправить</span>
                  </button>
                )}
                <button
                  type="button"
                  className="st-btn-ghost"
                  disabled={busy}
                  onClick={() => onFinishPreview(false)}
                >
                  <IconClose size={15} />
                  <span>Отменить ход</span>
                </button>
              </div>
              <small className="st-pill">
                <IconClock size={14} />
                <span>Игровое время после хода — {variant.minutes} мин.</span>
              </small>
              {!!variant.warnings.length && (
                <ul className="st-warnings" aria-label="Противоречия в черновике">
                  {variant.warnings.map((warning, index) => (
                    <li key={index}>
                      <IconWarning size={14} />
                      <span>{warning}</span>
                    </li>
                  ))}
                </ul>
              )}
              {variant.notices && variant.notices.length > 0 && (
                <ItemNotices notices={variant.notices} />
              )}
            </div>
          ) : (
            <form
              id="send_form"
              className="st-send-form"
              onSubmit={e => {
                e.preventDefault();
                onSend();
              }}
            >
              <div className="st-composer-box">
                <textarea
                  ref={textareaRef}
                  id="send_textarea"
                  rows={1}
                  autoComplete="off"
                  aria-label="Сообщение"
                  maxLength={2000}
                  placeholder="Опишите, что происходит в сцене…"
                  disabled={busy}
                  value={input}
                  onChange={e => onInputChange(e.target.value)}
                  onKeyDown={e => {
                    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                      e.preventDefault();
                      onSend();
                    }
                  }}
                />
                <button
                  type="submit"
                  className="gold st-send-btn"
                  aria-label="Отправить"
                  title="Отправить (Enter)"
                  disabled={busy || !input.trim()}
                >
                  <IconSend size={16} />
                </button>
              </div>
            </form>
          )}
          {(pending || currentModel || (usage.attempts > 0 && usage.tokens > 0)) && (
            <div className="st-composer-meta">
              <small role="status" className={pending ? "is-pending" : undefined}>
                {pending
                  ? "Рассказчик отвечает…"
                  : currentModel
                    ? `${currentModel} · Enter — отправить, Shift+Enter — перенос`
                    : ""}
              </small>
              {usage.attempts > 0 && usage.tokens > 0 && (
                <p role="status" className="st-usage-pill">
                  Вызовы модели — {usage.attempts} · Токены — {usage.estimated ? "≈ " : ""}
                  {usage.tokens}
                </p>
              )}
              {pending && repairMode !== "show" && (
                <button
                  type="button"
                  className="st-btn-danger"
                  disabled={stopping}
                  onClick={onStopRepairs}
                >
                  <IconStop size={14} />
                  <span>
                    {stopping ? "Останавливаем после текущего запроса…" : "Остановить повторы"}
                  </span>
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </main>
  );
}

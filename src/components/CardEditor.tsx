import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { Card } from "../types";
import { IconCheck, IconClose } from "./Icons";

export function CardEditor({
  card,
  game,
  places,
  canEditPlayerName,
  close,
  saved,
}: {
  card: Card;
  game: string;
  places: Record<string, string>;
  canEditPlayerName?: boolean;
  close: () => void;
  saved: (card: Card) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const isNpc = card.id !== "player";
  const [name, setName] = useState(card.name);
  const [description, setDescription] = useState(card.raw_description ?? card.description);
  const [voice, setVoice] = useState(card.raw_voice ?? card.voice);
  const [personality, setPersonality] = useState(card.raw_personality ?? card.personality ?? "");
  const [goals, setGoals] = useState(card.raw_goals ?? "");
  const [principles, setPrinciples] = useState(card.raw_principles ?? "");
  const [mesExample, setMesExample] = useState(card.raw_mes_example ?? card.mes_example ?? "");
  const [systemPrompt, setSystemPrompt] = useState(
    card.raw_system_prompt ?? card.system_prompt ?? "",
  );
  const [postHistory, setPostHistory] = useState(
    card.raw_post_history_instructions ?? card.post_history_instructions ?? "",
  );
  const [location, setLocation] = useState(card.location ?? Object.keys(places)[0] ?? "");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const monogram = card.name.trim().slice(0, 1).toUpperCase() || "?";

  useEffect(() => {
    dialog.current?.showModal();
  }, []);

  return (
    <dialog
      ref={dialog}
      className="st-dialog st-dialog-md"
      aria-labelledby="card-title"
      onCancel={e => {
        if (saving) e.preventDefault();
      }}
      onClose={close}
    >
      <div className="st-dialog-head">
        <div className="st-dialog-title">
          {card.portrait_url ? (
            <img src={card.portrait_url} alt={card.name} className="avatar avatar-img" />
          ) : (
            <span className="avatar" aria-hidden="true">
              {monogram}
            </span>
          )}
          <h2 id="card-title">{card.name}</h2>
        </div>
        <button
          type="button"
          className="st-icon-btn"
          aria-label="Закрыть"
          disabled={saving}
          onClick={() => dialog.current?.close()}
        >
          <IconClose size={18} />
        </button>
      </div>
      <form
        onSubmit={async e => {
          e.preventDefault();
          setSaving(true);
          setError("");
          try {
            const payload: Record<string, unknown> = {
              description,
              voice,
              revision: card.revision,
            };
            if (isNpc || canEditPlayerName) {
              payload.name = name.trim() || card.name;
            }
            if (isNpc) {
              payload.personality = personality;
              payload.goals = goals;
              payload.principles = principles;
              payload.mes_example = mesExample;
              payload.system_prompt = systemPrompt;
              payload.post_history_instructions = postHistory;
              if (location && location in places) {
                payload.location = location;
              }
            }
            saved(await api<Card>("/" + game + "/characters/" + card.id, payload));
            dialog.current?.close();
          } catch (err) {
            setError(err instanceof Error ? err.message : "Не удалось сохранить карточку.");
          } finally {
            setSaving(false);
          }
        }}
      >
        {(isNpc || canEditPlayerName) && (
          <label>
            Имя
            <input
              maxLength={80}
              required
              value={name}
              onChange={e => setName(e.target.value)}
            />
          </label>
        )}
        {isNpc && Object.keys(places).length > 0 && (
          <label>
            Локация
            <select value={location} onChange={e => setLocation(e.target.value)}>
              {Object.entries(places).map(([pid, pname]) => (
                <option key={pid} value={pid}>
                  {pname}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          Описание
          <textarea
            autoFocus
            maxLength={16000}
            rows={4}
            value={description}
            onChange={e => setDescription(e.target.value)}
          />
        </label>
        <label>
          Манера речи
          <textarea
            maxLength={2000}
            rows={3}
            value={voice}
            onChange={e => setVoice(e.target.value)}
          />
        </label>
        {isNpc && (
          <details className="st-details">
            <summary>Поля карточки (личность, диалоги, инструкции)</summary>
            <div className="st-details-body">
              <label>
                Цели
                <textarea maxLength={2000} rows={2} value={goals} onChange={e => setGoals(e.target.value)} />
              </label>
              <label>
                Принципы
                <textarea maxLength={2000} rows={2} value={principles} onChange={e => setPrinciples(e.target.value)} />
              </label>
              <label>
                Личность
                <textarea
                  maxLength={3000}
                  rows={2}
                  value={personality}
                  onChange={e => setPersonality(e.target.value)}
                />
              </label>
              <label>
                Примеры диалогов
                <textarea
                  maxLength={8000}
                  rows={3}
                  value={mesExample}
                  onChange={e => setMesExample(e.target.value)}
                />
              </label>
              <label>
                Инструкции карточки (в рамках правил движка)
                <textarea
                  maxLength={4000}
                  rows={2}
                  value={systemPrompt}
                  onChange={e => setSystemPrompt(e.target.value)}
                />
              </label>
              <label>
                Post-history инструкции
                <textarea
                  maxLength={4000}
                  rows={2}
                  value={postHistory}
                  onChange={e => setPostHistory(e.target.value)}
                />
              </label>
            </div>
          </details>
        )}
        <small>
          Поддерживаются макросы <code>{"{{user}}"}</code> и <code>{"{{char}}"}</code>. Рассказчик
          использует карточку в рамках правил движка.
        </small>
        {error && (
          <p className="st-alert" role="alert">
            {error}
          </p>
        )}
        <div className="st-dialog-actions tools">
          <button className="gold" disabled={saving}>
            <IconCheck size={16} />
            Сохранить карточку
          </button>
          <button
            type="button"
            className="st-btn-ghost"
            disabled={saving}
            onClick={() => dialog.current?.close()}
          >
            Закрыть
          </button>
        </div>
      </form>
    </dialog>
  );
}

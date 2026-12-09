import { useEffect, useRef, useState } from "react";
import { createPlayerCard, deletePlayerCard, editPlayerCard } from "../api";
import type { PlayerCard } from "../types";
import { IconCheck, IconClose, IconPlus, IconTrash, IconUser } from "./Icons";

export function PlayerCardsDialog({
  playerCards,
  activeCardId,
  canSwitch,
  busy,
  onReload,
  onSwitch,
  onClose,
}: {
  playerCards: PlayerCard[];
  activeCardId: string | null;
  canSwitch: boolean;
  busy: boolean;
  onReload: () => Promise<void>;
  onSwitch: (cardId: string | null) => Promise<void>;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [selectedId, setSelectedId] = useState<string>("");
  const selected = playerCards.find(card => card.id === selectedId) ?? null;
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [voice, setVoice] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    dialog.current?.showModal();
  }, []);

  function selectCard(card: PlayerCard | null) {
    setError("");
    if (card) {
      setSelectedId(card.id);
      setName(card.name);
      setDescription(card.description);
      setVoice(card.voice);
    } else {
      setSelectedId("");
      setName("");
      setDescription("");
      setVoice("");
    }
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) {
      setError("Укажите имя героя.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      if (selected) {
        const updated = await editPlayerCard(selected.id, {
          name: name.trim(),
          description: description.trim(),
          voice: voice.trim(),
          revision: selected.revision,
        });
        await onReload();
        selectCard(updated);
      } else {
        const created = await createPlayerCard({
          name: name.trim(),
          description: description.trim(),
          voice: voice.trim(),
        });
        await onReload();
        selectCard(created);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось сохранить карточку игрока.");
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(card: PlayerCard) {
    if (!window.confirm(`Удалить карточку игрока «${card.name}»?`)) return;
    setSaving(true);
    setError("");
    try {
      await deletePlayerCard(card.id);
      await onReload();
      if (selectedId === card.id) selectCard(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось удалить карточку игрока.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <dialog
      ref={dialog}
      className="st-dialog st-dialog-lg"
      aria-labelledby="player-cards-title"
      onCancel={e => {
        if (saving) e.preventDefault();
      }}
      onClose={onClose}
    >
      <div className="st-dialog-head">
        <div className="st-dialog-title">
          <IconUser size={18} />
          <h2 id="player-cards-title">Карточки игрока</h2>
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

      <small
        className="st-muted-banner"
        title="В текстах карточек имя активного героя подставляется вместо макроса {{user}}, а состояние привязано к сущности player."
      >
        Активный образ определяет имя и описание вашего героя в истории. Прогресс, инвентарь,
        знания и отношения сохраняются при смене образа.
      </small>

      {error && (
        <p className="st-alert" role="alert">
          {error}
        </p>
      )}

      <div className="st-split-panel st-dialog-split">
        <section className="st-card st-subcard">
          <div className="st-row-between">
            <h3>Сохранённые образы</h3>
            <button
              type="button"
              className="st-btn-ghost"
              disabled={saving}
              onClick={() => selectCard(null)}
            >
              <IconPlus size={14} />
              <span>Новый</span>
            </button>
          </div>
          <ul className="management-list st-item-list">
            {canSwitch && (
              <li>
                <div className="st-persona-row">
                  <button
                    type="button"
                    className="st-persona-select"
                    aria-pressed={activeCardId === null}
                    disabled={saving || busy}
                    onClick={() => void onSwitch(null)}
                  >
                    <strong>По умолчанию (Вы)</strong>
                    {activeCardId === null && <span className="st-pill">Активна</span>}
                  </button>
                </div>
              </li>
            )}
            {playerCards.map(card => (
              <li key={card.id}>
                <div className="st-persona-row">
                  <button
                    type="button"
                    className="st-persona-select"
                    aria-pressed={selectedId === card.id}
                    disabled={saving}
                    onClick={() => selectCard(card)}
                  >
                    <strong>{card.name}</strong>
                    {activeCardId === card.id && <span className="st-pill">Активна</span>}
                  </button>
                  {canSwitch && activeCardId !== card.id && (
                    <button
                      type="button"
                      className="st-btn-ghost"
                      disabled={saving || busy}
                      onClick={() => void onSwitch(card.id)}
                    >
                      Выбрать
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
          {!playerCards.length && (
            <small>Создайте несколько карточек игрока, чтобы свободно переключать образ героя.</small>
          )}
        </section>

        <section className="st-card st-subcard">
          <h3>{selected ? `Редактирование · ${selected.name}` : "Новая карточка игрока"}</h3>
          <form onSubmit={handleSave}>
            <label title="Подставляется в тексты карточек вместо {{user}}">
              Имя образа
              <input
                required
                maxLength={80}
                placeholder="Например, Капитан Арина"
                disabled={saving}
                value={name}
                onChange={e => setName(e.target.value)}
              />
            </label>
            <label>
              Описание героя
              <textarea
                rows={4}
                maxLength={4000}
                placeholder="Внешность, прошлое, привычки…"
                disabled={saving}
                value={description}
                onChange={e => setDescription(e.target.value)}
              />
            </label>
            <label>
              Манера речи и поведения
              <textarea
                rows={3}
                maxLength={1000}
                placeholder="Как герой держится и говорит…"
                disabled={saving}
                value={voice}
                onChange={e => setVoice(e.target.value)}
              />
            </label>
            <div className="tools">
              <button className="gold" disabled={saving}>
                <IconCheck size={16} />
                <span>{selected ? "Сохранить изменения" : "Создать карточку"}</span>
              </button>
              {selected && canSwitch && activeCardId !== selected.id && (
                <button
                  type="button"
                  disabled={saving || busy}
                  onClick={() => void onSwitch(selected.id)}
                >
                  Сделать активной
                </button>
              )}
              {selected && (
                <button
                  type="button"
                  className="st-btn-danger"
                  disabled={saving}
                  onClick={() => void handleDelete(selected)}
                >
                  <IconTrash size={15} />
                  <span>Удалить</span>
                </button>
              )}
            </div>
          </form>
        </section>
      </div>
    </dialog>
  );
}

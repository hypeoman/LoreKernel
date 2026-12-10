import { useEffect, useRef, useState } from "react";
import { deleteImportedCard, importCardFile, resolvePreviewMacros } from "../api";
import type { CreateGamePayload, ImportedCard, PlayerCard } from "../types";
import {
  IconClose,
  IconPlus,
  IconSparkles,
  IconTrash,
  IconUpload,
} from "./Icons";

type Mode = "builtin" | "card" | "manual";

export function CreateGameDialog({
  busy,
  importedCards,
  playerCards,
  existingNames = [],
  onReloadCards,
  onCreate,
  onClose,
}: {
  busy: boolean;
  importedCards: ImportedCard[];
  playerCards: PlayerCard[];
  existingNames?: string[];
  onReloadCards: () => Promise<void>;
  onCreate: (payload: CreateGamePayload) => Promise<boolean>;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  // Synchronous latch: `submitting` only lands on the next render, so two
  // requestSubmit() calls in the same tick would otherwise create two games.
  const creating = useRef(false);
  const [mode, setMode] = useState<Mode>("builtin");
  const defaultBuiltinTitle = (() => {
    const base = "У переправы";
    if (!existingNames.includes(base)) return base;
    for (let n = 2; ; n++) {
      const candidate = `${base} · ${n}`;
      if (!existingNames.includes(candidate)) return candidate;
    }
  })();
  const [title, setTitle] = useState("");
  const [playerCardId, setPlayerCardId] = useState("");

  // Card mode state
  const [selectedCardId, setSelectedCardId] = useState(importedCards[0]?.id ?? "");
  const [greetingIndex, setGreetingIndex] = useState(0);
  const [cardPlaceName, setCardPlaceName] = useState("Начальная сцена");
  const [importing, setImporting] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  // Manual world mode state
  const [worldName, setWorldName] = useState("");
  const [intro, setIntro] = useState("");
  const [scenario, setScenario] = useState("");
  const [placesText, setPlacesText] = useState("Начальная сцена");
  const [manualNpcName, setManualNpcName] = useState("");
  const [manualNpcDesc, setManualNpcDesc] = useState("");
  const [manualNpcVoice, setManualNpcVoice] = useState("");
  const [pickedImportIds, setPickedImportIds] = useState<string[]>([]);

  const selectedCard =
    importedCards.find(card => card.id === selectedCardId) ?? importedCards[0] ?? null;
  const activePlayerName =
    playerCards.find(card => card.id === playerCardId)?.name ?? "Вы";

  useEffect(() => {
    dialog.current?.showModal();
  }, []);

  useEffect(() => {
    if (!selectedCardId && importedCards[0]) {
      setSelectedCardId(importedCards[0].id);
    }
  }, [importedCards, selectedCardId]);

  async function handleFileChange(file: File | undefined) {
    if (!file) return;
    setImporting(true);
    setError("");
    try {
      const created = await importCardFile(file);
      await onReloadCards();
      setSelectedCardId(created.id);
      setGreetingIndex(0);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось импортировать карточку.");
    } finally {
      setImporting(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  async function handleDeleteImported(card: ImportedCard) {
    if (!window.confirm(`Удалить карточку «${card.name}» из библиотеки?`)) return;
    setError("");
    try {
      await deleteImportedCard(card.id);
      await onReloadCards();
      if (selectedCardId === card.id) {
        setSelectedCardId("");
        setGreetingIndex(0);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось удалить карточку.");
    }
  }

  async function submitCreate(payload: CreateGamePayload) {
    setSubmitting(true);
    try {
      const created = await onCreate(payload);
      if (created) {
        dialog.current?.close();
      } else {
        setError(
          "Не удалось создать прохождение. Введённые данные сохранены — проверьте соединение и попробуйте ещё раз.",
        );
      }
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Не удалось создать прохождение. Введённые данные сохранены.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (creating.current || busy || importing || submitting) return;
    creating.current = true;
    setError("");
    const chosenPlayer = playerCardId || null;
    try {
      if (mode === "builtin") {
        await submitCreate({
          name: title.trim() || defaultBuiltinTitle,
          world_id: "last_ferry",
          player_card_id: chosenPlayer,
        });
        return;
      }

      if (mode === "card") {
        if (!selectedCard) {
          setError("Импортируйте или выберите карточку SillyTavern.");
          return;
        }
        await submitCreate({
          name: title.trim() || selectedCard.name.slice(0, 80),
          world_id: "card",
          card_id: selectedCard.id,
          greeting_index: greetingIndex,
          place_name: cardPlaceName.trim() || "Начальная сцена",
          player_card_id: chosenPlayer,
        });
        return;
      }

      const places = placesText
        .split("\n")
        .map(line => line.trim())
        .filter(Boolean);
      if (!worldName.trim()) {
        setError("Укажите название мира.");
        return;
      }
      if (!intro.trim()) {
        setError("Напишите вступление первой сцены.");
        return;
      }
      await submitCreate({
        name: title.trim() || worldName.trim(),
        world_id: "custom",
        player_card_id: chosenPlayer,
        custom_world: {
          world_name: worldName.trim(),
          intro: intro.trim(),
          scenario: scenario.trim(),
          places: places.length ? places : ["Начальная сцена"],
          characters: manualNpcName.trim()
            ? [
                {
                  name: manualNpcName.trim(),
                  description: manualNpcDesc.trim(),
                  voice: manualNpcVoice.trim(),
                },
              ]
            : [],
          imported_card_ids: pickedImportIds,
        },
      });
    } finally {
      creating.current = false;
    }
  }

  const greetings = selectedCard?.greetings ?? [];
  const activeGreeting = greetings[greetingIndex] ?? greetings[0] ?? "";

  return (
    <dialog
      ref={dialog}
      className="st-dialog st-dialog-lg"
      aria-labelledby="create-game-title"
      onCancel={e => {
        // A create request is in flight: ignore Escape so the dialog cannot
        // disappear mid-request.
        if (submitting) e.preventDefault();
      }}
      onClose={onClose}
    >
      <div className="st-dialog-head">
        <div className="st-dialog-title">
          <IconSparkles size={18} />
          <h2 id="create-game-title">Новое прохождение</h2>
        </div>
        <button
          type="button"
          className="st-icon-btn"
          aria-label="Закрыть"
          disabled={submitting}
          onClick={() => dialog.current?.close()}
        >
          <IconClose size={18} />
        </button>
      </div>

      <div className="st-tabs" role="tablist" aria-label="Источник мира">
        <button
          type="button"
          role="tab"
          aria-selected={mode === "builtin"}
          aria-pressed={mode === "builtin"}
          onClick={() => {
            setMode("builtin");
            setError("");
          }}
        >
          Последний паром
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "card"}
          aria-pressed={mode === "card"}
          onClick={() => {
            setMode("card");
            setError("");
          }}
        >
          Из карточки (PNG / JSON)
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "manual"}
          aria-pressed={mode === "manual"}
          onClick={() => {
            setMode("manual");
            setError("");
          }}
        >
          Собрать вручную
        </button>
      </div>

      {error && (
        <p className="st-alert" role="alert">
          {error}
        </p>
      )}

      <form onSubmit={handleSubmit}>
        {mode === "builtin" && (
          <label>
            Название прохождения
            <input
              autoFocus
              maxLength={80}
              placeholder={defaultBuiltinTitle}
              value={title}
              onChange={e => setTitle(e.target.value)}
            />
          </label>
        )}

        {mode === "card" && (
          <div className="st-card-import-pane">
            <div className="st-upload-row">
              <input
                ref={fileRef}
                type="file"
                accept=".png,.json,image/png,application/json"
                style={{ display: "none" }}
                onChange={e => void handleFileChange(e.target.files?.[0])}
              />
              <button
                type="button"
                className="gold"
                disabled={importing || busy}
                onClick={() => fileRef.current?.click()}
              >
                <IconUpload size={15} />
                <span>{importing ? "Импорт…" : "Загрузить карточку PNG / JSON"}</span>
              </button>
              <small>SillyTavern V2 и V3 (портрет PNG сохраняется, V3 имеет приоритет)</small>
            </div>

            {importedCards.length > 0 ? (
              <div className="st-imported-grid" role="listbox" aria-label="Импортированные карточки">
                {importedCards.map(card => (
                  <div
                    key={card.id}
                    className={
                      "st-imported-item" + (selectedCard?.id === card.id ? " is-selected" : "")
                    }
                  >
                    <button
                      type="button"
                      className="st-imported-select"
                      aria-pressed={selectedCard?.id === card.id}
                      onClick={() => {
                        setSelectedCardId(card.id);
                        setGreetingIndex(0);
                      }}
                    >
                      {card.portrait_url ? (
                        <img src={card.portrait_url} alt={card.name} className="avatar avatar-img" />
                      ) : (
                        <span className="avatar" aria-hidden="true">
                          {card.name.slice(0, 1).toUpperCase()}
                        </span>
                      )}
                      <div className="st-imported-meta">
                        <strong>{card.name}</strong>
                        <small>
                          {card.spec === "chara_card_v3" ? "V3" : "V2"}
                          {card.lorebook_entries_count > 0
                            ? ` · Лорбук: ${card.lorebook_entries_count}`
                            : ""}
                          {card.greetings.length > 1
                            ? ` · Вступлений: ${card.greetings.length}`
                            : ""}
                        </small>
                      </div>
                    </button>
                    <button
                      type="button"
                      className="st-icon-btn"
                      aria-label={"Удалить карточку " + card.name}
                      onClick={() => void handleDeleteImported(card)}
                    >
                      <IconTrash size={14} />
                    </button>
                  </div>
                ))}
              </div>
            ) : (
              <small className="st-empty-note">
                Загрузите файл карточки SillyTavern (.png или .json), чтобы начать с неё мир.
              </small>
            )}

            {selectedCard && (
              <div className="st-greeting-picker">
                {greetings.length > 1 && (
                  <label>
                    Вступление
                    <select
                      value={greetingIndex}
                      onChange={e => setGreetingIndex(Number(e.target.value))}
                    >
                      {greetings.map((_, idx) => (
                        <option key={idx} value={idx}>
                          {idx === 0 ? "Вступление 1 (основное)" : `Альтернативное вступление ${idx + 1}`}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {activeGreeting && (
                  <div className="st-greeting-preview">
                    <small>Предпросмотр вступления</small>
                    <p>
                      {resolvePreviewMacros(activeGreeting, activePlayerName, selectedCard.name)}
                    </p>
                  </div>
                )}
                <div className="st-two-col">
                  <label>
                    Название прохождения
                    <input
                      maxLength={80}
                      placeholder={selectedCard.name}
                      value={title}
                      onChange={e => setTitle(e.target.value)}
                    />
                  </label>
                  <label>
                    Название начальной локации
                    <input
                      maxLength={80}
                      value={cardPlaceName}
                      onChange={e => setCardPlaceName(e.target.value)}
                    />
                  </label>
                </div>
              </div>
            )}
          </div>
        )}

        {mode === "manual" && (
          <div className="st-manual-world-pane">
            <div className="st-two-col">
              <label>
                Название мира
                <input
                  required
                  maxLength={80}
                  placeholder="Например, Забытый порт"
                  value={worldName}
                  onChange={e => setWorldName(e.target.value)}
                />
              </label>
              <label>
                Название прохождения (опционально)
                <input
                  maxLength={80}
                  placeholder="Совпадает с названием мира"
                  value={title}
                  onChange={e => setTitle(e.target.value)}
                />
              </label>
            </div>
            <label title="Можно использовать макрос {{user}} для подстановки имени героя">
              Вступление
              <textarea
                required
                rows={3}
                maxLength={8000}
                placeholder="Над заливом опускается туман. Вы сходите на деревянный причал…"
                value={intro}
                onChange={e => setIntro(e.target.value)}
              />
            </label>
            <label>
              Сценарий и атмосфера (опционально)
              <textarea
                rows={2}
                maxLength={8000}
                placeholder="Краткие правила и завязка мира…"
                value={scenario}
                onChange={e => setScenario(e.target.value)}
              />
            </label>
            <label>
              Локации (по одной на строку)
              <textarea
                rows={2}
                value={placesText}
                onChange={e => setPlacesText(e.target.value)}
              />
            </label>
            {importedCards.length > 0 && (
              <fieldset className="st-inline-fieldset">
                <legend>Добавить импортированных NPC</legend>
                <div className="st-chip-checks">
                  {importedCards.map(card => {
                    const checked = pickedImportIds.includes(card.id);
                    return (
                      <label key={card.id} className="st-chip-check">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={e =>
                            setPickedImportIds(current =>
                              e.target.checked
                                ? [...current, card.id]
                                : current.filter(id => id !== card.id),
                            )
                          }
                        />
                        <span>{card.name}</span>
                      </label>
                    );
                  })}
                </div>
              </fieldset>
            )}
            <details className="st-details">
              <summary>
                <IconPlus size={14} /> Добавить стартового NPC вручную (опционально)
              </summary>
              <div className="st-details-body">
                <label>
                  Имя NPC
                  <input
                    maxLength={80}
                    value={manualNpcName}
                    onChange={e => setManualNpcName(e.target.value)}
                  />
                </label>
                <label>
                  Описание
                  <textarea
                    rows={2}
                    maxLength={16000}
                    value={manualNpcDesc}
                    onChange={e => setManualNpcDesc(e.target.value)}
                  />
                </label>
                <label>
                  Манера речи
                  <input
                    maxLength={2000}
                    value={manualNpcVoice}
                    onChange={e => setManualNpcVoice(e.target.value)}
                  />
                </label>
              </div>
            </details>
          </div>
        )}

        {playerCards.length > 0 && (
          <label title="Подставляется вместо макроса {{user}}">
            Карточка игрока
            <select value={playerCardId} onChange={e => setPlayerCardId(e.target.value)}>
              <option value="">По умолчанию (Вы)</option>
              {playerCards.map(card => (
                <option key={card.id} value={card.id}>
                  {card.name}
                </option>
              ))}
            </select>
          </label>
        )}

        <div className="st-dialog-actions tools">
          <button
            className="gold"
            disabled={
              busy || importing || submitting || (mode === "card" && !selectedCard)
            }
            aria-busy={submitting}
          >
            <IconSparkles size={16} />
            <span>
              {submitting
                ? "Создаём…"
                : mode === "card"
                  ? "Начать с карточки"
                  : mode === "manual"
                    ? "Создать мир"
                    : "Начать"}
            </span>
          </button>
          <button
            type="button"
            className="st-btn-ghost"
            disabled={submitting}
            onClick={() => dialog.current?.close()}
          >
            Закрыть
          </button>
        </div>
      </form>
    </dialog>
  );
}

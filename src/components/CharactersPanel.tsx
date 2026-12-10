import { useRef, useState } from "react";
import { importCardFile } from "../api";
import type { Card, CastAddPayload, ImportedCard, PlayerCard, Scene } from "../types";
import {
  IconBook,
  IconCheck,
  IconEdit,
  IconPin,
  IconPlus,
  IconTrash,
  IconUpload,
  IconUser,
} from "./Icons";

export function CharactersPanel({
  scene,
  busy,
  importedCards,
  playerCards,
  onEditCard,
  onSwitchPlayerCard,
  onOpenPlayerCards,
  onAddToCast,
  onRemoveFromCast,
  onAddKnowledge,
  onDeleteKnowledge,
  onReloadImportedCards,
}: {
  scene: Scene;
  busy: boolean;
  importedCards: ImportedCard[];
  playerCards: PlayerCard[];
  onEditCard: (card: Card) => void;
  onSwitchPlayerCard: (playerCardId: string | null) => Promise<void>;
  onOpenPlayerCards: () => void;
  onAddToCast: (payload: CastAddPayload) => Promise<boolean>;
  onRemoveFromCast: (characterId: string) => Promise<void>;
  onAddKnowledge: (fact: string) => Promise<boolean>;
  onDeleteKnowledge: (knowledgeId: string) => Promise<void>;
  onReloadImportedCards: () => Promise<void>;
}) {
  const playerCard = scene.cards.find(c => c.id === "player");
  const npcs = scene.cards.filter(c => c.id !== "player");
  const playerKnowledge = scene.knowledge.filter(item => item.character === "player");

  const [factInput, setFactInput] = useState("");
  const [addingNpc, setAddingNpc] = useState(false);
  const [addMode, setAddMode] = useState<"imported" | "manual">("imported");
  const [selectedImportId, setSelectedImportId] = useState(importedCards[0]?.id ?? "");
  const [manualName, setManualName] = useState("");
  const [manualDesc, setManualDesc] = useState("");
  const [manualVoice, setManualVoice] = useState("");
  const [npcLocation, setNpcLocation] = useState(scene.place_id);
  const [importing, setImporting] = useState(false);
  const [localError, setLocalError] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);

  function findDuplicateName(name: string): string | null {
    const normalized = name.trim().toLocaleLowerCase();
    if (!normalized) return null;
    const people = [...scene.cards.map(card => card.name), ...Object.keys(scene.cast)];
    return (
      people.find(candidate => candidate.trim().toLocaleLowerCase() === normalized) ?? null
    );
  }

  async function handleFileUpload(file: File | undefined) {
    if (!file) return;
    setImporting(true);
    setLocalError("");
    try {
      const created = await importCardFile(file);
      await onReloadImportedCards();
      setSelectedImportId(created.id);
      setAddMode("imported");
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "Не удалось импортировать карточку.");
    } finally {
      setImporting(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  async function handleAddNpcSubmit(e: React.FormEvent) {
    e.preventDefault();
    setLocalError("");
    if (addMode === "imported") {
      const chosen = selectedImportId || importedCards[0]?.id;
      if (!chosen) {
        setLocalError("Сначала импортируйте карточку SillyTavern (PNG или JSON).");
        return;
      }
      const importedName = importedCards.find(card => card.id === chosen)?.name ?? "";
      const duplicate = findDuplicateName(importedName);
      if (
        duplicate &&
        !window.confirm(`Персонаж с именем «${duplicate}» уже есть. Добавить ещё одного?`)
      ) {
        return;
      }
      const ok = await onAddToCast({ card_id: chosen, location: npcLocation || scene.place_id });
      if (ok) setAddingNpc(false);
      return;
    }
    const name = manualName.trim();
    if (!name) {
      setLocalError("Укажите имя персонажа.");
      return;
    }
    const duplicate = findDuplicateName(name);
    if (
      duplicate &&
      !window.confirm(`Персонаж с именем «${duplicate}» уже есть. Добавить ещё одного?`)
    ) {
      return;
    }
    const ok = await onAddToCast({
      name,
      description: manualDesc.trim(),
      voice: manualVoice.trim(),
      location: npcLocation || scene.place_id,
    });
    if (ok) {
      setManualName("");
      setManualDesc("");
      setManualVoice("");
      setAddingNpc(false);
    }
  }

  return (
    <div className="st-characters-stack">
      <section className="st-card st-hero-card">
        <div className="st-hero-header">
          <div className="st-hero-title">
            <span className="avatar player" aria-hidden="true">
              {scene.player_name.slice(0, 1).toUpperCase()}
            </span>
            <div>
              <small title="Технический идентификатор героя: player">Активный образ героя</small>
              <h2>{scene.player_name}</h2>
            </div>
          </div>
          <div className="st-hero-controls">
            <select
              aria-label="Активная карточка игрока"
              className="st-inline-select"
              disabled={busy}
              value={scene.player_card_id ?? ""}
              onChange={e => void onSwitchPlayerCard(e.target.value || null)}
            >
              <option value="">По умолчанию (Вы)</option>
              {playerCards.map(card => (
                <option key={card.id} value={card.id}>
                  {card.name}
                </option>
              ))}
            </select>
            <div className="tools">
              <button
                type="button"
                className="st-btn-ghost"
                disabled={busy}
                onClick={onOpenPlayerCards}
              >
                <IconUser size={15} />
                <span>Карточки</span>
              </button>
              {playerCard && (
                <button
                  type="button"
                  className="st-btn-ghost"
                  disabled={busy}
                  aria-label={"Редактировать · " + playerCard.name}
                  onClick={() => onEditCard(playerCard)}
                >
                  <IconEdit size={15} />
                  <span>Изменить</span>
                </button>
              )}
            </div>
          </div>
        </div>
        {playerCard?.description && <p className="st-char-desc">{playerCard.description}</p>}
        {playerCard?.voice && <small className="st-char-voice">{playerCard.voice}</small>}

        <div className="st-knowledge-box">
          <div className="st-row-between">
            <small title="Факты сохраняются за героем (ID: player) при смене образа">
              <IconBook size={13} /> Знания героя
            </small>
            <span className="st-pill">{playerKnowledge.length}</span>
          </div>
          {playerKnowledge.length > 0 && (
            <ul className="st-knowledge-list">
              {playerKnowledge.map(entry => (
                <li key={entry.id}>
                  <span>{entry.fact}</span>
                  <button
                    type="button"
                    className="st-icon-btn"
                    aria-label="Удалить знание"
                    disabled={busy}
                    onClick={() => void onDeleteKnowledge(entry.id)}
                  >
                    <IconTrash size={13} />
                  </button>
                </li>
              ))}
            </ul>
          )}
          <form
            className="st-knowledge-form"
            onSubmit={async e => {
              e.preventDefault();
              if (!factInput.trim() || busy) return;
              if (await onAddKnowledge(factInput.trim())) {
                setFactInput("");
              }
            }}
          >
            <input
              maxLength={1000}
              placeholder="Новый факт о герое…"
              disabled={busy}
              value={factInput}
              onChange={e => setFactInput(e.target.value)}
            />
            <button type="submit" disabled={busy || !factInput.trim()}>
              <IconPlus size={14} />
              <span>Записать</span>
            </button>
          </form>
        </div>
      </section>

      <section className="st-cast-editor-bar">
        <div className="st-row-between">
          <div>
            <h2>Состав мира (NPC)</h2>
            <small>Добавляйте импортированных персонажей SillyTavern или создавайте вручную.</small>
          </div>
          <button
            type="button"
            className={addingNpc ? "st-btn-ghost" : "gold"}
            disabled={busy}
            onClick={() => {
              setAddingNpc(open => !open);
              setLocalError("");
              setNpcLocation(scene.place_id);
              if (!selectedImportId && importedCards[0]) {
                setSelectedImportId(importedCards[0].id);
              }
            }}
          >
            <IconPlus size={15} />
            <span>{addingNpc ? "Скрыть форму" : "Добавить NPC"}</span>
          </button>
        </div>

        {addingNpc && (
          <form className="st-card st-cast-add-form" onSubmit={handleAddNpcSubmit}>
            <div className="st-tabs" role="tablist" aria-label="Способ добавления NPC">
              <button
                type="button"
                role="tab"
                aria-selected={addMode === "imported"}
                aria-pressed={addMode === "imported"}
                onClick={() => setAddMode("imported")}
              >
                Из импортированной карточки
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={addMode === "manual"}
                aria-pressed={addMode === "manual"}
                onClick={() => setAddMode("manual")}
              >
                Создать вручную
              </button>
            </div>

            {localError && (
              <p className="st-alert" role="alert">
                {localError}
              </p>
            )}

            {addMode === "imported" ? (
              <>
                <div className="st-upload-row">
                  <input
                    ref={fileRef}
                    type="file"
                    accept=".png,.json,image/png,application/json"
                    style={{ display: "none" }}
                    onChange={e => void handleFileUpload(e.target.files?.[0])}
                  />
                  <button
                    type="button"
                    className="st-btn-ghost"
                    disabled={importing || busy}
                    onClick={() => fileRef.current?.click()}
                  >
                    <IconUpload size={15} />
                    <span>{importing ? "Импорт…" : "Импортировать PNG / JSON"}</span>
                  </button>
                  <small>SillyTavern V2 и V3 (при наличии обеих версий выбирается V3)</small>
                </div>

                {importedCards.length > 0 ? (
                  <label>
                    Импортированная карточка
                    <select
                      value={selectedImportId || importedCards[0]?.id || ""}
                      disabled={busy}
                      onChange={e => setSelectedImportId(e.target.value)}
                    >
                      {importedCards.map(card => (
                        <option key={card.id} value={card.id}>
                          {card.name} ({card.spec === "chara_card_v3" ? "V3" : "V2"})
                        </option>
                      ))}
                    </select>
                  </label>
                ) : (
                  <small>В библиотеке пока нет импортированных карточек.</small>
                )}
              </>
            ) : (
              <>
                <label>
                  Имя NPC
                  <input
                    required
                    maxLength={80}
                    placeholder="Например, Смотритель маяка"
                    disabled={busy}
                    value={manualName}
                    onChange={e => setManualName(e.target.value)}
                  />
                </label>
                <label>
                  Описание
                  <textarea
                    rows={3}
                    maxLength={16000}
                    disabled={busy}
                    value={manualDesc}
                    onChange={e => setManualDesc(e.target.value)}
                  />
                </label>
                <label>
                  Манера речи
                  <textarea
                    rows={2}
                    maxLength={2000}
                    disabled={busy}
                    value={manualVoice}
                    onChange={e => setManualVoice(e.target.value)}
                  />
                </label>
              </>
            )}

            <label>
              Начальная локация
              <select
                value={npcLocation}
                disabled={busy}
                onChange={e => setNpcLocation(e.target.value)}
              >
                {Object.entries(scene.places).map(([pid, pname]) => (
                  <option key={pid} value={pid}>
                    {pname}
                  </option>
                ))}
              </select>
            </label>

            <div className="tools">
              <button
                type="submit"
                className="gold"
                disabled={busy || importing || (addMode === "imported" && !importedCards.length)}
              >
                <IconCheck size={15} />
                <span>Добавить в мир</span>
              </button>
            </div>
          </form>
        )}
      </section>

      <ul className="management-list character-list st-char-grid">
        {npcs.map(person => (
          <li key={person.id} className="st-card st-char-manage-card">
            <div className="character-heading">
              {person.portrait_url ? (
                <img
                  src={person.portrait_url}
                  alt={person.name}
                  className="avatar avatar-img"
                />
              ) : (
                <span className="avatar" aria-hidden="true">
                  {person.name.slice(0, 1).toUpperCase()}
                </span>
              )}
              <div className="st-char-heading-meta">
                <h2>{person.name}</h2>
                {person.location && scene.places[person.location] && (
                  <small className="st-char-location">
                    <IconPin size={12} /> {scene.places[person.location]}
                  </small>
                )}
              </div>
              <div className="st-char-actions">
                <button
                  type="button"
                  className="st-icon-btn"
                  disabled={busy}
                  aria-label={"Редактировать · " + person.name}
                  title="Редактировать карточку"
                  onClick={() => onEditCard(person)}
                >
                  <IconEdit size={15} />
                </button>
                {person.is_custom && (
                  <button
                    type="button"
                    className="st-icon-btn"
                    disabled={busy}
                    aria-label={"Удалить из состава · " + person.name}
                    title="Удалить из состава"
                    onClick={() => {
                      if (window.confirm(`Удалить «${person.name}» из состава прохождения?`)) {
                        void onRemoveFromCast(person.id);
                      }
                    }}
                  >
                    <IconTrash size={14} />
                  </button>
                )}
              </div>
            </div>
            {person.voice && <small className="st-char-voice">{person.voice}</small>}
            {person.description && <p className="st-char-desc">{person.description}</p>}
            {(person.lorebook_entries_count ||
              person.system_prompt ||
              person.mes_example) && (
              <div className="st-card-badges">
                {!!person.lorebook_entries_count && (
                  <span className="st-pill">Лорбук: {person.lorebook_entries_count}</span>
                )}
                {!!person.mes_example && <span className="st-pill">Примеры диалогов</span>}
                {!!(person.system_prompt || person.post_history_instructions) && (
                  <span className="st-pill">Инструкции карточки</span>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

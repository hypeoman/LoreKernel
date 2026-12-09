import { useEffect, useMemo, useState } from "react";
import type { AuthorState, Card, KnowledgeEntry, Scene } from "../types";
import {
  IconAuthor,
  IconBook,
  IconCheck,
  IconClock,
  IconEdit,
  IconItems,
  IconPin,
  IconPlus,
  IconRelationships,
  IconTrash,
} from "./Icons";

function groupKnowledge(knowledge: KnowledgeEntry[]) {
  const grouped = new Map<string, KnowledgeEntry[]>();
  for (const entry of knowledge) {
    const list = grouped.get(entry.character) ?? [];
    list.push(entry);
    grouped.set(entry.character, list);
  }
  return grouped;
}

export function AuthorPanel({
  scene,
  author,
  busy,
  onSaveState,
  onAddKnowledge,
  onDeleteKnowledge,
  onEditCard,
  onOpenItems,
  onOpenRelationships,
  onRefresh,
}: {
  scene: Scene;
  author: AuthorState | null;
  busy: boolean;
  onSaveState: (place: string, minutes: number) => Promise<boolean>;
  onAddKnowledge: (character: string, fact: string) => Promise<boolean>;
  onDeleteKnowledge: (knowledgeId: string) => Promise<void>;
  onEditCard: (card: Card) => void;
  onOpenItems: () => void;
  onOpenRelationships: () => void;
  onRefresh: () => Promise<void>;
}) {
  const [place, setPlace] = useState(author?.place_id ?? scene.place_id);
  const [minutes, setMinutes] = useState(author?.minutes ?? scene.minutes);
  const [character, setCharacter] = useState("player");
  const [fact, setFact] = useState("");
  const places = author?.places ?? scene.places;
  const names = useMemo(() => {
    const map: Record<string, string> = { player: scene.player_name };
    for (const card of scene.cards) map[card.id] = card.name;
    return { ...(author?.characters ?? {}), ...map };
  }, [author, scene.cards, scene.player_name]);
  const npcs = scene.cards.filter(card => card.id !== "player");
  const knowledge = groupKnowledge(scene.knowledge);
  const characters = Array.from(
    new Set(["player", ...npcs.map(card => card.id), ...knowledge.keys()]),
  );

  useEffect(() => {
    setPlace(author?.place_id ?? scene.place_id);
    setMinutes(author?.minutes ?? scene.minutes);
  }, [author?.version, scene.id, scene.place_id, scene.minutes]);

  const name = (id: string) => names[id] ?? id;
  const placeName = (id: string) => places[id] ?? id;

  return (
    <div className="st-characters-stack">
      <section className="st-card">
        <div className="st-row-between">
          <div>
            <h2>
              <IconAuthor size={16} /> Состояние мира
            </h2>
            <small>Прямое изменение места и игрового времени без вызова модели.</small>
          </div>
          <span className="st-pill">Версия {author?.version ?? scene.version}</span>
        </div>
        <form
          className="st-characters-stack"
          onSubmit={async e => {
            e.preventDefault();
            await onSaveState(place, minutes);
          }}
        >
          <label>
            Текущая локация
            <select value={place} disabled={busy} onChange={e => setPlace(e.target.value)}>
              {Object.entries(places).map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Игровое время, минут
            <input
              type="number"
              min={0}
              step={1}
              value={minutes}
              disabled={busy}
              onChange={e => setMinutes(Math.max(0, e.target.valueAsNumber || 0))}
            />
          </label>
          <div className="tools">
            <button className="gold" disabled={busy}>
              <IconCheck size={15} />
              <span>Сохранить состояние</span>
            </button>
            <button type="button" className="st-btn-ghost" disabled={busy} onClick={() => void onRefresh()}>
              Обновить скрытые данные
            </button>
          </div>
        </form>
      </section>

      <section className="st-card">
        <div className="st-row-between">
          <h2>
            <IconClock size={16} /> Скрытые сведения
          </h2>
          <span className="st-pill">
            Событий: {author?.story_events.length ?? 0} · Закадровых: {author?.pending_events.length ?? 0}
          </span>
        </div>
        {author?.story_events.length ? (
          <ul className="st-knowledge-list">
            {author.story_events.map((event, index) => (
              <li key={index}>
                <span>
                  <b>
                    Ход {event.sequence ?? "—"} · {event.minute ?? 0} мин.
                  </b>{" "}
                  {event.fact}
                  {event.observations.length > 0 && (
                    <small>
                      {event.observations
                        .map(
                          item =>
                            `${name(item.character)} ${item.kind === "told" ? "услышал от " + name(item.source) : "увидел"} в «${placeName(item.place)}»: ${item.fact}`,
                        )
                        .join("; ")}
                    </small>
                  )}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <small>События мира ещё не записаны.</small>
        )}

        {author && (
          <>
            <h3>Ожидающие закадровые события</h3>
            {author.pending_events.length ? (
              <ul className="st-knowledge-list">
                {author.pending_events.map((event, index) => (
                  <li key={index}>
                    <span>
                      <b>
                        «{placeName(event.place)}» · на {event.due} мин.
                      </b>{" "}
                      {event.premise}
                      {event.outcome && <small>Исход: {event.outcome}</small>}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <small>Очередь пуста.</small>
            )}

            <h3>Разрешённые события мира</h3>
            {Object.keys(author.resolved_events).length ? (
              <ul className="st-knowledge-list">
                {Object.entries(author.resolved_events).map(([key, outcome]) => (
                  <li key={key}>
                    <span>
                      <b>{key}</b>
                      <small>{outcome}</small>
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <small>Закадровые исходы ещё не закреплены.</small>
            )}

            <h3>Запланированные мировые события</h3>
            {author.scheduled_events.length ? (
              <ul className="st-knowledge-list">
                {author.scheduled_events.map(event => (
                  <li key={event.key}>
                    <span>
                      <b>{event.key}</b>
                      <small>
                        «{event.place_name}» · на {event.due} мин.
                      </small>
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <small>У мира нет закадровых событий.</small>
            )}
          </>
        )}
      </section>

      <section className="st-card">
        <div className="st-row-between">
          <h2>Цели и принципы NPC</h2>
          <span className="st-pill">{npcs.length}</span>
        </div>
        {npcs.length ? (
          <ul className="st-knowledge-list">
            {npcs.map(card => (
              <li key={card.id}>
                <span>
                  <b>{card.name}</b>
                  <small>Цели: {card.goals || "—"}</small>
                  <small>Принципы: {card.principles || "—"}</small>
                </span>
                <button
                  type="button"
                  className="st-icon-btn"
                  aria-label={"Редактировать · " + card.name}
                  disabled={busy}
                  onClick={() => onEditCard(card)}
                >
                  <IconEdit size={14} />
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <small>В мире пока нет NPC.</small>
        )}
      </section>

      <section className="st-card">
        <div className="st-row-between">
          <h2>
            <IconBook size={16} /> Знания персонажей
          </h2>
          <span className="st-pill">{scene.knowledge.length}</span>
        </div>
        {characters.map(id => (
          <div key={id} className="st-knowledge-box">
            <div className="st-row-between">
              <small>
                {name(id)} <span className="st-pill">{knowledge.get(id)?.length ?? 0}</span>
              </small>
            </div>
            {knowledge.get(id)?.length ? (
              <ul className="st-knowledge-list">
                {knowledge.get(id)!.map(entry => (
                  <li key={entry.id}>
                    <span>
                      {entry.fact}
                      <small>Источник: {name(entry.source)}</small>
                    </span>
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
            ) : (
              <small>Записей нет.</small>
            )}
          </div>
        ))}
        <form
          className="st-knowledge-form"
          onSubmit={async e => {
            e.preventDefault();
            if (!fact.trim() || busy) return;
            if (await onAddKnowledge(character, fact.trim())) setFact("");
          }}
        >
          <select
            aria-label="Персонаж для записи знания"
            value={character}
            disabled={busy}
            onChange={e => setCharacter(e.target.value)}
          >
            {characters.map(id => (
              <option key={id} value={id}>
                {name(id)}
              </option>
            ))}
          </select>
          <input
            maxLength={1000}
            placeholder="Новый факт…"
            disabled={busy}
            value={fact}
            onChange={e => setFact(e.target.value)}
          />
          <button type="submit" disabled={busy || !fact.trim()}>
            <IconPlus size={14} />
            <span>Записать</span>
          </button>
        </form>
      </section>

      <section className="st-card">
        <h2>
          <IconPin size={16} /> Инвентарь и отношения
        </h2>
        <small>Предметы и связи редактируются в отдельных разделах и относятся к открытому прохождению.</small>
        <div className="tools">
          <button type="button" className="st-btn-ghost" disabled={busy} onClick={onOpenItems}>
            <IconItems size={15} />
            <span>Предметы</span>
          </button>
          <button type="button" className="st-btn-ghost" disabled={busy} onClick={onOpenRelationships}>
            <IconRelationships size={15} />
            <span>Отношения</span>
          </button>
        </div>
      </section>
    </div>
  );
}

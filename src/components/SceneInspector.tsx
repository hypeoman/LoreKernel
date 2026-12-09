import type { ReactNode } from "react";
import type { Card, Scene } from "../types";
import {
  IconChat,
  IconChevronRight,
  IconClock,
  IconClose,
  IconEdit,
  IconItems,
  IconPin,
  IconScene,
  IconSearch,
} from "./Icons";

function renderChoiceIcon(choice: string) {
  const lower = choice.toLocaleLowerCase();
  if (lower.startsWith("поговорить") || lower.startsWith("спросить")) return <IconChat size={14} />;
  if (lower.startsWith("осмотреться") || lower.startsWith("осмотреть")) return <IconSearch size={14} />;
  if (lower.startsWith("передать") || lower.startsWith("положить") || lower.startsWith("взять")) {
    return <IconItems size={14} />;
  }
  if (lower.startsWith("идти") || lower.startsWith("перейти")) return <IconPin size={14} />;
  return <IconChevronRight size={14} />;
}

export function SceneInspector({
  scene,
  busy,
  hasPreview,
  errorNotice,
  onManageItems,
  onChoose,
  onClose,
  onEditCharacter,
}: {
  scene: Scene | null;
  busy: boolean;
  hasPreview: boolean;
  errorNotice: ReactNode;
  onManageItems: () => void;
  onChoose: (choice: string) => void;
  onClose?: () => void;
  onEditCharacter?: (card: Card) => void;
}) {
  return (
    <aside
      id="right-drawer"
      className="inspector st-drawer st-drawer-right"
      aria-label="Сцена"
    >
      <div className="st-drawer-head">
        <div>
          <IconScene size={17} />
          <h2>Сцена</h2>
        </div>
        {onClose && (
          <button
            type="button"
            className="st-icon-btn"
            aria-label="Скрыть панель сцены"
            onClick={onClose}
          >
            <IconClose size={16} />
          </button>
        )}
      </div>
      <div className="scene-error">{errorNotice}</div>
      {scene && (
        <section className="st-scene-block location">
          <div className="st-scene-location-head">
            <h3>
              <IconPin size={16} />
              <span>{scene.place}</span>
            </h3>
            <p className="st-pill">
              <IconClock size={13} />
              <span>Игровое время — {scene.minutes} мин.</span>
            </p>
          </div>
          <div className="st-scene-section">
            <div className="st-row-between">
              <h2>Инвентарь ({scene.player_name})</h2>
              <button
                type="button"
                className="st-btn-ghost st-btn-xs"
                disabled={busy}
                onClick={onManageItems}
              >
                <IconItems size={13} />
                <span>Управление</span>
              </button>
            </div>
            <div className="st-scene-tags" aria-live="polite">
              {(scene.cast[scene.player_name] ?? []).length > 0 ? (
                (scene.cast[scene.player_name] ?? []).map((item, idx) => (
                  <span key={item + "-" + idx} className="st-pill">
                    {item}
                  </span>
                ))
              ) : (
                <small>Пусто</small>
              )}
            </div>
          </div>
          <div className="st-scene-section">
            <h2>На земле</h2>
            <p className="st-scene-ground">{scene.ground.join(", ") || "Ничего нет"}</p>
          </div>
          {scene.choices.length > 0 && (
            <div className="st-scene-section">
              <h2>Действия</h2>
              <div className="st-choices" role="group" aria-label="Действия в сцене">
                {scene.choices.map(choice => (
                  <button
                    key={choice}
                    type="button"
                    className="st-choice-btn"
                    disabled={busy || hasPreview}
                    onClick={() => onChoose(choice)}
                  >
                    <span className="st-choice-icon" aria-hidden="true">
                      {renderChoiceIcon(choice)}
                    </span>
                    <span className="st-choice-label">{choice}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </section>
      )}
      <section className="st-cast-section">
        <h2>Персонажи</h2>
        {scene ? (
          <>
            {scene.cards
              .filter(person => person.name in scene.cast)
              .map(person => {
                const items = scene.cast[person.name] ?? [];
                return (
                  <details key={person.id} open className="character st-char-card">
                    <summary>
                      {person.portrait_url ? (
                        <img
                          src={person.portrait_url}
                          alt={person.name}
                          className="avatar avatar-img"
                        />
                      ) : (
                        <span
                          aria-hidden="true"
                          className={"avatar" + (person.id === "player" ? " player" : "")}
                        >
                          {person.name.slice(0, 1).toUpperCase()}
                        </span>
                      )}
                      <b>{person.name}</b>
                      {onEditCharacter && (
                        <button
                          type="button"
                          className="st-icon-btn"
                          disabled={busy}
                          aria-label={"Редактировать · " + person.name}
                          onClick={e => {
                            e.preventDefault();
                            e.stopPropagation();
                            onEditCharacter(person);
                          }}
                        >
                          <IconEdit size={14} />
                        </button>
                      )}
                    </summary>
                    {person.description && (
                      <p className="portrait-text">{person.description}</p>
                    )}
                    {person.id !== "player" && items.length > 0 && (
                      <div>
                        <small>При себе:</small>
                        <div>
                          {items.map((item, idx) => (
                            <span key={item + "-" + idx} className="st-pill">
                              {item}
                            </span>
                          ))}
                        </div>
                      </div>
                    )}
                  </details>
                );
              })}
          </>
        ) : (
          <small>Начните прохождение, чтобы открыть карточки персонажей.</small>
        )}
      </section>
    </aside>
  );
}

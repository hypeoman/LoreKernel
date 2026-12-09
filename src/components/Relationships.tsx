import { useState } from "react";
import type { RelationshipEdit, Scene } from "../types";
import { IconCheck, IconRelationships, IconTrash } from "./Icons";

export function Relationships({
  scene,
  busy,
  save,
}: {
  scene: Scene;
  busy: boolean;
  save: (edit: RelationshipEdit) => Promise<boolean>;
}) {
  const [source, setSource] = useState(scene.cards[0]?.id ?? "");
  const [target, setTarget] = useState(scene.cards[1]?.id ?? scene.cards[0]?.id ?? "");
  const edge = scene.relationships.find(link => link.source === source && link.target === target);
  const names = Object.fromEntries(scene.cards.map(card => [card.id, card.name]));
  const nodes = scene.cards.map((card, index) => {
    const angle = (index * 2 * Math.PI) / Math.max(1, scene.cards.length) - Math.PI / 2;
    return {
      ...card,
      x: 50 + 30 * Math.cos(angle),
      y: 50 + 30 * Math.sin(angle),
    };
  });

  const nodeMap = new Map(nodes.map(node => [node.id, node]));
  const sortedLinks = [...scene.relationships].sort((a, b) => {
    const aSel = a === edge ? 1 : 0;
    const bSel = b === edge ? 1 : 0;
    return aSel - bSel;
  });

  return (
    <div className="management-columns relationship-layout st-split-panel">
      <section className="st-card">
        <div className="st-card-head">
          <h2 className="st-card-title">
            <IconRelationships size={17} />
            Карта связей
          </h2>
          <span className="st-pill">{scene.relationships.length}</span>
        </div>
        <div className="relationship-map" role="group" aria-label="Граф отношений">
          <svg
            viewBox="0 0 300 300"
            aria-hidden="true"
            className="relationship-map-svg"
          >
            <defs>
              <marker
                id="rel-arrow-default"
                viewBox="0 0 10 10"
                refX="8.5"
                refY="5"
                markerWidth="6.5"
                markerHeight="6.5"
                orient="auto-start-reverse"
              >
                <path d="M 0 1.2 L 9 5 L 0 8.8 z" fill="var(--SmartThemeMutedColor)" />
              </marker>
              <marker
                id="rel-arrow-selected"
                viewBox="0 0 10 10"
                refX="8.5"
                refY="5"
                markerWidth="7.5"
                markerHeight="7.5"
                orient="auto-start-reverse"
              >
                <path d="M 0 1 L 9.5 5 L 0 9 z" fill="var(--st-accent)" />
              </marker>
            </defs>
            <circle
              cx="150"
              cy="150"
              r="90"
              fill="none"
              stroke="var(--SmartThemeBorderColor)"
              strokeWidth="1"
              strokeDasharray="3 5"
              opacity={0.55}
            />
            {sortedLinks.map(link => {
              const from = nodeMap.get(link.source);
              const to = nodeMap.get(link.target);
              if (!from || !to) return null;

              const x1 = from.x * 3;
              const y1 = from.y * 3;
              const x2 = to.x * 3;
              const y2 = to.y * 3;
              const dx = x2 - x1;
              const dy = y2 - y1;
              const dist = Math.hypot(dx, dy);
              if (dist < 1) return null;

              const ux = dx / dist;
              const uy = dy / dist;
              const px = -uy;
              const py = ux;

              const hasReverse = scene.relationships.some(
                other => other.source === link.target && other.target === link.source,
              );
              const curve = hasReverse ? 20 : 8;
              const trimStart = Math.min(34, dist * 0.28);
              const trimEnd = Math.min(40, dist * 0.34);

              const sx = x1 + ux * trimStart + px * (hasReverse ? 5 : 0);
              const sy = y1 + uy * trimStart + py * (hasReverse ? 5 : 0);
              const ex = x2 - ux * trimEnd + px * (hasReverse ? 5 : 0);
              const ey = y2 - uy * trimEnd + py * (hasReverse ? 5 : 0);
              const cx = (sx + ex) / 2 + px * curve;
              const cy = (sy + ey) / 2 + py * curve;
              const isSelected = link === edge;

              return (
                <path
                  key={link.source + ":" + link.target}
                  d={`M ${sx.toFixed(1)} ${sy.toFixed(1)} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${ex.toFixed(1)} ${ey.toFixed(1)}`}
                  fill="none"
                  stroke={isSelected ? "var(--st-accent)" : "var(--SmartThemeBodyColor)"}
                  strokeOpacity={isSelected ? 0.96 : 0.38}
                  strokeWidth={isSelected ? 2.5 : 1.65}
                  strokeLinecap="round"
                  markerEnd={isSelected ? "url(#rel-arrow-selected)" : "url(#rel-arrow-default)"}
                />
              );
            })}
          </svg>
          {nodes.map(node => (
            <button
              type="button"
              key={node.id}
              style={{ left: node.x + "%", top: node.y + "%" }}
              aria-pressed={node.id === source}
              disabled={busy}
              onClick={() => {
                if (node.id === target) setTarget(source);
                setSource(node.id);
              }}
            >
              {node.name}
            </button>
          ))}
        </div>
        <ul className="management-list st-rel-list">
          {scene.relationships.map(link => (
            <li key={link.source + ":" + link.target}>
              <button
                type="button"
                aria-pressed={link === edge}
                disabled={busy}
                onClick={() => {
                  setSource(link.source);
                  setTarget(link.target);
                }}
              >
                <strong>
                  {names[link.source] ?? link.source} → {names[link.target] ?? link.target}
                </strong>
                <small>{link.label}</small>
              </button>
            </li>
          ))}
        </ul>
        {!scene.relationships.length && (
          <div className="st-empty-state">
            <IconRelationships size={20} />
            <p>Связей пока нет</p>
            <small>Нажмите на персонажа на карте или выберите пару справа, чтобы описать отношение.</small>
          </div>
        )}
      </section>
      <section className="st-card">
        <h2>{edge ? "Редактирование связи" : "Новая связь"}</h2>
        <label>
          От кого
          <select
            value={source}
            disabled={busy}
            onChange={e => {
              if (e.target.value === target) setTarget(source);
              setSource(e.target.value);
            }}
          >
            {scene.cards.map(card => (
              <option key={card.id} value={card.id}>
                {card.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          К кому
          <select value={target} disabled={busy} onChange={e => setTarget(e.target.value)}>
            {scene.cards
              .filter(card => card.id !== source)
              .map(card => (
                <option key={card.id} value={card.id}>
                  {card.name}
                </option>
              ))}
          </select>
        </label>
        <form
          key={source + ":" + target + ":" + (edge?.label ?? "")}
          onSubmit={e => {
            e.preventDefault();
            void save({
              source,
              target,
              label: String(new FormData(e.currentTarget).get("label")).trim(),
            });
          }}
        >
          <label>
            Описание связи
            <input
              name="label"
              required
              maxLength={120}
              defaultValue={edge?.label ?? ""}
              disabled={busy}
            />
          </label>
          <div className="tools">
            <button className="gold" disabled={busy}>
              <IconCheck size={16} />
              Сохранить связь
            </button>
            {edge && (
              <button
                type="button"
                className="st-btn-danger"
                disabled={busy}
                onClick={() => void save({ source, target, label: null })}
              >
                <IconTrash size={16} />
                Удалить связь
              </button>
            )}
          </div>
        </form>
      </section>
    </div>
  );
}

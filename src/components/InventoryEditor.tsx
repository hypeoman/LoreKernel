import { useState } from "react";
import type { InventoryEdit, Scene } from "../types";
import { IconCheck, IconEdit, IconItems, IconPlus, IconTrash } from "./Icons";

export function InventoryEditor({
  scene,
  busy,
  save,
}: {
  scene: Scene;
  busy: boolean;
  save: (edit: InventoryEdit) => Promise<boolean>;
}) {
  const [selected, setSelected] = useState("");
  const item = scene.inventory.find(entry => entry.id === selected);
  const owners = Object.entries(scene.holders).map(([id, name]) => (
    <option key={id} value={id}>
      {name}
    </option>
  ));

  return (
    <div className="management-columns st-split-panel">
      <section className="st-card">
        <div className="st-card-head">
          <h2 className="st-card-title">
            <IconItems size={17} />
            Все предметы
          </h2>
          <span className="st-pill">{scene.inventory.length}</span>
        </div>
        <ul className="management-list st-item-list">
          {scene.inventory.map(entry => (
            <li key={entry.id}>
              <button
                type="button"
                aria-pressed={item?.id === entry.id}
                disabled={busy}
                onClick={() => setSelected(entry.id)}
              >
                <span className="st-item-name">{entry.name}</span>
                <span className="st-item-tail">
                  <span className="st-pill">{scene.holders[entry.owner] ?? entry.owner}</span>
                  <IconEdit size={14} className="st-item-edit-hint" />
                </span>
              </button>
            </li>
          ))}
        </ul>
        {!scene.inventory.length && (
          <p className="st-empty-note">В прохождении пока нет предметов.</p>
        )}
      </section>
      <section className="st-card">
        <div className="st-card-head">
          <h2 className="st-card-title">{item ? "Редактирование предмета" : "Новый предмет"}</h2>
          {item && (
            <button
              type="button"
              className="st-btn-ghost"
              disabled={busy}
              onClick={() => setSelected("")}
            >
              <IconPlus size={15} />
              Новый предмет
            </button>
          )}
        </div>
        {!item && (
          <form
            onSubmit={async e => {
              e.preventDefault();
              const form = e.currentTarget;
              const data = new FormData(form);
              if (
                await save({
                  kind: "create",
                  name: String(data.get("name")),
                  owner: String(data.get("owner")),
                })
              ) {
                form.reset();
              }
            }}
          >
            <label>
              Название нового предмета
              <input name="name" required maxLength={100} disabled={busy} />
            </label>
            <label>
              Кому или куда добавить
              <select name="owner" defaultValue="player" disabled={busy}>
                {owners}
              </select>
            </label>
            <div className="tools">
              <button className="gold" disabled={busy}>
                <IconPlus size={16} />
                Создать предмет
              </button>
            </div>
          </form>
        )}
        {item && (
          <form
            key={item.id + ":" + item.owner + ":" + item.name}
            onSubmit={e => {
              e.preventDefault();
              const data = new FormData(e.currentTarget);
              void save({
                kind: "update",
                item: item.id,
                name: String(data.get("name")),
                owner: String(data.get("owner")),
              });
            }}
          >
            <label>
              Название
              <input
                name="name"
                defaultValue={item.name}
                required
                maxLength={100}
                disabled={busy}
              />
            </label>
            <label>
              Кому принадлежит
              <select name="owner" defaultValue={item.owner} disabled={busy}>
                {owners}
              </select>
            </label>
            <div className="tools">
              <button className="gold" disabled={busy}>
                <IconCheck size={16} />
                Сохранить предмет
              </button>
              <button
                type="button"
                className="st-btn-danger"
                disabled={busy}
                onClick={() => {
                  const warning = ["sword", "token"].includes(item.id)
                    ? " Это может закрыть переправу."
                    : "";
                  if (window.confirm(`Удалить «${item.name}» из прохождения?${warning}`)) {
                    void save({ kind: "delete", item: item.id });
                  }
                }}
              >
                <IconTrash size={16} />
                Удалить предмет
              </button>
            </div>
          </form>
        )}
      </section>
    </div>
  );
}

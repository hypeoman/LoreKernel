import { useEffect, useMemo, useRef, useState } from "react";
import { api, endpoints, normalizeMaxTokens, providerOptions, saveConnection, saveGeneration } from "../api";
import type { CatalogModel, Connection, Generation, Provider, RepairMode } from "../types";
import {
  IconCheck,
  IconChevronDown,
  IconClose,
  IconDownload,
  IconRefresh,
  IconSettings,
} from "./Icons";

const themePresets = [
  { id: "harbor-noir", label: "Обсидиан", surface: "#0f161d", accent: "#e6bf83" },
  { id: "dark-lite", label: "Ночной шифер", surface: "#14151a", accent: "#7aa2f7" },
  { id: "tavern-amber", label: "Тёплая таверна", surface: "#1a130f", accent: "#e5a45b" },
  { id: "midnight-rose", label: "Сумерки", surface: "#14101e", accent: "#c792ea" },
] as const;

const backdropModes = [
  { id: "minimal", label: "Градиент" },
  { id: "harbor-blur", label: "Мягкий фокус" },
  { id: "harbor", label: "Иллюстрация" },
] as const;

function OpenRouterModels({
  models,
  error,
  fromCache,
  selected,
  select,
  reload,
}: {
  models: CatalogModel[] | null;
  error: boolean;
  fromCache: boolean;
  selected: string;
  select: (id: string) => void;
  reload: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [searching, setSearching] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(-1);
  const containerRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listboxRef = useRef<HTMLDivElement>(null);
  const justFocused = useRef(false);
  const shouldScrollActive = useRef(false);

  const current = useMemo(
    () => models?.find(model => model.id === selected),
    [models, selected],
  );
  const displayValue = searching ? query : (current?.name ?? selected);
  const filter = searching ? query.trim().toLocaleLowerCase() : "";

  const matches = useMemo(
    () =>
      models?.filter(
        model =>
          !filter ||
          model.name.toLocaleLowerCase().includes(filter) ||
          model.id.toLocaleLowerCase().includes(filter),
      ) ?? [],
    [models, filter],
  );
  const textModels = useMemo(() => matches.filter(model => model.text), [matches]);
  const otherModels = useMemo(() => matches.filter(model => !model.text), [matches]);

  const selectableModels = useMemo(() => {
    if (!selected || current) return textModels;
    if (filter && !selected.toLocaleLowerCase().includes(filter)) return textModels;
    return [{ id: selected, name: selected, text: true }, ...textModels];
  }, [selected, current, filter, textModels]);

  function closeDropdown() {
    setOpen(false);
    setSearching(false);
    setQuery("");
  }

  function chooseModel(id: string) {
    select(id);
    closeDropdown();
  }

  useEffect(() => {
    const input = inputRef.current;
    if (!input) return;
    input.setCustomValidity(selected ? "" : "Выберите модель из списка.");
  }, [selected, displayValue]);

  useEffect(() => {
    if (!open) return;
    function handlePointerDown(event: PointerEvent) {
      if (!containerRef.current?.contains(event.target as Node)) {
        closeDropdown();
      }
    }
    document.addEventListener("pointerdown", handlePointerDown);
    return () => document.removeEventListener("pointerdown", handlePointerDown);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    if (searching) {
      shouldScrollActive.current = false;
      setActiveIndex(selectableModels.length > 0 ? 0 : -1);
      if (listboxRef.current) listboxRef.current.scrollTop = 0;
    } else {
      shouldScrollActive.current = true;
      const idx = selectableModels.findIndex(model => model.id === selected);
      setActiveIndex(idx >= 0 ? idx : selectableModels.length > 0 ? 0 : -1);
    }
  }, [open, searching, query, selectableModels, selected]);

  useEffect(() => {
    if (!open || activeIndex < 0 || !shouldScrollActive.current) return;
    shouldScrollActive.current = false;
    const activeEl = listboxRef.current?.querySelector<HTMLElement>(
      `[data-option-index="${activeIndex}"]`,
    );
    activeEl?.scrollIntoView({ block: "nearest" });
  }, [open, activeIndex]);

  const activeOptionId =
    open && activeIndex >= 0 && selectableModels[activeIndex]
      ? `openrouter-model-option-${activeIndex}`
      : undefined;

  // Without a catalog (request failed and no cache) the field stays a plain
  // input so a known model ID can always be entered by hand.
  if (!models || models.length === 0) {
    return (
      <div className="st-combobox">
        <label htmlFor="openrouter-model">Модель OpenRouter</label>
        <div className="st-combobox-control">
          <input
            id="openrouter-model"
            className="st-combobox-input"
            type="text"
            autoComplete="off"
            required
            pattern={".*\\S.*"}
            maxLength={200}
            placeholder="Введите точный ID модели, например openai/gpt-4o-mini"
            value={selected}
            onChange={event => select(event.target.value)}
          />
        </div>
        {error ? (
          <div className="tools" role="status">
            Каталог OpenRouter недоступен — введите ID модели вручную или повторите загрузку.
            <button type="button" onClick={reload}>
              <IconRefresh size={15} />
              Повторить загрузку
            </button>
          </div>
        ) : (
          <small role="status">
            Загружаем каталог OpenRouter… Пока можно ввести ID модели вручную.
          </small>
        )}
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      className="st-combobox"
      onBlur={event => {
        if (!containerRef.current?.contains(event.relatedTarget as Node | null)) {
          closeDropdown();
        }
      }}
    >
      <label htmlFor="openrouter-model">Модель OpenRouter</label>
      <div className="st-combobox-control">
        <input
          ref={inputRef}
          id="openrouter-model"
          className={
            displayValue && models
              ? "st-combobox-input has-clear"
              : "st-combobox-input"
          }
          type="text"
          role="combobox"
          aria-expanded={open}
          aria-controls="openrouter-model-listbox"
          aria-autocomplete="list"
          aria-activedescendant={activeOptionId}
          autoComplete="off"
          required
          maxLength={200}
          value={displayValue}
          placeholder="Выберите модель или введите её ID"
          onFocus={event => {
            if (!models) return;
            setOpen(true);
            if (!searching && selected) {
              event.currentTarget.select();
              justFocused.current = true;
            }
          }}
          onMouseUp={event => {
            if (justFocused.current) {
              event.preventDefault();
              justFocused.current = false;
            }
          }}
          onClick={() => {
            if (!models || open) return;
            setOpen(true);
            if (!searching && selected) {
              inputRef.current?.select();
            }
          }}
          onChange={event => {
            setSearching(true);
            setQuery(event.target.value);
            setOpen(true);
          }}
          onKeyDown={event => {
            if (!models) return;
            if (event.key === "ArrowDown") {
              event.preventDefault();
              if (!open) {
                setOpen(true);
                return;
              }
              if (selectableModels.length > 0) {
                shouldScrollActive.current = true;
                setActiveIndex(prev => (prev + 1) % selectableModels.length);
              }
            } else if (event.key === "ArrowUp") {
              event.preventDefault();
              if (!open) {
                setOpen(true);
                return;
              }
              if (selectableModels.length > 0) {
                shouldScrollActive.current = true;
                setActiveIndex(prev =>
                  prev <= 0 ? selectableModels.length - 1 : prev - 1,
                );
              }
            } else if (event.key === "Enter" && open) {
              event.preventDefault();
              const target = selectableModels[activeIndex] ?? selectableModels[0];
              if (target) chooseModel(target.id);
              else if (query.trim()) chooseModel(query.trim());
            } else if (event.key === "Escape" && open) {
              event.preventDefault();
              event.stopPropagation();
              closeDropdown();
            }
          }}
        />
        <div className="st-combobox-actions">
          {displayValue && models && (
            <button
              type="button"
              className="st-combobox-btn"
              aria-label="Очистить поиск"
              tabIndex={-1}
              onMouseDown={event => event.preventDefault()}
              onClick={() => {
                setSearching(true);
                setQuery("");
                setOpen(true);
                inputRef.current?.focus();
              }}
            >
              <IconClose size={14} />
            </button>
          )}
          <button
            type="button"
            className={open ? "st-combobox-btn is-open" : "st-combobox-btn"}
            aria-label={open ? "Скрыть список моделей" : "Показать список моделей"}
            tabIndex={-1}
            onMouseDown={event => event.preventDefault()}
            onClick={() => {
              if (open) {
                closeDropdown();
              } else {
                setSearching(false);
                setQuery("");
                setOpen(true);
                inputRef.current?.focus();
              }
            }}
          >
            <IconChevronDown size={15} />
          </button>
        </div>
        {open && models && (
          <div
            ref={listboxRef}
            id="openrouter-model-listbox"
            className="st-combobox-list"
            role="listbox"
            aria-label="Модели OpenRouter"
            onMouseDown={event => event.preventDefault()}
          >
            {selectableModels.length === 0 && otherModels.length === 0 ? (
              <div className="st-combobox-empty" role="status">
                Модели не найдены.
              </div>
            ) : (
              <>
                {selectableModels.map((model, index) => {
                  const isSelected = model.id === selected;
                  const isActive = index === activeIndex;
                  return (
                    <button
                      key={model.id}
                      id={`openrouter-model-option-${index}`}
                      type="button"
                      role="option"
                      aria-selected={isSelected}
                      data-option-index={index}
                      className={
                        "st-combobox-option" +
                        (isSelected ? " is-selected" : "") +
                        (isActive ? " is-active" : "")
                      }
                      onMouseMove={() => {
                        if (activeIndex !== index) setActiveIndex(index);
                      }}
                      onClick={() => chooseModel(model.id)}
                    >
                      <span className="st-combobox-option-text">
                        <span className="st-combobox-option-name">{model.name}</span>
                        {model.name !== model.id && (
                          <span className="st-combobox-option-id">{model.id}</span>
                        )}
                      </span>
                      {isSelected && <IconCheck size={15} />}
                    </button>
                  );
                })}
                {otherModels.length > 0 && (
                  <>
                    <div className="st-combobox-group" role="presentation">
                      Модели без текстового ответа
                    </div>
                    {otherModels.map(model => (
                      <div
                        key={model.id}
                        role="option"
                        aria-disabled="true"
                        aria-selected={false}
                        className="st-combobox-option is-disabled"
                      >
                        <span className="st-combobox-option-text">
                          <span className="st-combobox-option-name">{model.name}</span>
                          {model.name !== model.id && (
                            <span className="st-combobox-option-id">{model.id}</span>
                          )}
                        </span>
                      </div>
                    ))}
                  </>
                )}
              </>
            )}
          </div>
        )}
      </div>
      {error && (
        <div className="tools" role="status">
          {fromCache
            ? "Каталог OpenRouter недоступен, используется кэш."
            : "Не удалось загрузить каталог OpenRouter."}
          <button type="button" onClick={reload}>
            <IconRefresh size={15} />
            Повторить загрузку
          </button>
        </div>
      )}
    </div>
  );
}

export function SettingsDialog({
  large,
  onLargeChange,
  delegateEdits,
  onDelegateEdits,
  repairMode,
  onRepairModeChange,
  repairLimit,
  onRepairLimitChange,
  generation,
  connection,
  openRouterModels,
  catalogError,
  catalogFromCache,
  onReloadModels,
  onApply,
  canExport,
  onExport,
  onClose,
  theme,
  onThemeChange,
  backdrop,
  onBackdropChange,
}: {
  large: boolean;
  onLargeChange: (value: boolean) => void;
  delegateEdits: boolean;
  onDelegateEdits: (value: boolean) => void;
  repairMode: RepairMode;
  onRepairModeChange: (mode: RepairMode) => void;
  repairLimit: number;
  onRepairLimitChange: (limit: number) => void;
  generation: Generation;
  connection: Connection;
  openRouterModels: CatalogModel[] | null;
  catalogError: boolean;
  catalogFromCache: boolean;
  onReloadModels: () => void;
  onApply: (generation: Generation, connection: Connection) => void;
  canExport: boolean;
  onExport: () => void;
  onClose: () => void;
  theme?: string;
  onThemeChange?: (theme: string) => void;
  backdrop?: string;
  onBackdropChange?: (backdrop: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [editing, setEditing] = useState(generation);
  const [editingConnection, setEditingConnection] = useState(connection);
  const [connectionStatus, setConnectionStatus] = useState("");
  const [checking, setChecking] = useState(false);

  const activeTheme = theme ?? "harbor-noir";
  const activeBackdrop = backdrop ?? "minimal";

  useEffect(() => {
    dialog.current?.showModal();
  }, []);

  return (
    <dialog
      ref={dialog}
      className="st-dialog st-dialog-lg"
      aria-labelledby="settings-title"
      onClose={onClose}
    >
      <div className="st-dialog-head">
        <div className="st-dialog-title">
          <IconSettings size={19} />
          <h2 id="settings-title">Настройки чата</h2>
        </div>
        <button
          type="button"
          className="st-icon-btn"
          aria-label="Закрыть"
          onClick={() => dialog.current?.close()}
        >
          <IconClose size={18} />
        </button>
      </div>

      <div className="st-settings-grid">
        <section className="st-settings-section">
          <h3>Оформление</h3>
          {onThemeChange && (
            <div>
              <small>Тема оформления</small>
              <div className="st-theme-grid" role="group" aria-label="Тема оформления">
                {themePresets.map(preset => (
                  <button
                    key={preset.id}
                    type="button"
                    className="st-theme-chip"
                    aria-pressed={activeTheme === preset.id}
                    onClick={() => onThemeChange(preset.id)}
                  >
                    <span
                      aria-hidden="true"
                      className="st-theme-swatch"
                      style={{
                        background: `linear-gradient(135deg, ${preset.surface} 48%, ${preset.accent} 52%)`,
                      }}
                    />
                    <span>{preset.label}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
          {onBackdropChange && (
            <div>
              <small>Фон сцены</small>
              <div
                className="st-theme-grid st-theme-grid-3 st-backdrop-grid"
                role="group"
                aria-label="Фон сцены"
              >
                {backdropModes.map(mode => (
                  <button
                    key={mode.id}
                    type="button"
                    className="st-theme-chip"
                    aria-pressed={activeBackdrop === mode.id}
                    onClick={() => onBackdropChange(mode.id)}
                  >
                    {mode.label}
                  </button>
                ))}
              </div>
            </div>
          )}
          <label className="check">
            <input
              type="checkbox"
              checked={large}
              onChange={e => onLargeChange(e.target.checked)}
            />
            Крупный текст реплик
          </label>
        </section>

        <section className="st-settings-section">
          <h3>Проверка сюжета</h3>
          <label htmlFor="npc-mode">Решения NPC</label>
          <select
            id="npc-mode"
            value={editing.npc_mode}
            onChange={e => setEditing({ ...editing, npc_mode: e.target.value as Generation["npc_mode"] })}
          >
            <option value="shared">Общий рассказчик</option>
            <option value="selective">Отдельно для важных решений</option>
            <option value="individual">Отдельно для каждого действующего NPC</option>
          </select>
          <label htmlFor="output-mode">Формат ответа модели</label>
          <select
            id="output-mode"
            value={editing.output}
            onChange={e => setEditing({ ...editing, output: e.target.value as Generation["output"] })}
          >
            <option value="plain">Обычный чат с JSON в тексте</option>
            <option value="structured">Нативный структурированный вывод</option>
          </select>
          <label htmlFor="repair-mode">Сюжетные противоречия</label>
          <select
            id="repair-mode"
            value={repairMode}
            onChange={e => onRepairModeChange(e.target.value as RepairMode)}
          >
            <option value="show">Сразу показать черновик</option>
            <option value="limited">Исправлять заданное число раз</option>
            <option value="until">Исправлять до прохождения проверки</option>
          </select>
          <label><input type="checkbox" checked={delegateEdits}
            onChange={e => onDelegateEdits(e.target.checked)} /> Поручать модели согласование спорных правок истории</label>
          {repairMode === "limited" && (
            <label>
              Попытки исправления
              <input
                type="number"
                min="1"
                max="10"
                value={repairLimit}
                onChange={e => {
                  const value = e.target.valueAsNumber;
                  if (value >= 1 && value <= 10 && Number.isInteger(value)) {
                    onRepairLimitChange(value);
                  }
                }}
              />
            </label>
          )}
        </section>
      </div>

      <form
        onChange={() => setConnectionStatus("")}
        onSubmit={e => {
          e.preventDefault();
          const value = {
            ...editing,
            max_tokens: normalizeMaxTokens(editing.max_tokens),
            model: editing.model?.trim() || null,
          };
          saveGeneration(value, editingConnection);
          saveConnection(editingConnection);
          onApply(value, editingConnection);
          dialog.current?.close();
        }}
      >
        <section className="st-settings-section">
          <h3>Подключение и генерация</h3>
          <label>
            Провайдер
            <select
              aria-label="Провайдер"
              value={editingConnection.provider}
              onChange={e => {
                const provider = e.target.value as Provider;
                setEditingConnection({
                  provider,
                  base_url:
                    provider === "openrouter" || provider === "openai" ? endpoints[provider] : "",
                  api_key: "",
                });
                setEditing({ ...editing, model: null });
              }}
            >
              <option value="server">Настройки сервера</option>
              <option value="openrouter">OpenRouter</option>
              <option value="openai">OpenAI</option>
              <option value="compatible">OpenAI-совместимый API</option>
            </select>
          </label>
          {editingConnection.provider === "compatible" && (
            <label>
              Базовый URL
              <input
                type="url"
                required
                placeholder="http://localhost:11434/v1"
                value={editingConnection.base_url}
                onChange={e =>
                  setEditingConnection({ ...editingConnection, base_url: e.target.value })
                }
              />
            </label>
          )}
          {editingConnection.provider !== "server" && (
            <label>
              API-ключ
              <input
                type="password"
                autoComplete="off"
                required={editingConnection.provider !== "compatible"}
                value={editingConnection.api_key}
                onChange={e =>
                  setEditingConnection({ ...editingConnection, api_key: e.target.value.trim() })
                }
              />
            </label>
          )}
          {editingConnection.provider === "openrouter" ? (
            <OpenRouterModels
              models={openRouterModels}
              error={catalogError}
              fromCache={catalogFromCache}
              selected={editing.model ?? ""}
              select={model => {
                setConnectionStatus("");
                setEditing({ ...editing, model });
              }}
              reload={onReloadModels}
            />
          ) : (
            <label>
              ID модели
              <input
                required={editingConnection.provider !== "server"}
                pattern={".*\\S.*"}
                maxLength={200}
                value={editing.model ?? ""}
                placeholder={
                  editingConnection.provider === "server"
                    ? "Модель с сервера"
                    : "Введите точный ID модели"
                }
                onChange={e => setEditing({ ...editing, model: e.target.value })}
              />
            </label>
          )}
          <div className="parameters">
            <label>
              Температура
              <input
                type="number"
                min="0"
                max="2"
                step="0.01"
                placeholder="По умолчанию"
                value={editing.temperature ?? ""}
                onChange={e =>
                  setEditing({
                    ...editing,
                    temperature: e.target.value === "" ? null : e.target.valueAsNumber,
                  })
                }
              />
            </label>
            <label>
              Лимит токенов
              <input
                type="number"
                required
                min="32"
                max="8192"
                step="1"
                value={editing.max_tokens || ""}
                onChange={e => setEditing({ ...editing, max_tokens: Number(e.target.value) })}
              />
            </label>
          </div>
          {editingConnection.provider !== "server" && <small>Ключ хранится в этой вкладке.</small>}
          {connectionStatus && <p role="status">{connectionStatus}</p>}
        </section>

        <div className="st-dialog-actions st-dialog-actions-split">
          {canExport ? (
            <button type="button" className="st-btn-ghost" onClick={onExport}>
              <IconDownload size={16} />
              <span>Скачать историю</span>
            </button>
          ) : (
            <span />
          )}
          <div className="tools">
            <button
              type="button"
              className="st-btn-ghost"
              onClick={() => dialog.current?.close()}
            >
              Закрыть
            </button>
            <button
              type="button"
              disabled={checking}
              onClick={async e => {
                if (!e.currentTarget.form?.reportValidity()) return;
                setChecking(true);
                setConnectionStatus("Проверяем подключение…");
                try {
                  await api("/check-connection", {
                    connection: providerOptions(editingConnection),
                    generation: { ...editing, model: editing.model?.trim() || null },
                  });
                  setConnectionStatus("Модель ответила. Подключение работает.");
                } catch (e) {
                  setConnectionStatus(e instanceof Error ? e.message : "Ошибка подключения.");
                } finally {
                  setChecking(false);
                }
              }}
            >
              <IconRefresh size={16} />
              <span>Проверить</span>
            </button>
            <button className="gold" disabled={checking}>
              <IconCheck size={16} />
              <span>Применить</span>
            </button>
          </div>
        </div>
      </form>
    </dialog>
  );
}

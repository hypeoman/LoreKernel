import { useEffect, useRef, useState } from "react";
import {
  addKnowledge,
  addToCast,
  api,
  deleteKnowledge,
  fetchOpenRouterModels,
  EditConflict,
  listImportedCards,
  listPlayerCards,
  loadAuthorState,
  panels,
  providerOptions,
  readCachedOpenRouterModels,
  readConnection,
  readGeneration,
  removeFromCast,
  saveAuthorState,
  switchPlayerCard,
} from "./api";
import { AuthorPanel } from "./components/AuthorPanel";
import { CardEditor } from "./components/CardEditor";
import { CharactersPanel } from "./components/CharactersPanel";
import { ChatPanel } from "./components/ChatPanel";
import { CreateGameDialog } from "./components/CreateGameDialog";
import {
  IconArchive,
  IconAuthor,
  IconBrand,
  IconCharacters,
  IconChat,
  IconClose,
  IconItems,
  IconPlus,
  IconRelationships,
  IconScene,
  IconSettings,
  IconUser,
} from "./components/Icons";
import { EditAnswerDialog } from "./components/EditAnswerDialog";
import { InventoryEditor } from "./components/InventoryEditor";
import { PlayerCardsDialog } from "./components/PlayerCardsDialog";
import { Relationships } from "./components/Relationships";
import { SceneInspector } from "./components/SceneInspector";
import { SettingsDialog } from "./components/SettingsDialog";
import type {
  AuthorState,
  Card,
  CatalogModel,
  CreateGamePayload,
  Draft,
  Game,
  ImportedCard,
  InventoryEdit,
  Panel,
  PlayerCard,
  Relationship,
  RepairMode,
  Scene,
  Turn,
  TurnPreview,
  Usage,
} from "./types";

const emptyUsage: Usage = { attempts: 0, tokens: 0, estimated: false };
const validThemes = new Set(["harbor-noir", "dark-lite", "tavern-amber", "midnight-rose"]);
const validBackdrops = new Set(["harbor", "harbor-blur", "minimal"]);
const sectionTabs: Panel[] = ["chat", "characters", "items", "relationships", "author"];
const mobileTabs: Panel[] = ["chat", "scene", "characters", "items", "relationships", "author"];

function renderNavIcon(key: Panel) {
  switch (key) {
    case "chat":
      return <IconChat size={16} />;
    case "archive":
      return <IconArchive size={16} />;
    case "scene":
      return <IconScene size={16} />;
    case "characters":
      return <IconCharacters size={16} />;
    case "items":
      return <IconItems size={16} />;
    case "relationships":
      return <IconRelationships size={16} />;
    case "author":
      return <IconAuthor size={16} />;
  }
}

export function App() {
  const [games, setGames] = useState<Game[]>([]);
  const [scene, setScene] = useState<Scene | null>(null);
  const [author, setAuthor] = useState<AuthorState | null>(null);
  const [editing, setEditing] = useState<{ id: string; conflict?: string } | null>(null);
  const [delegateEdits, setDelegateEdits] = useState(() => localStorage.getItem("lore-delegate-edits") === "yes");
  const [card, setCard] = useState<Card | null>(null);
  const [pending, setPending] = useState("");
  const [preview, setPreview] = useState<TurnPreview | null>(null);
  const variant = preview?.variants[preview.selected];
  const [repairMode, setRepairMode] = useState<RepairMode>(() => {
    const saved = localStorage.getItem("lore-repair-mode");
    return saved === "show" || saved === "until" ? saved : "limited";
  });
  const [repairLimit, setRepairLimit] = useState(() => {
    const saved = Number(localStorage.getItem("lore-repair-attempts"));
    return Number.isInteger(saved) && saved >= 1 && saved <= 10 ? saved : 3;
  });
  const [usage, setUsage] = useState<Usage>(emptyUsage);
  const [stopping, setStopping] = useState(false);
  const stop = useRef(false);
  const request = useRef<{ id: string; key: string } | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [input, setInput] = useState("");
  const [search, setSearch] = useState("");
  const [finding, setFinding] = useState(false);
  const [panel, setPanel] = useState<Panel>("chat");
  const [large, setLarge] = useState(() => localStorage.getItem("lore-large") === "yes");
  const [theme, setTheme] = useState(() => {
    const saved = localStorage.getItem("lore-theme");
    return saved && validThemes.has(saved) ? saved : "harbor-noir";
  });
  const [backdrop, setBackdrop] = useState(() => {
    const saved = localStorage.getItem("lore-backdrop");
    return saved && validBackdrops.has(saved) ? saved : "minimal";
  });
  const [leftDrawerOpen, setLeftDrawerOpen] = useState(() => {
    const saved = localStorage.getItem("lore-left-drawer");
    if (saved === "open") return true;
    if (saved === "closed") return false;
    return typeof window !== "undefined" ? window.innerWidth >= 1280 : true;
  });
  const [rightDrawerOpen, setRightDrawerOpen] = useState(() => {
    const saved = localStorage.getItem("lore-right-drawer");
    if (saved === "open") return true;
    if (saved === "closed") return false;
    return typeof window !== "undefined" ? window.innerWidth >= 1100 : true;
  });
  const [isMobile, setIsMobile] = useState(() =>
    typeof window !== "undefined" ? window.innerWidth <= 850 : false,
  );
  const [generation, setGeneration] = useState(readGeneration);
  const [connection, setConnection] = useState(readConnection);
  const [openRouterModels, setOpenRouterModels] = useState<CatalogModel[] | null>(
    () => readCachedOpenRouterModels(),
  );
  const [catalogError, setCatalogError] = useState(false);
  const [catalogFromCache, setCatalogFromCache] = useState(false);
  const [importedCards, setImportedCards] = useState<ImportedCard[]>([]);
  const [playerCards, setPlayerCards] = useState<PlayerCard[]>([]);
  const [createOpen, setCreateOpen] = useState(false);
  const [playerCardsOpen, setPlayerCardsOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const thread = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const media = window.matchMedia("(max-width: 850px)");
    const onChange = (event: MediaQueryListEvent) => {
      setIsMobile(event.matches);
      if (!event.matches) {
        setPanel(current => {
          if (current === "archive") {
            setLeftDrawerOpen(true);
            return "chat";
          }
          if (current === "scene") {
            setRightDrawerOpen(true);
            return "chat";
          }
          return current;
        });
      }
    };
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  function handleThemeChange(next: string) {
    if (!validThemes.has(next)) return;
    setTheme(next);
    localStorage.setItem("lore-theme", next);
  }

  function handleBackdropChange(next: string) {
    if (!validBackdrops.has(next)) return;
    setBackdrop(next);
    localStorage.setItem("lore-backdrop", next);
  }

  async function loadOpenRouterModels() {
    setCatalogError(false);
    setCatalogFromCache(false);
    try {
      setOpenRouterModels(await fetchOpenRouterModels());
    } catch {
      const cached = readCachedOpenRouterModels();
      setOpenRouterModels(cached);
      setCatalogError(true);
      setCatalogFromCache(!!cached?.length);
    }
  }

  async function run(task: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await task();
      return true;
    } catch (e) {
      if (e instanceof EditConflict) setEditing({ id: e.turnId, conflict: e.message });
      else setError(e instanceof Error ? e.message : "Ошибка соединения.");
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function load(id: string) {
    const [loaded, hidden] = await Promise.all([
      api<Scene>("/" + id),
      loadAuthorState(id),
    ]);
    setScene(loaded);
    setAuthor(hidden);
    request.current = null;
    setPreview(null);
    setUsage(emptyUsage);
    setInput("");
    setSearch("");
    setFinding(false);
    setPanel("chat");
    localStorage.setItem("lore-game", id);
  }

  async function reloadImportedCards() {
    setImportedCards(await listImportedCards());
  }

  // Knowledge and relationship edits bump the scene version on the server.
  // Merging only the returned lists would leave `scene.version` stale and the
  // next draft would be rejected with 409, so the whole scene is reloaded.
  async function refreshScene(id: string) {
    const next = await api<Scene>("/" + id);
    // Guard against a stale response landing after the user switched games:
    // only merge the reload if the currently open scene is still the same one.
    setScene(current => (current && current.id === id ? next : current));
  }

  async function reloadPlayerCards() {
    setPlayerCards(await listPlayerCards());
  }

  async function initialize() {
    const [rows, cards, personas] = await Promise.all([
      api<Game[]>(""),
      listImportedCards(),
      listPlayerCards(),
    ]);
    setGames(rows);
    setImportedCards(cards);
    setPlayerCards(personas);
    const last = rows.find(g => g.id === localStorage.getItem("lore-game")) ?? rows[0];
    if (last) await load(last.id);
  }

  useEffect(() => {
    void run(initialize);
    void loadOpenRouterModels();
  }, []);

  useEffect(() => {
    if (thread.current) thread.current.scrollTop = thread.current.scrollHeight;
  }, [scene?.id, scene?.version, pending, variant?.id, panel]);

  useEffect(() => {
    if (!scene || panel !== "author") return;
    let active = true;
    loadAuthorState(scene.id)
      .then(next => {
        if (active) setAuthor(next);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [scene?.id, scene?.version, panel]);

  const currentModel =
    generation.model ||
    (connection.provider === "server" && scene?.model !== "Деморежим" ? scene?.model : "") ||
    "";

  async function send(
    choice?: string,
    edit?: InventoryEdit,
    regenerate = false,
    turn?: Turn,
    fix?: Draft,
  ) {
    if (regenerate) choice = preview?.choice;
    const replaces = turn?.id ?? (regenerate ? preview?.replaces : undefined);
    const message = edit
      ? "Редактирование инвентаря"
      : turn?.message ?? choice ?? (regenerate ? preview?.message : input.trim());
    const sceneAction = choice !== undefined;
    if (!scene || busy || !message || (preview && !regenerate)) return false;
    if (!edit && !sceneAction && !currentModel && !replaces) {
      setSettingsOpen(true);
      return false;
    }
    const options = edit
      ? { inventory_edit: edit }
      : sceneAction
        ? { scene_action: true }
        : { review: true, replaces };
    const path = "/" + scene.id;
    let activeVersion = scene.version;
    const body = { message, generation, connection: providerOptions(connection),
      reconcile: delegateEdits ? "model" : "ask", ...options };

    async function submit<T>(endpoint: string, repair?: string) {
      const requestBody = { ...body, version: activeVersion };
      const key = JSON.stringify([path, endpoint, requestBody, repair]);
      if (request.current?.key !== key) request.current = { id: crypto.randomUUID(), key };
      const result = await api<T>(path + endpoint, { ...requestBody, id: request.current.id, repair });
      request.current = null;
      return result;
    }

    stop.current = false;
    setStopping(false);
    const tally: Usage = { ...emptyUsage };
    setUsage({ ...tally });
    setPending(message);
    setSearch("");
    setFinding(false);
    if (!edit) setPanel("chat");

    const saved = await run(async () => {
      if (edit) {
        setScene(await submit<Scene>("/chat"));
        return;
      }
      const variants = [...(preview?.variants ?? [])];
      let next: Draft | undefined;
      try {
        next = await submit<Draft>("/draft", fix?.id);
        if (scene.history.some(t => t.pending_edit)) {
          const reloaded = await api<Scene>(path);
          activeVersion = reloaded.version;
          setScene(reloaded);
        }
        for (let attempt = 0; ; attempt++) {
          tally.attempts += next.calls;
          tally.tokens += next.tokens;
          tally.estimated ||= next.estimated_tokens;
          setUsage({ ...tally });
          // Auto-repair reacts to contradictions only; item-skip notices are
          // informational and must never trigger another model call.
          if (
            !next.warnings.length ||
            stop.current ||
            repairMode === "show" ||
            (repairMode === "limited" && attempt >= repairLimit)
          ) {
            break;
          }
          const previous: Draft = next;
          next = await submit<Draft>("/draft", previous.id);
          await api(path + "/cancel/" + previous.id, {});
        }
      } finally {
        if (next) {
          variants.push(next);
          setPreview({ message, choice, replaces, variants, selected: variants.length - 1 });
        }
      }
    });
    setPending("");
    return saved;
  }

  async function finishPreview(accept: boolean) {
    if (!scene || !preview || !variant || busy) return;
    await run(async () => {
      const path = "/" + scene.id;
      if (accept) {
        const result = await api<{ branch?: string }>(path + "/commit/" + variant.id, {});
        if (result.branch) {
          setGames(await api<Game[]>(""));
          await load(result.branch);
        } else {
          setScene(await api<Scene>(path));
          if (preview.choice === undefined) setInput("");
        }
      } else {
        await Promise.all(preview.variants.map(item => api(path + "/cancel/" + item.id, {})));
      }
      request.current = null;
      setPreview(null);
      setUsage(emptyUsage);
    });
  }

  function exportChat() {
    if (!scene) return;
    const lines = [scene.world, scene.name, "", scene.intro];
    for (const turn of scene.history) {
      lines.push(
        "",
        "Ход " + turn.sequence,
        (scene.player_name || "Вы") + " — " + turn.message,
        "Рассказчик — " + turn.answer,
      );
    }
    const url = URL.createObjectURL(
      new Blob([lines.join("\n")], { type: "text/plain;charset=utf-8" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = "lorekernel-" + scene.id + ".txt";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  const errorNotice = error && (
    <div className="st-alert" role="alert">
      <span className="st-alert-text">{error}</span>
      <button
        type="button"
        disabled={busy}
        onClick={() =>
          run(async () => {
            if (scene) {
              const updated = await api<Scene>("/" + scene.id);
              setScene(updated);
              if (updated.version !== scene.version) {
                request.current = null;
                setPreview(null);
              }
            } else {
              await initialize();
            }
          })
        }
      >
        Обновить
      </button>
    </div>
  );

  function setLeftDrawer(next: boolean | ((prev: boolean) => boolean)) {
    setLeftDrawerOpen(prev => {
      const value = typeof next === "function" ? next(prev) : next;
      localStorage.setItem("lore-left-drawer", value ? "open" : "closed");
      return value;
    });
  }

  function setRightDrawer(next: boolean | ((prev: boolean) => boolean)) {
    setRightDrawerOpen(prev => {
      const value = typeof next === "function" ? next(prev) : next;
      localStorage.setItem("lore-right-drawer", value ? "open" : "closed");
      return value;
    });
  }

  const managing =
    panel === "characters" ||
    panel === "items" ||
    panel === "relationships" ||
    panel === "author";

  const nameCounts = new Map<string, number>();
  for (const g of games) {
    nameCounts.set(g.name, (nameCounts.get(g.name) ?? 0) + 1);
  }

  function handleNavClick(key: Panel) {
    setError("");
    if (isMobile) {
      setPanel(key);
      return;
    }
    if (key === "archive") {
      setLeftDrawer(open => !open);
      return;
    }
    if (key === "scene") {
      if (managing) {
        setPanel("chat");
        setRightDrawer(true);
      } else {
        setRightDrawer(open => !open);
      }
      return;
    }
    if (key === "chat") {
      setPanel("chat");
      return;
    }
    if (window.innerWidth < 1280) {
      setLeftDrawer(false);
    }
    setPanel(key);
  }

  function isTabActive(key: Panel): boolean {
    if (isMobile) return panel === key;
    return panel === key;
  }

  return (
    <div
      className={"workspace" + (large ? " large" : "")}
      data-panel={panel}
      data-theme={theme}
      data-backdrop={backdrop}
      data-left-drawer={leftDrawerOpen ? "open" : "closed"}
      data-right-drawer={rightDrawerOpen && !managing ? "open" : "closed"}
    >
      <div className="st-bg" aria-hidden="true" />

      <header id="top-settings-holder" className="top st-topbar">
        <div className="st-topbar-left">
          <button
            type="button"
            className="st-icon-btn st-drawer-toggle"
            aria-label={panels.archive}
            aria-pressed={isMobile ? panel === "archive" : leftDrawerOpen}
            title={panels.archive}
            onClick={() => handleNavClick("archive")}
          >
            <IconArchive size={17} />
          </button>
          <div className="brand st-brand">
            <IconBrand size={20} className="st-brand-mark" />
            <span>LoreKernel</span>
          </div>
        </div>

        <nav className="st-top-nav game-nav" role="tablist" aria-label="Разделы прохождения">
          {sectionTabs.map(key => (
            <button
              key={key}
              type="button"
              role="tab"
              className="st-nav-btn"
              aria-selected={isTabActive(key)}
              aria-current={isTabActive(key) ? "page" : undefined}
              disabled={!scene && key !== "chat"}
              title={panels[key]}
              onClick={() => handleNavClick(key)}
            >
              {renderNavIcon(key)}
              <span className="st-nav-label">{panels[key]}</span>
            </button>
          ))}
        </nav>

        <div className="st-topbar-right">
          <button
            type="button"
            className="st-icon-btn st-settings-btn"
            aria-label="Карточки игрока"
            title={
              scene
                ? `Герой: ${scene.player_name} · Управление карточками игрока`
                : "Управление карточками игрока"
            }
            onClick={() => setPlayerCardsOpen(true)}
          >
            <IconUser size={16} />
            <span className="st-settings-label">{scene?.player_name ?? "Герой"}</span>
          </button>
          <button
            type="button"
            className="st-icon-btn st-settings-btn settings"
            aria-label="Настройки"
            title={currentModel ? `Настройки · ${currentModel}` : "Настройки · Модель не подключена"}
            onClick={() => setSettingsOpen(true)}
          >
            <span
              className={"st-status-dot " + (currentModel ? "is-online" : "is-offline")}
              aria-hidden="true"
            />
            <IconSettings size={17} />
            <span className="st-settings-label">Настройки</span>
          </button>
          <button
            type="button"
            className="st-icon-btn st-drawer-toggle st-scene-toggle"
            aria-label={panels.scene}
            aria-pressed={rightDrawerOpen && !managing}
            disabled={!scene}
            title={panels.scene}
            onClick={() => handleNavClick("scene")}
          >
            <IconScene size={17} />
          </button>
        </div>
      </header>

      <div className="st-stage">
        {leftDrawerOpen && !isMobile && (
          <button
            type="button"
            className="st-drawer-scrim"
            aria-label="Скрыть прохождения"
            tabIndex={-1}
            onClick={() => setLeftDrawer(false)}
          />
        )}

        <aside
          id="left-drawer"
          className="archive st-drawer st-drawer-left"
          aria-label="Прохождения"
        >
          <div className="st-drawer-head railTitle">
            <div className="st-drawer-title">
              <IconArchive size={16} />
              <h2>Прохождения</h2>
            </div>
            <div className="st-drawer-head-actions">
              <button
                type="button"
                className="st-icon-btn icon"
                aria-label="Новое прохождение"
                title="Новое прохождение"
                disabled={busy}
                onClick={() => setCreateOpen(true)}
              >
                <IconPlus size={16} />
              </button>
              <button
                type="button"
                className="st-icon-btn st-drawer-close"
                aria-label="Скрыть прохождения"
                title="Скрыть прохождения"
                onClick={() => {
                  if (isMobile) setPanel("chat");
                  else setLeftDrawer(false);
                }}
              >
                <IconClose size={15} />
              </button>
            </div>
          </div>

          <div className="gameList st-game-list">
            {games.map(game => {
              const isCurrent = scene?.id === game.id;
              const isDup = (nameCounts.get(game.name) ?? 0) > 1;
              const monogram = game.name.trim().slice(0, 1).toUpperCase() || "✦";
              return (
                <button
                  key={game.id}
                  type="button"
                  className="st-game-card"
                  disabled={busy}
                  aria-current={isCurrent ? "page" : undefined}
                  onClick={() => {
                    if (window.innerWidth < 1280) setLeftDrawer(false);
                    void run(() => load(game.id));
                  }}
                >
                  <span className="st-game-badge" aria-hidden="true">
                    {monogram}
                  </span>
                  <span className="st-game-info">
                    <span className="st-game-name">{game.name}</span>
                    {isCurrent && scene ? (
                      <small className="st-game-sub">
                        {scene.place ? `${scene.place} · ` : ""}
                        Ходов: {scene.history.length}
                      </small>
                    ) : isDup ? (
                      <small className="st-game-sub">ID · {game.id.slice(0, 6)}</small>
                    ) : null}
                  </span>
                </button>
              );
            })}
            {!busy && !games.length && (
              <small className="st-empty-note">Здесь появятся ваши сохранения.</small>
            )}
          </div>
        </aside>

        {managing && scene ? (
          <main id="sheld" className="management st-sheld">
            <header className="management-header st-management-head">
              <div>
                <small className="st-management-kicker">{scene.name}</small>
                <h1>{panels[panel]}</h1>
              </div>
              <button
                type="button"
                className="st-btn-ghost st-back-btn"
                onClick={() => {
                  setError("");
                  setPanel("chat");
                }}
              >
                <IconClose size={15} />
                <span>К чату</span>
              </button>
            </header>
            {errorNotice}
            <div className="st-management-body">
              {panel === "characters" && (
                <CharactersPanel
                  scene={scene}
                  busy={busy}
                  importedCards={importedCards}
                  playerCards={playerCards}
                  onEditCard={person => setCard(person)}
                  onSwitchPlayerCard={async nextId => {
                    await run(async () => {
                      setScene(await switchPlayerCard(scene.id, nextId));
                    });
                  }}
                  onOpenPlayerCards={() => setPlayerCardsOpen(true)}
                  onAddToCast={payload =>
                    run(async () => {
                      setScene(await addToCast(scene.id, payload));
                    })
                  }
                  onRemoveFromCast={async characterId => {
                    await run(async () => {
                      setScene(await removeFromCast(scene.id, characterId));
                    });
                  }}
                  onAddKnowledge={fact =>
                    run(async () => {
                      await addKnowledge(scene.id, { character: "player", fact });
                      await refreshScene(scene.id);
                    })
                  }
                  onDeleteKnowledge={async kid => {
                    await run(async () => {
                      await deleteKnowledge(scene.id, kid);
                      await refreshScene(scene.id);
                    });
                  }}
                  onReloadImportedCards={reloadImportedCards}
                />
              )}
              {panel === "items" && (
                <InventoryEditor
                  key={scene.id}
                  scene={scene}
                  busy={busy || !!preview}
                  save={edit => send(undefined, edit)}
                />
              )}
              {panel === "relationships" && (
                <Relationships
                  key={scene.id}
                  scene={scene}
                  busy={busy}
                  save={edit =>
                    run(async () => {
                      await api<Relationship[]>("/" + scene.id + "/relationships", edit);
                      await refreshScene(scene.id);
                    })
                  }
                />
              )}
              {panel === "author" && (
                <AuthorPanel
                  key={scene.id}
                  scene={scene}
                  author={author}
                  busy={busy}
                  onSaveState={(place, minutes) =>
                    run(async () => {
                      const updated = await saveAuthorState(scene.id, {
                        version: scene.version,
                        place,
                        minutes,
                      });
                      setScene(updated);
                      setAuthor(await loadAuthorState(scene.id));
                    })
                  }
                  onAddKnowledge={(character, fact) =>
                    run(async () => {
                      await addKnowledge(scene.id, { character, fact });
                      await refreshScene(scene.id);
                    })
                  }
                  onDeleteKnowledge={async kid => {
                    await run(async () => {
                      await deleteKnowledge(scene.id, kid);
                      await refreshScene(scene.id);
                    });
                  }}
                  onEditCard={person => setCard(person)}
                  onOpenItems={() => {
                    setError("");
                    setPanel("items");
                  }}
                  onOpenRelationships={() => {
                    setError("");
                    setPanel("relationships");
                  }}
                  onRefresh={async () => {
                    await run(async () => {
                      setAuthor(await loadAuthorState(scene.id));
                    });
                  }}
                />
              )}
            </div>
          </main>
        ) : (
          <ChatPanel
            scene={scene}
            busy={busy}
            pending={pending}
            preview={preview}
            input={input}
            search={search}
            finding={finding}
            currentModel={currentModel}
            repairMode={repairMode}
            usage={usage}
            stopping={stopping}
            errorNotice={errorNotice}
            threadRef={thread}
            onToggleFinding={() => {
              setFinding(!finding);
              setSearch("");
            }}
            onSearchChange={setSearch}
            onInputChange={value => {
              request.current = null;
              setInput(value);
            }}
            onSend={() => void send()}
            onEditTurn={turn => setEditing({ id: turn.id })}
            onReplayTurn={turn => void send(undefined, undefined, false, turn)}
            onSelectVariant={selected => preview && setPreview({ ...preview, selected })}
            onFinishPreview={accept => void finishPreview(accept)}
            onRegenerate={() => void send(undefined, undefined, true)}
            onRepair={draft => void send(undefined, undefined, true, undefined, draft)}
            onStopRepairs={() => {
              stop.current = true;
              setStopping(true);
            }}
            onNewGame={() => setCreateOpen(true)}
            onShowSettings={() => setSettingsOpen(true)}
          />
        )}

        {!managing && (
          <SceneInspector
            scene={scene}
            busy={busy}
            hasPreview={!!preview}
            errorNotice={errorNotice}
            onManageItems={() => {
              setError("");
              setPanel("items");
            }}
            onChoose={choice => void send(choice)}
            onClose={() => {
              if (isMobile) setPanel("chat");
              else setRightDrawer(false);
            }}
            onEditCharacter={person => setCard(person)}
          />
        )}
      </div>

      <nav className="st-mobile-tabbar" role="tablist" aria-label="Навигация">
        {mobileTabs.map(key => (
          <button
            key={key}
            type="button"
            role="tab"
            className="st-mobile-tab"
            aria-selected={panel === key}
            aria-current={panel === key ? "page" : undefined}
            disabled={!scene && key !== "chat"}
            onClick={() => handleNavClick(key)}
          >
            {renderNavIcon(key)}
            <span>{panels[key]}</span>
          </button>
        ))}
      </nav>

      {scene && editing && scene.history.some(t => t.id === editing.id) && (
        <EditAnswerDialog key={editing.id} scene={scene} turn={scene.history.find(t => t.id === editing.id)!}
          conflict={editing.conflict} options={{ generation, connection: providerOptions(connection),
            reconcile: delegateEdits ? "model" : "ask" }}
          onScene={setScene} onClose={() => setEditing(null)}
          onBranch={async id => { setGames(await api<Game[]>("")); await load(id); }} />
      )}
      {scene && card && (
        <CardEditor
          card={card}
          game={scene.id}
          places={scene.places}
          canEditPlayerName={card.id === "player" && !!scene.player_card_id}
          close={() => setCard(null)}
          saved={async () => {
            await run(async () => {
              const [updatedScene, personas] = await Promise.all([
                api<Scene>("/" + scene.id),
                listPlayerCards(),
              ]);
              setScene(updatedScene);
              setPlayerCards(personas);
            });
          }}
        />
      )}
      {createOpen && (
        <CreateGameDialog
          busy={busy}
          importedCards={importedCards}
          playerCards={playerCards}
          existingNames={games.map(g => g.name)}
          onReloadCards={reloadImportedCards}
          onClose={() => setCreateOpen(false)}
          onCreate={async (payload: CreateGamePayload) => {
            // The game is created first: a failed POST stays inside the dialog
            // with the entered data intact. Once the game exists the dialog
            // closes, so a follow-up load error is reported outside the dialog
            // and never invites a duplicate create.
            const created = await api<Game>("", payload);
            void run(async () => {
              setGames(await api<Game[]>(""));
              await load(created.id);
            });
            return true;
          }}
        />
      )}
      {playerCardsOpen && (
        <PlayerCardsDialog
          playerCards={playerCards}
          activeCardId={scene?.player_card_id ?? null}
          canSwitch={!!scene}
          busy={busy}
          onReload={async () => {
            await reloadPlayerCards();
            if (scene) {
              setScene(await api<Scene>("/" + scene.id));
            }
          }}
          onSwitch={async nextId => {
            if (!scene) return;
            await run(async () => {
              setScene(await switchPlayerCard(scene.id, nextId));
            });
          }}
          onClose={() => setPlayerCardsOpen(false)}
        />
      )}
      {settingsOpen && (
        <SettingsDialog
          large={large}
          onLargeChange={checked => {
            setLarge(checked);
            localStorage.setItem("lore-large", checked ? "yes" : "no");
          }}
          theme={theme}
          onThemeChange={handleThemeChange}
          backdrop={backdrop}
          onBackdropChange={handleBackdropChange}
          repairMode={repairMode}
          delegateEdits={delegateEdits}
          onDelegateEdits={value => {
            setDelegateEdits(value);
            localStorage.setItem("lore-delegate-edits", value ? "yes" : "no");
          }}
          onRepairModeChange={mode => {
            setRepairMode(mode);
            localStorage.setItem("lore-repair-mode", mode);
          }}
          repairLimit={repairLimit}
          onRepairLimitChange={limit => {
            setRepairLimit(limit);
            localStorage.setItem("lore-repair-attempts", String(limit));
          }}
          generation={generation}
          connection={connection}
          openRouterModels={openRouterModels}
          catalogError={catalogError}
          catalogFromCache={catalogFromCache}
          onReloadModels={() => void loadOpenRouterModels()}
          onApply={(nextGeneration, nextConnection) => {
            setGeneration(nextGeneration);
            setConnection(nextConnection);
          }}
          canExport={!!scene}
          onExport={exportChat}
          onClose={() => setSettingsOpen(false)}
        />
      )}
    </div>
  );
}

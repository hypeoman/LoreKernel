import type {
  AuthorState,
  CastAddPayload,
  CatalogModel,
  Connection,
  Generation,
  ImportedCard,
  KnowledgeEntry,
  Panel,
  PlayerCard,
  Scene,
} from "./types";

export const panels: Record<Panel, string> = {
  archive: "Прохождения",
  chat: "Чат",
  scene: "Сцена",
  characters: "Персонажи",
  items: "Предметы",
  relationships: "Отношения",
  author: "Автор",
};

export const DEFAULT_MAX_TOKENS = 1100;
export const MIN_MAX_TOKENS = 32;
export const MAX_MAX_TOKENS = 8192;

export const defaults: Generation = {
  model: null, temperature: null, max_tokens: DEFAULT_MAX_TOKENS,
  npc_mode: "selective", output: "plain",
};
export const endpoints = {
  openrouter: "https://openrouter.ai/api/v1",
  openai: "https://api.openai.com/v1",
};
export const serverConnection: Connection = { provider: "server", base_url: "", api_key: "" };

const settingsKey = "lore-generation";
const connectionKey = "lore-connection";
const catalogCacheKey = "lore-openrouter-catalog-v1";

export function readConnection(): Connection {
  try {
    const value = JSON.parse(sessionStorage.getItem(connectionKey) ?? "null");
    if (
      value &&
      ["server", "openrouter", "openai", "compatible"].includes(value.provider) &&
      typeof value.base_url === "string" &&
      typeof value.api_key === "string"
    ) {
      return value;
    }
  } catch {
    /* Missing or invalid settings use the server connection. */
  }
  return serverConnection;
}

export function saveConnection(connection: Connection): void {
  sessionStorage.setItem(connectionKey, JSON.stringify(connection));
}

export function providerOptions(connection: Connection) {
  return connection.provider === "server"
    ? null
    : { base_url: connection.base_url, api_key: connection.api_key };
}

export function normalizeMaxTokens(value: unknown): number {
  const tokens = Number(value);
  return Number.isInteger(tokens) && tokens >= MIN_MAX_TOKENS && tokens <= MAX_MAX_TOKENS
    ? tokens
    : DEFAULT_MAX_TOKENS;
}

export function readGeneration(): Generation {
  try {
    const storage = readConnection().provider === "server" ? localStorage : sessionStorage;
    const value = JSON.parse(storage.getItem(settingsKey) ?? "null");
    if (
      value &&
      (value.model === null || (typeof value.model === "string" && value.model.length <= 200)) &&
      (value.temperature === null ||
        (typeof value.temperature === "number" && value.temperature >= 0 && value.temperature <= 2)) &&
      Number.isInteger(value.max_tokens) &&
      value.max_tokens >= MIN_MAX_TOKENS &&
      value.max_tokens <= MAX_MAX_TOKENS
    ) {
      return {
        ...value,
        npc_mode: ["shared", "selective", "individual"].includes(value.npc_mode)
          ? value.npc_mode : defaults.npc_mode,
        output: ["plain", "structured"].includes(value.output)
          ? value.output : defaults.output,
      };
    }
  } catch {
    /* Older or damaged preferences fall back to server defaults. */
  }
  return defaults;
}

export function saveGeneration(generation: Generation, connection: Connection): void {
  const storage = connection.provider === "server" ? localStorage : sessionStorage;
  storage.setItem(
    settingsKey,
    JSON.stringify({ ...generation, max_tokens: normalizeMaxTokens(generation.max_tokens) }),
  );
}

export class EditConflict extends Error {
  constructor(public turnId: string, message: string) { super(message); }
}

async function parseResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let message = "Проверьте введённый текст.";
    try {
      const data = await response.json();
      if (data.detail?.kind === "edit_conflict") throw new EditConflict(data.detail.turn_id, data.detail.message);
      if (typeof data.detail === "string") {
        message = data.detail;
      } else if (Array.isArray(data.detail) && data.detail[0]?.msg) {
        message = String(data.detail[0].msg);
      }
    } catch (e) {
      if (e instanceof EditConflict) throw e;
      /* Non-JSON error body falls back to generic message. */
    }
    throw new Error(message);
  }
  return response.json();
}

export async function api<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(
    "/api/games" + path,
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
  );
  return parseResponse<T>(response);
}

async function rawApi<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  return parseResponse<T>(response);
}

export function listImportedCards(): Promise<ImportedCard[]> {
  return rawApi<ImportedCard[]>("/api/cards");
}

export function importCardFile(file: File): Promise<ImportedCard> {
  return rawApi<ImportedCard>("/api/cards/import", {
    method: "POST",
    headers: {
      "Content-Type": file.type || "application/octet-stream",
      "X-Filename": encodeURIComponent(file.name),
    },
    body: file,
  });
}

export function deleteImportedCard(cardId: string): Promise<{ id: string }> {
  return rawApi<{ id: string }>("/api/cards/" + encodeURIComponent(cardId), {
    method: "DELETE",
  });
}

export function listPlayerCards(): Promise<PlayerCard[]> {
  return rawApi<PlayerCard[]>("/api/player-cards");
}

export function createPlayerCard(data: {
  name: string;
  description: string;
  voice: string;
}): Promise<PlayerCard> {
  return rawApi<PlayerCard>("/api/player-cards", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export function editPlayerCard(
  cardId: string,
  data: { name: string; description: string; voice: string; revision: number },
): Promise<PlayerCard> {
  return rawApi<PlayerCard>("/api/player-cards/" + encodeURIComponent(cardId), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export function deletePlayerCard(cardId: string): Promise<{ id: string }> {
  return rawApi<{ id: string }>("/api/player-cards/" + encodeURIComponent(cardId), {
    method: "DELETE",
  });
}

export function switchPlayerCard(gid: string, playerCardId: string | null): Promise<Scene> {
  return api<Scene>("/" + gid + "/player-card", { player_card_id: playerCardId });
}

export function loadAuthorState(gid: string): Promise<AuthorState> {
  return rawApi<AuthorState>("/api/games/" + encodeURIComponent(gid) + "/author");
}

export function saveAuthorState(
  gid: string,
  data: { version: number; place?: string; minutes?: number },
): Promise<Scene> {
  return api<Scene>("/" + gid + "/author/state", data);
}

export function addToCast(gid: string, payload: CastAddPayload): Promise<Scene> {
  return api<Scene>("/" + gid + "/cast", payload);
}

export function removeFromCast(gid: string, characterId: string): Promise<Scene> {
  return rawApi<Scene>(
    "/api/games/" + encodeURIComponent(gid) + "/cast/" + encodeURIComponent(characterId),
    { method: "DELETE" },
  );
}

export function addKnowledge(
  gid: string,
  payload: { character?: string; fact: string; source?: string },
): Promise<KnowledgeEntry[]> {
  return api<KnowledgeEntry[]>("/" + gid + "/knowledge", payload);
}

export function deleteKnowledge(gid: string, knowledgeId: string): Promise<KnowledgeEntry[]> {
  return rawApi<KnowledgeEntry[]>(
    "/api/games/" + encodeURIComponent(gid) + "/knowledge/" + encodeURIComponent(knowledgeId),
    { method: "DELETE" },
  );
}

export function resolvePreviewMacros(text: string, userName: string, charName?: string): string {
  let result = text.replace(/\{\{user\}\}/gi, () => userName);
  if (charName) {
    result = result.replace(/\{\{char\}\}/gi, () => charName);
  }
  return result;
}

export function readCachedOpenRouterModels(): CatalogModel[] | null {
  try {
    const value = JSON.parse(localStorage.getItem(catalogCacheKey) ?? "null");
    if (!Array.isArray(value)) return null;
    const models: CatalogModel[] = value
      .filter(
        (model: unknown): model is CatalogModel =>
          !!model &&
          typeof (model as CatalogModel).id === "string" &&
          !!(model as CatalogModel).id &&
          typeof (model as CatalogModel).name === "string" &&
          !!(model as CatalogModel).name,
      )
      .map((model: CatalogModel) => ({
        id: model.id,
        name: model.name,
        text: model.text === true,
      }));
    return models.length ? models : null;
  } catch {
    /* Missing or damaged catalog cache is ignored. */
    return null;
  }
}

export function cacheOpenRouterModels(models: CatalogModel[]): void {
  try {
    const compact = models.map(model => ({
      id: model.id,
      name: model.name,
      text: model.text,
    }));
    localStorage.setItem(catalogCacheKey, JSON.stringify(compact));
  } catch {
    /* Full or unavailable storage must not break the picker. */
  }
}

export async function fetchOpenRouterModels(): Promise<CatalogModel[]> {
  const response = await fetch(endpoints.openrouter + "/models?output_modalities=all", {
    signal: AbortSignal.timeout(10000),
  });
  if (!response.ok) throw new Error("OpenRouter catalog request failed");
  const { data } = await response.json();
  const models: CatalogModel[] = data
    .filter(
      (model: CatalogModel | null) =>
        model && typeof model.id === "string" && model.id && typeof model.name === "string" && model.name,
    )
    .map((model: { id: string; name: string; architecture?: { output_modalities?: string[] } }) => ({
      id: model.id,
      name: model.name,
      text: model.architecture?.output_modalities?.includes("text") ?? false,
    }));
  if (!models.length) throw new Error("OpenRouter catalog is empty");
  models.sort((a, b) => a.name.localeCompare(b.name));
  cacheOpenRouterModels(models);
  return models;
}

export type Game = { id: string; name: string };
export type Card = {
  id: string;
  name: string;
  description: string;
  voice: string;
  raw_description?: string;
  raw_voice?: string;
  personality?: string;
  raw_personality?: string;
  goals?: string;
  principles?: string;
  raw_goals?: string;
  raw_principles?: string;
  mes_example?: string;
  raw_mes_example?: string;
  system_prompt?: string;
  raw_system_prompt?: string;
  post_history_instructions?: string;
  raw_post_history_instructions?: string;
  lorebook_entries_count?: number;
  location?: string | null;
  source_card_id?: string | null;
  portrait_url?: string | null;
  is_custom?: boolean;
  is_player?: boolean;
  revision: number;
};
export type ImportedCard = {
  id: string;
  spec: string;
  spec_version: string;
  name: string;
  description: string;
  personality: string;
  scenario: string;
  first_mes: string;
  alternate_greetings: string[];
  greetings: string[];
  mes_example: string;
  system_prompt: string;
  post_history_instructions: string;
  lorebook_entries_count: number;
  tags: string[];
  creator: string;
  creator_notes: string;
  character_version: string;
  has_portrait: boolean;
  portrait_url: string | null;
  created: string;
};
export type PlayerCard = {
  id: string;
  name: string;
  description: string;
  voice: string;
  revision: number;
  created: string;
};
export type KnowledgeEntry = {
  id: string;
  character: string;
  fact: string;
  source: string;
  created: string;
};
export type ManualNpcInput = {
  name: string;
  description: string;
  voice: string;
  personality?: string;
  location?: string | null;
};
export type CustomWorldInput = {
  world_name: string;
  intro: string;
  scenario: string;
  places: string[];
  characters: ManualNpcInput[];
  imported_card_ids: string[];
};
export type CreateGamePayload = {
  name?: string;
  world_id?: string;
  card_id?: string;
  greeting_index?: number;
  place_name?: string;
  player_card_id?: string | null;
  custom_world?: CustomWorldInput;
};
export type CastAddPayload = {
  card_id?: string;
  name?: string;
  description?: string;
  voice?: string;
  personality?: string;
  location?: string | null;
};
export type Item = { id: string; name: string; owner: string };
export type InventoryEdit =
  | { kind: "create"; name: string; owner: string }
  | { kind: "update"; item: string; name: string; owner: string }
  | { kind: "delete"; item: string };
export type Relationship = { source: string; target: string; label: string };
export type RelationshipEdit = Omit<Relationship, "label"> & { label: string | null };
export type Draft = {
  id: string;
  answer: string;
  minutes: number;
  warnings: string[];
  /** Skipped inventory items reported by the engine; informational only. */
  notices?: string[];
  blocked: boolean;
  tokens: number;
  estimated_tokens: boolean;
  calls: number;
};
export type TurnPreview = {
  message: string;
  choice?: string;
  replaces?: string;
  variants: Draft[];
  selected: number;
};
export type Turn = {
  id: string;
  sequence: number;
  pending_edit: boolean;
  message: string;
  answer: string;
  action: { kind: string; warnings?: string[]; notices?: string[] };
  model?: string | null;
};
export type RepairMode = "show" | "limited" | "until";
export type Scene = Game & {
  cards: Card[];
  cast: Record<string, string[]>;
  ground: string[];
  choices: string[];
  inventory: Item[];
  holders: Record<string, string>;
  relationships: Relationship[];
  knowledge: KnowledgeEntry[];
  world: string;
  world_id: string;
  scenario: string;
  version: number;
  minutes: number;
  place: string;
  place_id: string;
  places: Record<string, string>;
  intro: string;
  player_id: string;
  player_name: string;
  player_card_id: string | null;
  model: string;
  history: Turn[];
};
export type Panel =
  | "archive"
  | "chat"
  | "scene"
  | "characters"
  | "items"
  | "relationships"
  | "author";
export type NpcMode = "shared" | "selective" | "individual";
export type OutputMode = "plain" | "structured";
export type Generation = {
  model: string | null;
  temperature: number | null;
  max_tokens: number;
  npc_mode: NpcMode;
  output: OutputMode;
};
export type StoryObservation = {
  character: string;
  place: string;
  kind: "seen" | "told";
  source: string;
  fact: string;
};
export type StoryEvent = {
  fact: string;
  observations: StoryObservation[];
  sequence?: number;
  minute?: number;
};
export type PendingEvent = {
  place: string;
  due: number;
  premise: string;
  outcome?: string;
};
export type ScheduledEvent = {
  key: string;
  due: number;
  place: string;
  place_name: string;
};
export type AuthorState = {
  id: string;
  version: number;
  minutes: number;
  place_id: string;
  place: string;
  places: Record<string, string>;
  characters: Record<string, string>;
  story_events: StoryEvent[];
  pending_events: PendingEvent[];
  resolved_events: Record<string, string>;
  scheduled_events: ScheduledEvent[];
};
export type Provider = "server" | "openrouter" | "openai" | "compatible";
export type Connection = { provider: Provider; base_url: string; api_key: string };
export type CatalogModel = { id: string; name: string; text: boolean };
export type Usage = { attempts: number; tokens: number; estimated: boolean };

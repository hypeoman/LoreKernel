# Roleplay Engine — Concept and Implementation Plan

## 1. Project Goal

Create an alternative to SillyTavern where roleplay is based not only on message history and prompts, but also on persistent world state, individual character memories, and event simulation. The LLM interprets intentions, makes character decisions, and narrates; the backend controls world state and validates operations.

All 19 roadmap features are part of the project's target scope. The stages determine development order, not feature exclusions.

### Core Principles

- World State is the objective state of the world.
- Character Knowledge comprises an individual character's knowledge and beliefs, including mistaken ones.
- Character Intent comprises a character's goals, motives, and plans.
- The LLM proposes actions; the engine validates them and records their results.
- RAG supplements context but does not replace exact database queries.
- Narrative freedom matters more than excessive formalization: not every everyday action needs a separate mechanic.

## 2. Proposed Architecture

```mermaid
flowchart TD
    UI[Roleplay Client] --> API[Backend API]
    API --> Engine[Roleplay Engine]
    Engine --> State[World State]
    Engine --> Memory[Memory Engine]
    Engine --> Sim[Simulation Engine]
    Engine --> Context[Context Builder]
    Context --> LLM[LLM Gateway]
    LLM --> Engine
    State --> DB[(PostgreSQL)]
    Memory --> DB
    Sim --> DB
```

Proposed stack: FastAPI, SQLAlchemy 2, Alembic, PostgreSQL + pgvector, React + TypeScript, and SSE for streaming generation. The LLM Gateway supports OpenRouter, OpenAI-compatible APIs, and local models. Redis and background workers are added as needed. This is a preliminary technical choice, not a mandatory project constraint.

## 3. Stage 1 — Stateful Roleplay

The engine's foundation: chat and structured world state.

### 3.1. Chat with Multiple LLMs

- [ ] Implement a unified interface for generation providers, streaming responses, cancellation, and regeneration.
- Model settings: temperature, context limit, maximum response length, and tool calling support.
- Store messages, generation parameters, and the association between each response and its turn. Store API keys separately from history.
- Acceptance criterion: switching supported providers requires no changes to world logic; unsupported capabilities are clearly identified.

### 3.2. World and Game Session Creation

- [ ] Implement creation, editing, and saving of worlds and independent game sessions.
- A World contains the universe description, initial entities, and rules; a Session contains the state of a particular playthrough.
- Changes in one session must not affect another. The original world template is versioned.
- Acceptance criterion: two sessions in the same world evolve independently and recover after a restart.

### 3.3. Characters as Database Entities

- [ ] Store characters as objects with stable identifiers, not just prompt cards.
- Fields: name, description, biography, personality, role (player/NPC), current state, location, and additional properties.
- Separate the initial character description from mutable state. Support creation of new NPCs during the story, with duplicate checks.
- Acceptance criterion: a character retains their identity and changes regardless of chat length.

### 3.4. Locations and Movement

- [ ] Implement locations, nesting and links between them, character presence, and movement.
- A location contains a description, parent location, available transitions, and access restrictions. Distances and travel durations may be optional.
- The engine validates movement; scene context includes only relevant characters who are present.
- Acceptance criterion: an NPC who left the tavern does not participate in its scene without an explainable return or remote communication.

### 3.5. Items and Inventory

- [ ] Implement item creation, acquisition, transfer, use, and destruction.
- Separate item types from instances; store owner or location, quantity, and condition.
- Transfers are atomic. Unique items are not duplicated, and quantities cannot become negative.
- Acceptance criterion: after a sword is transferred, the new owner sees it in their inventory and the previous owner does not.

### 3.6. Tool Calling with Action Validation

- [ ] Provide the model with typed tools for reading and modifying the world.
- Examples: `get_character`, `get_inventory`, `move_character`, `transfer_item`, `create_character`, `record_event`.
- Validate the argument schema, the acting character's permissions, entity membership in the session, and game constraints.
- The model receives the operation result or an explanation of the rejection. The narrative must not claim that a rejected action succeeded.
- Free-form actions that do not require strict mechanics are recorded as narrative events.
- Acceptance criterion: retrying a request does not duplicate changes; an item that is not present cannot be transferred.

### 3.7. Event Log

- [ ] Store a chronology of significant actions and state changes.
- An Event contains an ID, session/branch, sequence number, type, participants, data, source, and timestamp. Game time is added later.
- Examples: `CharacterMoved`, `ItemTransferred`, `PromiseMade`, `CharacterLearnedFact`.
- State changes and corresponding events are committed in one transaction. Initially, a log and state snapshots are sufficient; full Event Sourcing is optional.
- Acceptance criterion: the cause of an inventory change can be identified, and a consistent state can be restored at a saved turn.

## 4. Stage 2 — Memory Engine

The goal is long-term memory without continuously including the entire history in the prompt.

### 4.1. Extracting Significant Events from Dialogue

- [ ] Extract promises, conflicts, introductions, discoveries, relationship changes, and other significant facts.
- Use structured LLM output; link extracted information to source messages and events.
- Distinguish completed actions, intentions, assumptions, and character statements. Do not treat every assertion as objective truth.
- Acceptance criterion: a promise made hundreds of messages ago is retained separately from the history.

### 4.2. Embedding Generation

- [ ] Generate vector representations of memories and world documents.
- Store them in pgvector along with the embedding model version. Support reindexing when the model changes.
- Indexing may run asynchronously; recent events are available through regular queries before indexing finishes.
- Acceptance criterion: semantically similar queries find a memory even when the words differ.

### 4.3. Individual Character Memory

- [ ] Implement working, episodic, semantic, and social memory.
- Memory contains an owner, content, related entities, source, importance, time, and confidence.
- Different NPCs may interpret the same fact differently. Correcting a belief must not erase the history of how it arose.
- Acceptance criterion: two witnesses to the same event can remember and interpret it differently.

### 4.4. Hybrid Memory Search

- [ ] Combine semantic search, full-text search, entity links, and metadata.
- First restrict results to memories available to the character and the current branch, then rank them.
- Example score: `score = ws * semantic + wr * recency + wi * importance + we * entity_match`. Weights and normalization are determined experimentally.
- Acceptance criterion: an old important promise can rank above a recent irrelevant conversation.

### 4.5. Dynamic Context Assembly

- [ ] Build context separately for each generation within a token budget.
- Include world rules, the model's role, scene state, the acting NPC's description, knowledge, goals, relevant memories, and recent messages.
- Retrieve authoritative data from the database, not vector search. Deduplicate information and retain critical constraints when reducing context.
- Acceptance criterion: a long history does not cause unbounded prompt growth; important facts are available when needed.

### 4.6. Character Knowledge Isolation

- [ ] Separate objective facts from observations, rumors, and beliefs.
- Record who witnessed an event, who received information, and from which source. Support lies, secrets, and mistaken beliefs.
- Restrict not only RAG, but also the tools available to an NPC and the entire assembled context. An omniscient narrator, if provided, receives a separate access scope.
- Acceptance criterion: an NPC does not know about an event in a locked room until they receive the information through an allowed channel.

## 5. Stage 3 — World Simulation

The goal is a world with its own dynamics and causal relationships.

### 5.1. Game Time

- [ ] Implement a World Clock, action durations, and a calendar.
- Modes: Narrative Time (the LLM proposes durations), Turn-based Time (rules determine durations), and Real-time (optional connection to real time).
- Narrative Time is proposed as the default. The engine controls time advancement and processes events in chronological order, including events generated during processing.
- Acceptance criterion: after eight hours of sleep, game time advances and events scheduled for the night occur.

### 5.2. Relationships Between NPCs

- [ ] Implement a directed social graph between all characters.
- Store a qualitative description of relationships and optional measures of trust, affection, respect, fear, and suspicion.
- Changes are linked to events and NPC knowledge. A → B need not match B → A.
- Acceptance criterion: saving a character affects their relationship with the player, and affects other NPCs only after they receive relevant information.

### 5.3. Character Goals and Plans

- [ ] Implement NPC long-term and short-term goals, priorities, needs, and action plans.
- Use a hybrid of GOAP-like planning and an LLM: the model proposes a plan, and the engine checks whether actions are available. The plan persists between turns.
- Replanning is triggered by significant events, obstacles, or goal completion, not every message.
- Acceptance criterion: an NPC independently continues searching for a missing relative and changes route after learning that a road is blocked.

### 5.4. Background Events

- [ ] Implement scheduled, random, conditional, agent-driven, and causal events.
- ScheduledEvent contains execution time, type, parameters, conditions, status, and branch identifier.
- Use a queue ordered by game time. Events can generate new events; provide a cascade limit and protection against repeated execution.
- Simulation LOD: active NPCs use the LLM, significant remote NPCs periodically plan actions, and the rest follow schedules and algorithms.
- Acceptance criterion: when the player returns, the city may have changed due to events that occurred in their absence. In normal mode, simulation advances with game time, not necessarily in real time.

### 5.5. Storyline Branching

- [ ] Implement natural story development and technical history branching.
- StoryArc stores participants, related events, unresolved conflicts, and status. Stories emerge from actions and goals, not only from a prewritten tree.
- A technical branch is created from a saved turn and inherits the state at the branching point. Time, inventories, relationships, knowledge, plans, and the event queue are restored.
- Messages, memory, and RAG respect branch boundaries: shared history before the branch is available, but events from an alternative future are not.
- Acceptance criterion: the user can replay a decision while preserving the original history; changes in the alternative branch do not leak into the original.

### 5.6. World Rules Editor

- [ ] Implement configurable mechanics and a rules editor.
- Hard Rules are enforced by the backend: item ownership, movement validity, and resource and state constraints.
- Soft Rules are interpreted by the LLM: culture, atmosphere, social norms, and behavioral traits.
- Settings: magic, mortality, economy, physiological needs, NPC autonomy, and simulation strictness.
- Support free narrative, hybrid, and strict modes. Start with JSON configuration; then add declarative rules of the form trigger → conditions → effects, without executing arbitrary user code.
- Acceptance criterion: different worlds use different rules without backend source changes; configuration is validated and versioned.

## 6. Game Turn Lifecycle

```mermaid
flowchart TD
    A[Player message] --> B[Identify intentions and entities]
    B --> C[Load state and available memory]
    C --> D[Assemble context]
    D --> E[LLM proposes actions]
    E --> F[Validate and execute against working state]
    F --> G[Advance time and simulate events]
    G --> H[Narrate action results]
    H --> I[Commit turn and events]
    I --> J[Extract and index memories]
```

Operations within a turn must remain consistent. Proposed approach: execute actions against a working state, then atomically commit the result after checking the session version. Do not keep a database transaction open during network calls to the LLM. If cancelled or interrupted, an unfinished turn must not leave partially applied changes. Streamed text is provisional until the turn is committed.

## 7. Preliminary Data Model

| Entity | Purpose |
|---|---|
| World / WorldVersion | Universe template and rules version |
| Session / Branch | Playthrough and alternative history |
| Turn / Message | Game turns and messages |
| Character | Character identity and state |
| Location / LocationLink | Locations and transitions |
| ItemType / ItemInstance | Item types and instances |
| Inventory | Item ownership |
| Event / Snapshot | Change history and state snapshots |
| Memory / Knowledge | Memories, observations, and beliefs |
| Relationship | Directed relationships |
| Goal / Plan | NPC goals and plans |
| ScheduledEvent | Background event queue |
| StoryArc | Storylines |
| WorldRule | Configuration and declarative rules |

This is a conceptual model, not a final SQL schema. All mutable data must be isolated by session and branch or use an equivalent versioning mechanism.

## 8. Cross-Cutting Requirements and Testing

- Transactional consistency, idempotency, and protection against concurrent changes to the same session.
- Reproducibility of saved states and correct response regeneration.
- Tests for knowledge leaks between NPCs and branches.
- Limits on LLM calls, tool calls, and background events per turn.
- Logging of generation duration, token usage, tool results, and errors.
- Rules tests, database integration tests, and scenario tests with a mock LLM provider.
- [ ] Verify a complete turn against live OpenRouter and OpenAI-compatible endpoints. Cover both native structured output and plain chat with JSON in the response text. For plain chat, also verify that malformed JSON leaves world state intact and allows regeneration.
- An interface for viewing and editing the world, memories, inventories, and history, subject to the information the user is allowed to see.

## 9. Development Order

1. Define the state model, session boundaries, and game turn contract.
2. Implement all Stateful Roleplay features, including the event log and versioning foundation.
3. Implement the Memory Engine and tests for knowledge isolation.
4. Implement World Simulation: time, relationships, goals, background events, branching, and the rules editor.
5. Run end-to-end scenario tests and optimize context quality, latency, and generation cost.

Branching, knowledge isolation, and game time must be considered in the data model from the first stage, even if user-facing mechanics arrive later.

## 10. Final Product Acceptance Criterion

The player interacts with the world through natural language. The world retains its state, NPCs remember their own experiences, have independent goals, and react to the consequences of events. The engine ensures consistency while the LLM preserves creative narrative freedom. All 19 roadmap items are implemented and verified through scenario tests.

This document records the concept and target requirements. Specific APIs, SQL schema, UI, and simulation parameters will be refined during design; the listed features are not yet considered implemented.

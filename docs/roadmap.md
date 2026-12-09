# План переработки LoreKernel / LoreKernel redesign roadmap

MVP — локальное однопользовательское приложение. Создаём новую схему состояния, сохраняем FastAPI, SQLAlchemy и React. «Последний паром» используем как сквозной проверочный сценарий. Миграция старых прохождений и совместная игра вне объёма MVP.

The MVP is a local, single-player application. Build a new state schema and keep FastAPI, SQLAlchemy, and React. Use “The Last Ferry” as the end-to-end test scenario. Existing playthrough migration and multiplayer are outside the MVP scope.

Отмечайте этап, когда выполнены его задачи и пройдена проверка готовности. / Check off a milestone once its tasks are complete and its acceptance check passes.

## 1. Игровой ход и состояние / Game turns and world state

- [x] **Чекпоинт 1. Ход можно переиграть с другим исходом. / Milestone 1. A turn can be regenerated with a different outcome.**
  - [x] Описать состояние мира «Последнего парома»: игровое время, текущая сцена, местоположения персонажей и предметов. Сохранять снимки состояния и варианты хода в текущем прохождении.
    Define world state for “The Last Ferry”: game time, the current scene, and character and item locations. Store state snapshots and turn variants in the current playthrough.
  - [x] Привязать версии состояния и варианты хода к ветке.
    Associate state revisions and turn variants with a branch.
  - [x] Провести свободный чат и действия сцены через общий цикл хода. В свободном чате модель может вернуть повествование, предложенные действия и оценку прошедшего времени.
    Route free-form chat and scene actions through the same turn lifecycle. In free-form chat, the model can return narration, proposed actions, and estimated elapsed game time.
  - [x] Применять изменения к рабочему состоянию. После проверки сохранять ответ, события и новое состояние одной транзакцией с проверкой версии. Выполнять вызовы модели вне транзакции.
    Apply changes to a working state. After validation, save the reply, events, and new state in one transaction with a revision check. Run model calls outside the transaction.
  - [x] Поддержать ролевой Markdown от третьего лица, с репликами в кавычках и действиями курсивом. Применять явно описанные игроком действия как авторские указания. Оставить игроку мысли, реплики и добровольные действия героя. Модель может описать неизбежные физические последствия.
    Support third-person roleplay Markdown with quoted dialogue and italicized actions. Apply actions explicitly written by the player as authorial decisions. Leave the hero's thoughts, dialogue, and voluntary actions to the player. The model may describe unavoidable physical consequences.
  - [x] Добавить предпросмотр, отмену черновика и повторную отправку без дублирования хода. До принятия свободного хода генерировать варианты из одного состояния и применять выбранный вариант.
    Support preview, draft cancellation, and retry without duplicating a turn. Before accepting a free-form turn, generate variants from the same state and apply the selected one.
  - [x] Перегенерировать уже принятый ответ из состояния до исходного ответа и применять результат выбранного варианта в новой ветке.
    Regenerate an accepted reply from the state before the original reply and apply the selected outcome in a new branch.
  - [x] Добавить три режима обработки сюжетных противоречий: показать черновик сразу, сделать заданное число попыток исправления перед показом черновика или повторять до принятия. По умолчанию делать три попытки исправления. Для повторов до принятия предусмотреть остановку и счётчик расхода токенов.
    Offer three modes for story contradictions: show the draft immediately, retry a configurable number of times before showing the draft, or retry until accepted. Default to three repair attempts. Allow the player to stop open-ended retries and see token usage.
  - [x] **Проверка готовности.** Переиграть передачу марки, выбрать другой исход и убедиться, что следующий ход использует соответствующие инвентарь и время. Проверить отмену, сбой генерации и повторную отправку.
    **Acceptance.** Regenerate the ticket handoff, select a different outcome, and verify that the next turn uses the corresponding inventory and time. Test cancellation, generation failure, and retry.
    - Проверены переигрывание сохранённой передачи марки, продолжение в новой ветке с выбранными инвентарём и временем, отмена черновика, сбой и повторная отправка. В мобильном Edge с тестовой моделью проверены три режима исправления, остановка и счётчик токенов.
      Verified regeneration of an accepted ticket handoff, continuation in the new branch with the selected inventory and time, draft cancellation, failure, and retry. Verified all three repair modes, stopping, and token tracking in mobile Edge with a mock model.

## 2. Миры, карточки и герой игрока / Worlds, cards, and the player character

- [x] **Чекпоинт 2. Мир можно начать с карточки или собрать вручную. / Milestone 2. Start a world from a card or build one manually.**
  - [x] Добавить односторонний импорт карточек SillyTavern V2 и V3 из PNG и JSON. Читать данные портрета из PNG, предпочитать V3 при наличии обеих версий и показывать понятную ошибку для повреждённых карточек.
    Add one-way import of SillyTavern V2 and V3 cards from PNG and JSON. Keep the portrait from PNG, prefer V3 when both versions are present, and show a clear error for invalid cards.
  - [x] Сохранять описание, личность, сценарий, примеры диалогов, вступления и встроенный lorebook. Применять инструкции карточки для NPC в рамках правил движка и сохранять исходные данные карточки.
    Preserve the description, personality, scenario, dialogue examples, greetings, and embedded lorebook. Apply card instructions to the NPC within the engine's rules and retain the original card data.
  - [x] Добавить создание мира из импортированной карточки с выбором вступления. В отдельном мире позволить добавлять импортированных NPC через редактор состава.
    Create a world from an imported card with a greeting picker. Allow imported NPCs to be added to a separate world through the cast editor.
  - [x] Добавить несколько редактируемых карточек игрока и переключение активной карточки. Хранить историю, инвентарь, знания и связи по идентификатору героя.
    Support multiple editable player cards and switching the active card. Store history, inventory, knowledge, and relationships under the player character's ID.
  - [x] Подставлять `{{user}}` для активного образа героя и `{{char}}` для NPC, которому принадлежит используемая карточка.
    Resolve `{{user}}` to the active player persona and `{{char}}` to the NPC whose card is being used.
  - [x] **Проверка готовности.** Импортировать Мару, начать с её вступления и добавить её в отдельный мир. Переключить карточку игрока и проверить, что история, предметы, знания и отношения героя сохранились.
    **Acceptance.** Import Mara, start from her greeting, and add her to a separate world. Switch the player card and verify that the hero keeps their history, items, knowledge, and relationships.
    - Проверены импорт карточек SillyTavern V2 и V3 из PNG (`tEXt`/`iTXt`/`zTXt`, приоритет `ccv3` над `chara`, сохранение портрета и исходных данных) и JSON, понятные ошибки для повреждённых файлов, старт мира с карточки с выбором вступления, ручная сборка мира, добавление импортированной Мары в отдельный мир через редактор состава, подстановка `{{user}}`/`{{char}}` и сохранение истории, инвентаря, знаний и отношений героя (`player`) при переключении карточек игрока (`test_milestone2.py`, сборка UI и сквозная проверка HTTP-маршрутов).
      Verified SillyTavern V2/V3 import from PNG (`tEXt`/`iTXt`/`zTXt`, `ccv3` preferred over `chara`, portrait and raw card retention) and JSON, clear errors for invalid cards, starting a world from a card with greeting selection, manual world building, adding imported Mara to a separate world via the cast editor, `{{user}}`/`{{char}}` substitution, and preserving hero (`player`) history, inventory, knowledge, and relationships when switching player cards (`test_milestone2.py`, UI build, and live HTTP smoke test).

## 3. Знания, память и решения NPC / Knowledge, memory, and NPC decisions

- [ ] **Чекпоинт 3. NPC действуют по своим знаниям и целям. / Milestone 3. NPCs act on their own knowledge and goals.**
  - [x] Хранить события мира и сведения, доступные каждому персонажу: что он видел, что ему рассказали и что он помнит. Отбирать записи lorebook с учётом их доступности персонажу.
    Store world events and what each character can access: what they saw, what they were told, and what they remember. Respect character access when selecting lorebook entries.
  - [x] Дать модели выделять важные факты из хода. Добавить поиск по предыдущим сценам для деталей, которые стали важны позже.
    Let the model identify significant facts from a turn. Search past scenes for details that become relevant later.
  - [x] Добавить цели и принципы NPC. Использовать их для реакции, когда игрок оставил её открытой.
    Give NPCs goals and principles. Use them to decide how an NPC reacts when the player leaves the reaction open.
  - [x] Реализовать три режима: общий рассказчик, отдельный вызов для NPC по необходимости и отдельный вызов для каждого действующего NPC. По умолчанию включать выборочный режим. В отдельные вызовы передавать сведения, доступные этому NPC.
    Implement three modes: one shared narrator, separate NPC calls when needed, and a separate call for every acting NPC. Default to selective calls. Limit each separate call to information available to that NPC.
  - [x] Продвигать время с принятым ходом. Определять исход закадрового события, когда он начинает влиять на сцену. Сохранять этот исход для следующих ходов.
    Advance game time when a turn is accepted. Resolve an offscreen event when its outcome begins to affect a scene. Store the outcome for later turns.
  - [x] Ограничить повествование тем, что герой может заметить или узнать. Проверить выдачу контекста для рассказчика и отдельных NPC.
    Limit narration to what the hero can notice or learn. Check the context supplied to the narrator and to individual NPCs.
  - [ ] **Проверка готовности.** Лев решает, верить ли игроку, по доступным ему сведениям. Игрок узнаёт о закадровом событии через наблюдаемое последствие. Измерить число вызовов и токены на одной сцене во всех трёх режимах.
    **Acceptance.** Lev decides whether to believe the player using information available to him. The player learns about an offscreen event through an observable consequence. Measure calls and tokens for the same scene in all three modes.

    Тест с имитацией провайдера проверяет сцену с двумя NPC. Общий режим сделал 1 вызов, выборочный 3, индивидуальный 4. Суммы 100, 225 и 250 получены из тестовых ответов. Остался прогон с реальной моделью для оценки её решений и расхода токенов.

    A mock-provider test covers the same two-NPC scene in all modes. Shared made 1 call, selective 3, and individual 4. Totals of 100, 225, and 250 use fixture token counts. A live run is still needed to evaluate model decisions and token usage.

## 4. Правки, ветвление и пересмотр / Edits, branching, and replay

- [x] **Чекпоинт 4. Старую сцену можно изменить с контролируемыми последствиями. / Milestone 4. Editing an earlier scene has predictable consequences.**
  - [x] Сохранять текстовые правки сразу. Перед следующим ходом передавать модели итоговую версию каждого изменённого ответа и применять совместимые изменения состояния.
    Save text edits immediately. Before the next turn, process the final revision of each edited reply and apply compatible state changes.
  - [x] При прямом противоречии приостанавливать ход и спрашивать игрока по умолчанию. Добавить настройку, позволяющую поручить согласование модели.
    Pause the turn and ask the player to resolve a direct contradiction by default. Allow the player to delegate reconciliation to the model.
  - [x] Дать игроку выбрать обычное сохранение, новую ветку или пересмотр продолжения. Строить ветку из состояния перед изменённым ходом и изолировать историю, время и знания каждой ветки.
    Let the player choose a regular save, a new branch, or a replay of later turns. Start a branch from the state before the edited turn and isolate each branch's history, time, and knowledge.
  - [x] Перед пересмотром показать оценку входных и выходных токенов и дождаться подтверждения. Сохранить последующие сообщения игрока и заново сгенерировать ответы движка.
    Estimate input and output tokens before replay and wait for confirmation. Preserve later player messages and regenerate the engine's replies.
  - [x] Публиковать результат пересмотра после успешной обработки. При отмене или сбое оставить исходное продолжение доступным.
    Publish the replay once it completes successfully. Keep the original continuation available if the replay is cancelled or fails.
  - [x] **Проверка готовности.** Десять правок одного ответа обрабатываются один раз. Прямой конфликт запрашивает решение. Ветки продолжаются независимо, а прерванный пересмотр сохраняет исходную историю.
    **Acceptance.** Ten edits to one reply are processed once. A direct contradiction prompts the player. Branches continue independently, and an interrupted replay preserves the original history.
    - На «Последнем пароме» проверены десять сохранений с одним согласованием, выбор игрока при конфликте, независимость веток и повторная генерация с сохранением сообщений игрока. Отмена во время последнего ответа и ошибка модели сохранили исходную историю. Все 36 тестов прошли на SQLite и PostgreSQL. В Edge с тестовой моделью пройдены сохранение с перезагрузкой страницы, разрешение конфликта, оценка токенов, отмена, подтверждение пересмотра и создание отдельной ветки.
      On “The Last Ferry”, ten saves triggered one reconciliation. Tests covered player conflict resolution, independent branches, and regenerated replies preserving player messages. Cancellation during the last reply and a model failure both preserved the original history. All 36 tests passed on SQLite and PostgreSQL. An Edge run with a mock model covered save and reload, conflict resolution, the token estimate, cancellation, confirmation, and a separate fork.

## 5. Интерфейс и сквозные проверки / Interface and end-to-end checks

- [ ] **Чекпоинт 5. MVP проходит полный сценарий в интерфейсе. / Milestone 5. The MVP completes the full scenario in the interface.**
  - [x] Подключать готовые функции к существующему чату по мере завершения этапов. Добавить выбор режимов, варианты ответа, подтверждение спорного изменения и действия с историей.
    Integrate each milestone into the existing chat as it lands. Add mode selection, reply variants, confirmation for disputed changes, and history actions.
  - [x] Добавить режим автора для просмотра и редактирования мира, памяти, инвентаря и отношений, включая скрытые сведения, знания и цели NPC.
    Add an author mode for viewing and editing the world, memories, inventories, and relationships, including hidden information and NPC knowledge and goals.
  - [x] Сохранить подключения к OpenRouter и OpenAI-совместимым API. Поддержать нативный структурированный вывод и обычный чат с JSON в тексте ответа.
    Keep OpenRouter and OpenAI-compatible connections. Support both native structured output and plain chat with JSON in the response text.
  - [ ] Пройти полный ход с реальным подключением к каждому типу API и покрыть оба режима вывода. Проверить, что некорректный JSON оставляет состояние прежним и позволяет повторить генерацию.
    Complete a turn against a live endpoint of each API type and cover both output modes. Verify that malformed JSON leaves state intact and allows regeneration.
  - [x] **Проверка готовности.** В интерфейсе импортировать карточку, начать мир, выбрать иной исход хода, увидеть его последствия, отредактировать старый ответ и продолжить в отдельной ветке. Проверить доступ к скрытым сведениям из режима автора.
    **Acceptance.** In the interface, import a card, start a world, select a different turn outcome, observe its effects, edit an earlier reply, and continue in a separate branch. Verify access to hidden information in author mode.
    - Проверено в браузере с тестовой моделью и режимом нативного структурированного вывода: импорт карточки SillyTavern V2 из JSON, старт мира с карточки и из встроенного шаблона, второй вариант ответа, «Переиграть» старого хода с продолжением в новой ветке, режим автора с редактированием места и времени, скрытыми событиями, целями NPC и добавлением/удалением знаний. Некорректный JSON блокирует черновик и сохраняет состояние (`test_milestone5.py`). Прогон на реальных эндпоинтах остаётся в пункте выше.
      Verified in the browser with a mock model and native structured output: JSON SillyTavern V2 card import, starting a world from the card and from the built-in template, a second reply variant, replaying an old turn into a new branch, and author mode with place/time editing, hidden events, NPC goals, and knowledge add/delete. Malformed JSON blocks the draft and preserves state (`test_milestone5.py`). The live-endpoint run remains in the item above.

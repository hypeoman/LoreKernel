import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { Generation, Scene, Turn } from "../types";

type Quote = { id: string; input_tokens: number; output_tokens: number; turns: number };

export function EditAnswerDialog({ scene, turn, conflict, options, onScene, onBranch, onClose }: {
  scene: Scene;
  turn: Turn;
  conflict?: string;
  options: { generation: Generation; connection: unknown; reconcile: string };
  onScene: (scene: Scene) => void;
  onBranch: (id: string) => Promise<void>;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [answer, setAnswer] = useState(turn.answer);
  const [quote, setQuote] = useState<Quote | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const path = "/" + scene.id + "/history/" + turn.id;
  const replay = "/" + scene.id + "/replay/";
  useEffect(() => { dialog.current?.showModal(); }, []);

  async function submit(action: "save" | "branch" | "estimate" | "confirm" | "keep-state") {
    setBusy(true);
    setError("");
    try {
      const edit = { answer, version: scene.version };
      if (action === "save" || action === "keep-state") {
        onScene(await api<Scene>(path + "/" + action, edit));
      } else if (action === "estimate") {
        setQuote(await api<Quote>(path + "/estimate", { ...edit, ...options }));
        return;
      } else {
        const result = action === "confirm" && quote
          ? await api<{ branch: string }>(replay + quote.id + "/confirm", options)
          : await api<{ branch: string }>(path + "/branch", { ...edit, ...options });
        await onBranch(result.branch);
      }
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось сохранить правку.");
    } finally {
      setBusy(false);
    }
  }

  async function close() {
    try {
      if (quote) await api(replay + quote.id + "/cancel", {});
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось отменить пересмотр.");
    }
  }

  return <dialog ref={dialog} className="st-dialog st-dialog-md" aria-labelledby="edit-answer-title"
    onCancel={e => { e.preventDefault(); if (!busy || quote) void close(); }}>
    <div className="st-dialog-head"><h2 id="edit-answer-title">Правка ответа · ход {turn.sequence}</h2></div>
    <div className="st-dialog-body">
      {conflict && <p role="alert">{conflict}</p>}
      <label>Ответ рассказчика
        <textarea value={answer} maxLength={32000} rows={7} disabled={busy || !!quote}
          onChange={e => setAnswer(e.target.value)} />
      </label>
      {quote && <p role="status">Пересмотр ходов: {quote.turns}. Оценка входа — {quote.input_tokens}
        {" "}токенов, оценка выхода по лимиту — {quote.output_tokens}. Результат появится в новой ветке.</p>}
      {error && <p role="alert">{error}</p>}
      <div className="st-dialog-actions tools">
        {quote ? <button className="gold" disabled={busy} onClick={() => void submit("confirm")}>
          {busy ? "Пересмотр…" : "Подтвердить пересмотр"}
        </button> : <>
          <button className="gold" disabled={busy || !answer.trim()} onClick={() => void submit("save")}>Сохранить текст</button>
          <button disabled={busy || !answer.trim()} onClick={() => void submit("branch")}>Создать ветку</button>
          <button disabled={busy || !answer.trim()} onClick={() => void submit("estimate")}>Оценить пересмотр</button>
          {conflict && <button disabled={busy || answer !== turn.answer} onClick={() => void submit("keep-state")}>
            Оставить текст и прежнее состояние
          </button>}
        </>}
        <button disabled={busy && !quote} onClick={() => void close()}>{quote ? "Отменить пересмотр" : "Закрыть"}</button>
      </div>
    </div>
  </dialog>;
}

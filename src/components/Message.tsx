import type { ReactNode } from "react";

const ITALIC_RE = /(?<![\\*])\*([^*\n]+)\*(?!\*)/;
const QUOTE_RE = /«([^«»\n]+)»/;

function formatInline(text: string, keyPrefix: string): ReactNode {
  const parts: ReactNode[] = [];
  let remaining = text;
  let index = 0;

  while (remaining.length > 0) {
    const italicMatch = ITALIC_RE.exec(remaining);
    const quoteMatch = QUOTE_RE.exec(remaining);

    if (!italicMatch && !quoteMatch) {
      parts.push(remaining);
      break;
    }

    const useQuote =
      quoteMatch !== null &&
      (italicMatch === null || quoteMatch.index < italicMatch.index);

    if (useQuote) {
      if (quoteMatch.index > 0) {
        parts.push(remaining.slice(0, quoteMatch.index));
      }
      const key = `${keyPrefix}-q${index++}`;
      parts.push(
        <span key={key} className="mes_quote">
          «{formatInline(quoteMatch[1], key)}»
        </span>,
      );
      remaining = remaining.slice(quoteMatch.index + quoteMatch[0].length);
    } else if (italicMatch) {
      if (italicMatch.index > 0) {
        parts.push(remaining.slice(0, italicMatch.index));
      }
      const key = `${keyPrefix}-i${index++}`;
      parts.push(<em key={key}>{formatInline(italicMatch[1], key)}</em>);
      remaining = remaining.slice(italicMatch.index + italicMatch[0].length);
    }
  }

  return parts.length === 1 ? parts[0] : parts;
}

export function Message({
  player = false,
  playerName = "Вы",
  children,
  meta,
  controls,
  isDraft = false,
  isTyping = false,
  footer,
}: {
  player?: boolean;
  playerName?: string;
  children: ReactNode;
  meta?: string;
  controls?: ReactNode;
  turnNumber?: number;
  isDraft?: boolean;
  isTyping?: boolean;
  footer?: ReactNode;
}) {
  const content = typeof children === "string" ? formatInline(children, "m") : children;
  const label = player ? playerName || "Вы" : "Рассказчик";
  const initial = player ? (label.trim().slice(0, 1).toUpperCase() || "В") : "✦";

  return (
    <article
      className={
        "message mes" + (isDraft ? " mes-draft" : "") + (isTyping ? " mes-typing" : "")
      }
      data-is-user={player ? "true" : "false"}
    >
      <div className="mesAvatarWrapper">
        <span aria-hidden="true" className={"avatar " + (player ? "player" : "narrator")}>
          {initial}
        </span>
      </div>
      <div className="mes_block">
        <div className="mes_header byline">
          <b className="name_text">{label}</b>
          {meta && <small className="mes_meta">{meta}</small>}
          {controls && <div className="mes_buttons">{controls}</div>}
        </div>
        <div className="mes_text">{content}</div>
        {footer && <div className="mes_footer">{footer}</div>}
      </div>
    </article>
  );
}

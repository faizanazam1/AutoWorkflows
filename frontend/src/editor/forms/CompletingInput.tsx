import {
  type ChangeEvent,
  type KeyboardEvent,
  type SyntheticEvent,
  useEffect,
  useRef,
  useState,
} from "react";
import { activePlaceholder, suggestionsFor } from "./autocomplete";

export interface CompletingInputProps {
  id: string;
  value: string;
  onChange: (value: string | undefined) => void;
  /** The Nodes upstream of this one. Their outputs are what the author may reference. */
  ancestors: readonly string[];
  multiline?: boolean;
  required?: boolean;
  disabled?: boolean;
  onBlur?: () => void;
  onFocus?: () => void;
}

/**
 * A text field that completes `trigger` and `steps.<key>.output` inside a `{{ … }}` placeholder.
 * Outside a placeholder nothing is completed. Arrow keys move through the suggestions, Enter takes
 * one and Escape closes the list. Empty text is reported as undefined, so an optional field is
 * left out of the config.
 */
export function CompletingInput({
  id,
  value,
  onChange,
  ancestors,
  multiline = false,
  required = false,
  disabled = false,
  onBlur,
  onFocus,
}: CompletingInputProps) {
  const field = useRef<HTMLInputElement | HTMLTextAreaElement | null>(null);
  const pendingCaret = useRef<number | null>(null);
  const [caret, setCaret] = useState<number | null>(null);
  const [highlight, setHighlight] = useState(0);
  const [dismissed, setDismissed] = useState(false);

  const active = caret === null ? null : activePlaceholder(value, caret);
  const suggestions =
    active === null || dismissed ? [] : suggestionsFor(ancestors, active.token);
  const listId = `${id}-suggestions`;
  const selected = Math.min(highlight, Math.max(suggestions.length - 1, 0));

  useEffect(() => {
    if (pendingCaret.current !== null && field.current) {
      field.current.setSelectionRange(
        pendingCaret.current,
        pendingCaret.current,
      );
      pendingCaret.current = null;
    }
  });

  function update(next: string, nextCaret: number | null) {
    setCaret(nextCaret);
    setDismissed(false);
    setHighlight(0);
    onChange(next === "" ? undefined : next);
  }

  function accept(candidate: string) {
    if (active === null || caret === null) return;
    const next = value.slice(0, active.start) + candidate + value.slice(caret);
    const at = active.start + candidate.length;
    pendingCaret.current = at;
    setCaret(at);
    setDismissed(true);
    onChange(next);
  }

  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (suggestions.length === 0) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setHighlight((selected + 1) % suggestions.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setHighlight((selected - 1 + suggestions.length) % suggestions.length);
    } else if (event.key === "Enter") {
      event.preventDefault();
      accept(suggestions[selected] as string);
    } else if (event.key === "Escape") {
      setDismissed(true);
    }
  }

  const common = {
    id,
    value,
    required,
    disabled,
    "aria-autocomplete": "list" as const,
    "aria-controls": suggestions.length > 0 ? listId : undefined,
    "aria-expanded": suggestions.length > 0,
    onBlur,
    onFocus,
    onKeyDown,
    onSelect: (event: SyntheticEvent<HTMLElement>) => {
      const target = event.currentTarget as
        | HTMLInputElement
        | HTMLTextAreaElement;
      setCaret(target.selectionStart);
    },
    onChange: (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      update(event.target.value, event.target.selectionStart);
    },
  };

  return (
    <div className="aw-field">
      {multiline ? (
        <textarea
          ref={(el) => {
            field.current = el;
          }}
          rows={3}
          spellCheck={false}
          className="aw-code"
          {...common}
        />
      ) : (
        <input
          ref={(el) => {
            field.current = el;
          }}
          type="text"
          {...common}
        />
      )}
      {suggestions.length > 0 && (
        <div
          id={listId}
          role="listbox"
          aria-label="Suggestions"
          className="aw-suggestions"
        >
          {suggestions.map((candidate, index) => (
            <button
              key={candidate}
              type="button"
              role="option"
              aria-selected={index === selected}
              className={
                index === selected
                  ? "aw-suggestions__item aw-suggestions__item--on"
                  : "aw-suggestions__item"
              }
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => accept(candidate)}
            >
              {candidate}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

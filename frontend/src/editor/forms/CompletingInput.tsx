import {
  type ChangeEvent,
  type KeyboardEvent,
  type SyntheticEvent,
  useEffect,
  useRef,
  useState,
} from "react";
import { fieldClasses } from "../../components/ui/input";
import { cn } from "../../lib/cn";
import {
  activePlaceholder,
  suggestionsFor,
  type TemplateSamples,
} from "./autocomplete";

/** The wavy red underline of an invalid Expression. */
const invalidText =
  "underline decoration-danger decoration-wavy decoration-1 underline-offset-4";

export interface CompletingInputProps {
  id: string;
  value: string;
  onChange: (value: string | undefined) => void;
  /** The Nodes upstream of this one. Their outputs are what the author may reference. */
  ancestors: readonly string[];
  /** The last Run's real data: completion follows its shape. */
  samples?: TemplateSamples;
  /** Set when the text is not valid: the text is underlined, the message is read by assistive tech. */
  invalid?: boolean;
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
  samples,
  invalid = false,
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
    active === null || dismissed
      ? []
      : suggestionsFor(ancestors, active.token, samples);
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
    "aria-invalid": invalid ? true : undefined,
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
    <div className="relative grid gap-1">
      {multiline ? (
        <textarea
          ref={(el) => {
            field.current = el;
          }}
          rows={3}
          spellCheck={false}
          className={cn(
            fieldClasses,
            "min-h-20 py-2 font-mono text-[13px]",
            invalid && invalidText,
          )}
          {...common}
        />
      ) : (
        <input
          ref={(el) => {
            field.current = el;
          }}
          type="text"
          spellCheck={false}
          className={cn(fieldClasses, "h-8", invalid && invalidText)}
          {...common}
        />
      )}
      {suggestions.length > 0 && (
        <div
          id={listId}
          role="listbox"
          aria-label="Suggestions"
          className="absolute top-full right-0 left-0 z-20 mt-1 max-h-48 overflow-auto rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-pop"
        >
          {suggestions.map((candidate, index) => (
            <button
              key={candidate}
              type="button"
              role="option"
              aria-selected={index === selected}
              className={cn(
                "block w-full rounded px-2 py-1 text-left font-mono text-xs",
                index === selected && "bg-accent",
              )}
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

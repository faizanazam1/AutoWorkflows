import { Upload } from "lucide-react";
import { type ChangeEvent, useState } from "react";
import { useNavigate } from "react-router";
import { toApiError } from "../api/client";
import { useImportWorkflow } from "../api/queries/workflows";
import { Button } from "../components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "../components/ui/dialog";
import { Input, Label, Textarea } from "../components/ui/input";

interface Problem {
  title: string;
  items: string[];
}

/** Turns a failed import into a title and plain sentences the user can act on. */
export function describeImportError(error: unknown): Problem {
  const api = toApiError(error);
  const items = api.errors.map((problem) => {
    const where = problem.node_key ? `Node “${problem.node_key}”: ` : "";
    return `${where}${problem.message}`;
  });
  if (items.length === 0 && api.detail) items.push(api.detail);
  return { title: api.title, items };
}

/**
 * Import a Workflow from a file or pasted JSON. Problems the server reports (a different format
 * version, a missing Credential or Workflow) are listed in plain words. On success the new
 * Workflow opens in the editor.
 */
export function ImportDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const navigate = useNavigate();
  const importer = useImportWorkflow();
  const [text, setText] = useState("");
  const [fileName, setFileName] = useState<string | null>(null);
  const [problem, setProblem] = useState<Problem | null>(null);

  async function readFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    setFileName(file.name);
    setText(await file.text());
    setProblem(null);
  }

  function submit() {
    setProblem(null);
    let document: unknown;
    try {
      document = JSON.parse(text);
    } catch {
      setProblem({
        title: "This is not valid JSON.",
        items: [
          "Check that you copied the whole file, from the first { to the last }.",
        ],
      });
      return;
    }
    if (
      typeof document !== "object" ||
      document === null ||
      Array.isArray(document)
    ) {
      setProblem({
        title: "This is not an AutoWorkflows workflow file.",
        items: ["The file must hold one Workflow object."],
      });
      return;
    }
    importer.mutate(document as Record<string, unknown>, {
      onSuccess: (workflow) => {
        onOpenChange(false);
        navigate(`/workflows/${workflow.id}/edit`);
      },
      onError: (error) => setProblem(describeImportError(error)),
    });
  }

  function changeOpen(next: boolean) {
    if (!next) {
      setText("");
      setFileName(null);
      setProblem(null);
      importer.reset();
    }
    onOpenChange(next);
  }

  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>Import a workflow</DialogTitle>
          <DialogDescription>
            Choose an exported .json file, or paste its contents. Credentials
            are not in the file: create them first if the workflow uses them.
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-1.5">
          <Label htmlFor="import-file">Workflow file</Label>
          <div className="flex items-center gap-3">
            <Input
              id="import-file"
              type="file"
              accept="application/json,.json"
              className="h-auto py-1.5"
              onChange={(event) => void readFile(event)}
            />
            {fileName && (
              <span className="flex items-center gap-1 text-xs text-muted-foreground">
                <Upload className="size-3" /> {fileName}
              </span>
            )}
          </div>
        </div>

        <div className="flex flex-col gap-1.5">
          <Label htmlFor="import-text">Or paste the JSON</Label>
          <Textarea
            id="import-text"
            className="min-h-40"
            spellCheck={false}
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
        </div>

        {problem && (
          <div
            role="alert"
            className="rounded-lg border border-danger/30 bg-danger/10 px-3 py-2 text-sm text-danger"
          >
            <p className="font-medium">{problem.title}</p>
            {problem.items.length > 0 && (
              <ul className="mt-1 list-disc pl-5">
                {problem.items.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            )}
          </div>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={() => changeOpen(false)}>
            Cancel
          </Button>
          <Button
            disabled={text.trim() === "" || importer.isPending}
            onClick={submit}
          >
            {importer.isPending ? "Importing…" : "Import"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/**
 * The node picker: a drawer with a search box and the server's Node types grouped by category.
 * Choosing one adds it where the "+" came from (a port, an Edge, or free) and selects it.
 */
import { useMemo } from "react";
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "../../components/ui/command";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "../../components/ui/sheet";
import { addNodeToDraft } from "../addNode";
import { useCanvasUi, useCanvasUiState } from "../canvas/canvasUi";
import { NODE_ERROR_PORT } from "../graph";
import { useEditor } from "../store/EditorProvider";
import { type PickerEntry, pickerGroups } from "./nodeCatalog";

function describeSource(source: {
  kind: string;
  nodeKey?: string;
  port?: string;
  edgeId?: string;
}): string {
  if (source.kind === "port") {
    return source.port === NODE_ERROR_PORT
      ? `Runs when ${source.nodeKey} fails.`
      : `Connects to ${source.nodeKey}${source.port === "main" ? "" : ` (${source.port})`}.`;
  }
  if (source.kind === "edge")
    return "Inserted in the middle of the connection.";
  return "Choose what the next step does.";
}

export function NodePicker() {
  const { store, nodeTypes, lookup } = useEditor();
  const ui = useCanvasUi();
  const request = useCanvasUiState((state) => state.picker);
  const groups = useMemo(() => pickerGroups(nodeTypes), [nodeTypes]);

  function choose(entry: PickerEntry) {
    if (request === null) return;
    const draft = store.getState().draft;
    const result = addNodeToDraft(
      draft,
      entry.info,
      request,
      () => crypto.randomUUID(),
      (node) => [
        ...(lookup(node.type, node.type_version)?.ports ?? []),
        NODE_ERROR_PORT,
      ],
    );
    ui.closePicker();
    if (result.key === "") return;
    store.commit(result.draft, {
      selection: { nodeKeys: [result.key], edgeIds: [] },
    });
  }

  return (
    <Sheet
      open={request !== null}
      onOpenChange={(open) => {
        if (!open) ui.closePicker();
      }}
    >
      <SheetContent size="sm" className="gap-0" aria-describedby="picker-hint">
        <SheetHeader>
          <SheetTitle>Add a step</SheetTitle>
          <SheetDescription id="picker-hint">
            {request ? describeSource(request.source) : ""}
          </SheetDescription>
        </SheetHeader>
        <Command className="min-h-0 flex-1 rounded-none bg-transparent">
          <CommandInput placeholder="Search nodes" aria-label="Search nodes" />
          <CommandList className="max-h-none min-h-0 flex-1 px-2 py-2">
            <CommandEmpty>No node matches.</CommandEmpty>
            {groups.map((group) => (
              <CommandGroup key={group.category} heading={group.style.label}>
                {group.entries.map((entry) => {
                  const Icon = entry.icon;
                  return (
                    <CommandItem
                      key={entry.info.type}
                      value={`${entry.name} ${entry.info.type} ${entry.description} ${group.style.label}`}
                      onSelect={() => choose(entry)}
                      className="items-start gap-3 py-2.5"
                    >
                      <span
                        className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-xl border"
                        style={{
                          color: group.style.color,
                          borderColor: `${group.style.color}66`,
                          backgroundColor: `color-mix(in oklab, ${group.style.color} 16%, transparent)`,
                        }}
                      >
                        <Icon className="size-[18px]" aria-hidden />
                      </span>
                      <span className="min-w-0">
                        <span className="block text-sm font-medium">
                          {entry.name}
                        </span>
                        {entry.description !== "" && (
                          <span className="block text-xs text-muted-foreground">
                            {entry.description}
                          </span>
                        )}
                      </span>
                    </CommandItem>
                  );
                })}
              </CommandGroup>
            ))}
          </CommandList>
        </Command>
      </SheetContent>
    </Sheet>
  );
}

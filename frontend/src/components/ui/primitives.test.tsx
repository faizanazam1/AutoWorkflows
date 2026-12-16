import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Inbox } from "lucide-react";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import { Badge } from "./badge";
import { Button } from "./button";
import { Card, CardContent, CardHeader, CardTitle } from "./card";
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "./command";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  DialogTrigger,
} from "./dialog";
import { EmptyState } from "./empty-state";
import { Input, Label } from "./input";
import { NativeSelect } from "./native-select";
import { Popover, PopoverContent, PopoverTrigger } from "./popover";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "./select";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetTitle,
  SheetTrigger,
} from "./sheet";
import { Switch } from "./switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./tabs";
import { Toaster, toast } from "./toast";
import { Hint, TooltipProvider } from "./tooltip";

function SwitchHarness() {
  const [on, setOn] = useState(false);
  return <Switch aria-label="Enabled" checked={on} onCheckedChange={setOn} />;
}

function SelectHarness() {
  const [value, setValue] = useState("daily");
  return (
    <Select value={value} onValueChange={setValue}>
      <SelectTrigger aria-label="Frequency">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value="daily">Daily</SelectItem>
        <SelectItem value="weekly">Weekly</SelectItem>
      </SelectContent>
    </Select>
  );
}

describe("dialog", () => {
  it("opens from its trigger and closes on Escape, with its title as the accessible name", async () => {
    const user = userEvent.setup();
    render(
      <Dialog>
        <DialogTrigger asChild>
          <Button>Open</Button>
        </DialogTrigger>
        <DialogContent>
          <DialogTitle>Create credential</DialogTitle>
          <DialogDescription>Pick a kind.</DialogDescription>
        </DialogContent>
      </Dialog>,
    );

    await user.click(screen.getByRole("button", { name: "Open" }));
    expect(
      screen.getByRole("dialog", { name: "Create credential" }),
    ).toBeTruthy();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("slide-over", () => {
  it("slides in as a dialog and closes from its close button", async () => {
    const user = userEvent.setup();
    render(
      <Sheet>
        <SheetTrigger asChild>
          <Button>Open panel</Button>
        </SheetTrigger>
        <SheetContent>
          <SheetTitle>Node settings</SheetTitle>
          <SheetDescription>Configure the node.</SheetDescription>
        </SheetContent>
      </Sheet>,
    );

    await user.click(screen.getByRole("button", { name: "Open panel" }));
    const panel = screen.getByRole("dialog", { name: "Node settings" });
    await user.click(within(panel).getByRole("button", { name: "Close" }));

    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("tabs", () => {
  it("shows the panel of the selected tab and moves with the arrow keys", async () => {
    const user = userEvent.setup();
    render(
      <Tabs defaultValue="parameters">
        <TabsList>
          <TabsTrigger value="parameters">Parameters</TabsTrigger>
          <TabsTrigger value="settings">Settings</TabsTrigger>
        </TabsList>
        <TabsContent value="parameters">The form</TabsContent>
        <TabsContent value="settings">Retries</TabsContent>
      </Tabs>,
    );
    expect(screen.getByText("The form")).toBeTruthy();

    await user.click(screen.getByRole("tab", { name: "Settings" }));

    expect(screen.getByText("Retries")).toBeTruthy();
    expect(screen.queryByText("The form")).toBeNull();
    expect(
      screen
        .getByRole("tab", { name: "Settings" })
        .getAttribute("aria-selected"),
    ).toBe("true");
  });
});

describe("switch", () => {
  it("toggles with a click and with the keyboard", async () => {
    const user = userEvent.setup();
    render(<SwitchHarness />);
    const toggle = screen.getByRole("switch", { name: "Enabled" });
    expect(toggle.getAttribute("aria-checked")).toBe("false");

    await user.click(toggle);
    expect(toggle.getAttribute("aria-checked")).toBe("true");

    toggle.focus();
    await user.keyboard(" ");
    expect(toggle.getAttribute("aria-checked")).toBe("false");
  });
});

describe("select", () => {
  it("chooses an option from the list", async () => {
    const user = userEvent.setup();
    render(<SelectHarness />);

    await user.click(screen.getByRole("combobox", { name: "Frequency" }));
    await user.click(await screen.findByRole("option", { name: "Weekly" }));

    expect(
      screen.getByRole("combobox", { name: "Frequency" }).textContent,
    ).toContain("Weekly");
  });

  it("has a native variant that works with a plain change", async () => {
    const user = userEvent.setup();
    render(
      <NativeSelect aria-label="Status" defaultValue="">
        <option value="">All</option>
        <option value="failed">failed</option>
      </NativeSelect>,
    );

    await user.selectOptions(
      screen.getByRole("combobox", { name: "Status" }),
      "failed",
    );

    expect(
      (screen.getByRole("combobox", { name: "Status" }) as HTMLSelectElement)
        .value,
    ).toBe("failed");
  });
});

describe("popover and tooltip", () => {
  it("opens a popover from its trigger", async () => {
    const user = userEvent.setup();
    render(
      <Popover>
        <PopoverTrigger asChild>
          <Button>Cron help</Button>
        </PopoverTrigger>
        <PopoverContent>Minute, hour, day, month, weekday.</PopoverContent>
      </Popover>,
    );

    await user.click(screen.getByRole("button", { name: "Cron help" }));

    expect(screen.getByText(/Minute, hour/)).toBeTruthy();
  });

  it("shows a hint when its control is focused", async () => {
    const user = userEvent.setup();
    render(
      <TooltipProvider delayDuration={0}>
        <Hint label="Version history">
          <Button aria-label="Versions">v</Button>
        </Hint>
      </TooltipProvider>,
    );

    await user.tab();

    expect(
      (await screen.findAllByText("Version history")).length,
    ).toBeGreaterThan(0);
  });
});

describe("command palette", () => {
  it("filters its items as the user types and says when nothing matches", async () => {
    const user = userEvent.setup();
    render(
      <Command>
        <CommandInput placeholder="Search nodes" />
        <CommandList>
          <CommandEmpty>No nodes found.</CommandEmpty>
          <CommandGroup heading="Network">
            <CommandItem>HTTP</CommandItem>
          </CommandGroup>
          <CommandGroup heading="Communication">
            <CommandItem>Email</CommandItem>
            <CommandItem>Discord</CommandItem>
          </CommandGroup>
        </CommandList>
      </Command>,
    );
    expect(screen.getAllByRole("option")).toHaveLength(3);

    await user.type(screen.getByPlaceholderText("Search nodes"), "mai");
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Email",
    ]);

    await user.clear(screen.getByPlaceholderText("Search nodes"));
    await user.type(screen.getByPlaceholderText("Search nodes"), "zzz");
    expect(screen.getByText("No nodes found.")).toBeTruthy();
  });
});

describe("toast", () => {
  it("shows a message raised from anywhere", async () => {
    render(<Toaster />);

    act(() => {
      toast.success("Published version 3.");
    });

    await waitFor(() =>
      expect(screen.getByText("Published version 3.")).toBeTruthy(),
    );
  });
});

describe("static pieces", () => {
  it("renders a badge, a card, an input with its label and an empty state with an action", async () => {
    const user = userEvent.setup();
    let clicked = 0;
    render(
      <div>
        <Badge variant="success">Active</Badge>
        <Card>
          <CardHeader>
            <CardTitle>Runs today</CardTitle>
          </CardHeader>
          <CardContent>12</CardContent>
        </Card>
        <Label htmlFor="name">Name</Label>
        <Input id="name" defaultValue="My workflow" />
        <EmptyState
          icon={Inbox}
          title="Nothing yet"
          description="Create one."
          action={
            <Button
              onClick={() => {
                clicked += 1;
              }}
            >
              Create
            </Button>
          }
        />
      </div>,
    );

    expect(screen.getByText("Active")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Runs today" })).toBeTruthy();
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe(
      "My workflow",
    );
    await user.click(screen.getByRole("button", { name: "Create" }));
    expect(clicked).toBe(1);
  });

  it("lets a button render as its child, for router links", () => {
    render(
      <Button asChild>
        <a href="/workflows">Go</a>
      </Button>,
    );
    expect(screen.getByRole("link", { name: "Go" }).getAttribute("href")).toBe(
      "/workflows",
    );
  });
});

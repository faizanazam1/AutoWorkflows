import {
  CheckCircle2,
  Clock,
  Info,
  Monitor,
  Moon,
  Palette,
  Sun,
  TriangleAlert,
} from "lucide-react";
import { toApiError } from "../api/client";
import {
  useSetErrorWorkflow,
  useSystemQuery,
  useWorkspaceQuery,
} from "../api/queries/settings";
import { useWorkflowsQuery } from "../api/queries/workflows";
import { ErrorNote, LoadingNote, Page, PageHeader } from "../components/page";
import { Badge } from "../components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "../components/ui/card";
import { Label } from "../components/ui/input";
import { NativeSelect } from "../components/ui/native-select";
import { toast } from "../components/ui/toast";
import { cn } from "../lib/cn";
import { type ThemeChoice, useTheme } from "../theme";

export function SettingsPage() {
  return (
    <Page className="mx-0 max-w-3xl">
      <PageHeader
        title="Settings"
        description="The few settings that apply to every workflow."
      />
      <div className="grid gap-5">
        <ErrorWorkflowCard />
        <ThemeCard />
        <RetentionCard />
        <AboutCard />
      </div>
    </Page>
  );
}

function SectionTitle({
  icon: Icon,
  title,
  description,
}: {
  icon: typeof Info;
  title: string;
  description: string;
}) {
  return (
    <CardHeader>
      <CardTitle className="flex items-center gap-2">
        <Icon className="size-4 text-muted-foreground" />
        {title}
      </CardTitle>
      <CardDescription>{description}</CardDescription>
    </CardHeader>
  );
}

/** The workflow that runs when any other workflow's Run fails. Only published ones qualify. */
function ErrorWorkflowCard() {
  const workspace = useWorkspaceQuery();
  const workflows = useWorkflowsQuery();
  const save = useSetErrorWorkflow();
  const current = workspace.data?.settings.error_workflow_id ?? "";
  const options = (
    workflows.data?.pages.flatMap((page) => page.items) ?? []
  ).filter(
    (workflow) =>
      workflow.archived_at === null &&
      (workflow.active_version_id !== null || workflow.id === current),
  );

  return (
    <Card>
      <SectionTitle
        icon={TriangleAlert}
        title="Error workflow"
        description="Runs when a Run of any other workflow fails, with the failure as its payload. Only published workflows can be chosen."
      />
      <CardContent className="grid gap-2">
        {workspace.isError && (
          <ErrorNote>Could not load the settings.</ErrorNote>
        )}
        {save.isError && <ErrorNote>{toApiError(save.error).title}</ErrorNote>}
        <Label htmlFor="error-workflow">Workflow</Label>
        <div className="max-w-sm">
          <NativeSelect
            id="error-workflow"
            value={current}
            disabled={workspace.isPending || save.isPending}
            onChange={(event) =>
              save.mutate(
                event.target.value === "" ? null : event.target.value,
                {
                  onSuccess: () => toast.success("Error workflow saved."),
                },
              )
            }
          >
            <option value="">None</option>
            {options.map((workflow) => (
              <option key={workflow.id} value={workflow.id}>
                {workflow.name}
              </option>
            ))}
          </NativeSelect>
        </div>
      </CardContent>
    </Card>
  );
}

const THEMES: { value: ThemeChoice; label: string; icon: typeof Sun }[] = [
  { value: "light", label: "Light", icon: Sun },
  { value: "system", label: "System", icon: Monitor },
  { value: "dark", label: "Dark", icon: Moon },
];

function ThemeCard() {
  const { choice, setChoice } = useTheme();
  return (
    <Card>
      <SectionTitle
        icon={Palette}
        title="Theme"
        description="Dark, light, or follow your operating system. Kept in this browser."
      />
      <CardContent>
        <fieldset
          aria-label="Theme"
          className="inline-flex rounded-lg border border-border bg-background p-0.5"
        >
          {THEMES.map(({ value, label, icon: Icon }) => (
            <button
              key={value}
              type="button"
              aria-pressed={choice === value}
              onClick={() => setChoice(value)}
              className={cn(
                "flex h-8 items-center gap-2 rounded-md px-3.5 text-sm text-muted-foreground transition-colors hover:text-foreground",
                choice === value && "bg-accent text-foreground shadow-sm",
              )}
            >
              <Icon className="size-3.5" />
              {label}
            </button>
          ))}
        </fieldset>
      </CardContent>
    </Card>
  );
}

function RetentionCard() {
  return (
    <Card>
      <SectionTitle
        icon={Clock}
        title="Retention"
        description="How long finished Runs are kept before they are deleted."
      />
      <CardContent className="flex items-center gap-3 text-sm">
        <Badge variant="outline">Read-only</Badge>
        <span className="text-muted-foreground">
          The retention period is set with the RETENTION_DAYS setting and can't be
          changed from here.
        </span>
      </CardContent>
    </Card>
  );
}

function AboutCard() {
  const system = useSystemQuery();
  const healthy = system.data?.health.status === "ok";
  return (
    <Card>
      <SectionTitle
        icon={Info}
        title="About"
        description="The version of this app and the state of its parts."
      />
      <CardContent>
        {system.isPending && <LoadingNote>Checking...</LoadingNote>}
        {system.isError && <ErrorNote>Could not reach the server.</ErrorNote>}
        {system.isSuccess && (
          <dl className="grid grid-cols-[8rem_1fr] gap-x-4 gap-y-2.5 text-sm">
            <dt className="text-muted-foreground">Version</dt>
            <dd className="font-mono">{system.data.version}</dd>
            <dt className="text-muted-foreground">Health</dt>
            <dd>
              <Badge variant={healthy ? "success" : "danger"}>
                {healthy ? <CheckCircle2 /> : <TriangleAlert />}
                {healthy ? "Healthy" : "Problem"}
              </Badge>
            </dd>
            <dt className="text-muted-foreground">Application</dt>
            <dd>{system.data.health.app === "ok" ? "Running" : "Problem"}</dd>
            <dt className="text-muted-foreground">Database</dt>
            <dd>
              {system.data.health.database === "ok"
                ? "Connected"
                : "Cannot connect"}
            </dd>
            <dt className="text-muted-foreground">Role</dt>
            <dd>{system.data.role}</dd>
          </dl>
        )}
      </CardContent>
    </Card>
  );
}

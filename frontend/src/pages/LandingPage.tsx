/**
 * The public front page of the hosted preview, at "/". Visitors read what AutoWorkflows does, then
 * press Sign in, which opens /workflows: Cloudflare Access guards that path and shows its one-time
 * code sign-in first. The page itself is public, so it must not call anything that needs a Workspace
 * beyond the one probe below, which only changes the button's words for someone already signed in.
 *
 * On the user's own computer there is no sign-in, so "/" skips this page and opens the app (see
 * HomeRoute).
 */
import {
  ArrowRight,
  CalendarClock,
  GitBranch,
  History,
  KeyRound,
  type LucideIcon,
  MousePointerClick,
  Radar,
  RotateCcw,
  ShieldCheck,
  Terminal,
  Webhook,
  Workflow,
  Zap,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Navigate } from "react-router";
import { ThemeToggle } from "../components/ThemeToggle";
import { Button } from "../components/ui/button";
import { CATEGORY_STYLES, NODE_VISUALS } from "../editor/nodeVisuals";
import { HeroCanvas } from "../landing/HeroCanvas";

const APP_PATH = "/workflows";
const REPO_URL = "https://github.com/faizanazam1/AutoWorkflows";

/** Hosts where the app runs on the user's own machine, with no sign-in in front of it. */
const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]", "::1"]);

/** "/": the landing page on the hosted preview, straight into the app on a local copy. */
export function HomeRoute() {
  if (LOCAL_HOSTS.has(window.location.hostname)) {
    return <Navigate to={APP_PATH} replace />;
  }
  return <LandingPage />;
}

/**
 * Whether this browser already has a session. The API answers only behind Cloudflare Access, so
 * without one the request is redirected to the sign-in page and never succeeds.
 */
function useSignedIn(): boolean {
  const [signedIn, setSignedIn] = useState(false);
  useEffect(() => {
    let live = true;
    fetch("/api/v1/workspace", { redirect: "manual" })
      .then((res) => {
        if (live) setSignedIn(res.ok);
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);
  return signedIn;
}

export function LandingPage() {
  const signedIn = useSignedIn();
  const cta = signedIn ? "Open your workspace" : "Sign in";

  useEffect(() => {
    const previous = document.title;
    document.title = "AutoWorkflows: visual automation that recovers by itself";
    return () => {
      document.title = previous;
    };
  }, []);

  return (
    <div className="min-h-full bg-background text-foreground">
      <Header cta={cta} />
      <main>
        <Hero cta={cta} signedIn={signedIn} />
        <StepLibrary />
        <Features />
        <HowItWorks />
        <Reliability />
        <ClosingCta cta={cta} />
      </main>
      <Footer />
    </div>
  );
}

/** The GitHub mark (lucide has no brand icons). */
function GitHubMark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 16 16"
      fill="currentColor"
      className={className}
      aria-hidden
    >
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z" />
    </svg>
  );
}

function Logo() {
  return (
    <a href="/" className="flex items-center gap-2.5">
      <span className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-sm">
        <Zap className="size-4" />
      </span>
      <span className="text-[15px] font-semibold tracking-tight">
        AutoWorkflows
      </span>
    </a>
  );
}

function Header({ cta }: { cta: string }) {
  return (
    <header className="sticky top-0 z-20 border-b border-border/70 bg-background/80 backdrop-blur-md">
      <div className="mx-auto flex h-14 max-w-6xl items-center gap-8 px-6">
        <Logo />
        <nav className="hidden items-center gap-6 text-sm text-muted-foreground md:flex">
          <a className="hover:text-foreground" href="#features">
            Features
          </a>
          <a className="hover:text-foreground" href="#how-it-works">
            How it works
          </a>
          <a className="hover:text-foreground" href="#reliability">
            Reliability
          </a>
        </nav>
        <div className="ml-auto flex items-center gap-2">
          <Button asChild variant="ghost" size="icon" aria-label="GitHub">
            <a href={REPO_URL} target="_blank" rel="noreferrer">
              <GitHubMark className="size-[18px]" />
            </a>
          </Button>
          <Button asChild>
            <a href={APP_PATH}>{cta}</a>
          </Button>
        </div>
      </div>
    </header>
  );
}

function Hero({ cta, signedIn }: { cta: string; signedIn: boolean }) {
  return (
    <section className="relative overflow-hidden">
      {/* A soft glow in the brand colour behind the hero. */}
      <div
        aria-hidden
        className="pointer-events-none absolute inset-x-0 -top-48 mx-auto h-[560px] max-w-5xl opacity-[0.14] dark:opacity-30"
        style={{
          background:
            "radial-gradient(closest-side, color-mix(in oklab, var(--primary) 55%, transparent), transparent)",
        }}
      />
      <div className="relative mx-auto grid max-w-6xl items-center gap-12 px-6 pt-16 pb-20 lg:grid-cols-[1.1fr_1fr] lg:pt-24">
        <div>
          <span className="inline-flex items-center gap-2 rounded-full border border-border bg-card px-3 py-1 text-xs text-muted-foreground">
            <span className="size-1.5 rounded-full bg-success" />
            Free preview · nothing to install
          </span>
          <h1 className="mt-5 text-4xl leading-[1.1] font-semibold tracking-tight sm:text-5xl lg:text-[46px]">
            <span className="sm:block">Connect a few steps. </span>
            <span className="sm:block">Choose when they run. </span>
            <span className="text-brand sm:block">Let it handle the rest.</span>
          </h1>
          <p className="mt-5 max-w-lg text-base text-muted-foreground sm:text-[17px] sm:leading-relaxed">
            AutoWorkflows is a visual automation tool. Chain API calls, data
            transforms, AI prompts, messages and human approvals on a canvas,
            then start them from a webhook, a schedule or a new email. Every run
            is saved step by step, so failures retry on their own and crashes
            pick up where they stopped.
          </p>
          <div className="mt-8 flex flex-wrap items-center gap-3">
            <Button asChild size="lg" className="h-11 px-6 text-[15px]">
              <a href={APP_PATH}>
                {cta}
                <ArrowRight />
              </a>
            </Button>
            <Button
              asChild
              size="lg"
              variant="outline"
              className="h-11 px-6 text-[15px]"
            >
              <a href="#how-it-works">See how it works</a>
            </Button>
          </div>
          {!signedIn && (
            <p className="mt-4 text-xs text-muted-foreground">
              Sign in with any Gmail address. You get a one-time code by email
              and a private workspace of your own.
            </p>
          )}
        </div>
        <HeroCanvas className="hidden w-full sm:block" />
      </div>
    </section>
  );
}

const STEP_GROUPS: { label: string; color: string; types: string[] }[] = [
  {
    label: "Flow",
    color: CATEGORY_STYLES.flow.color,
    types: ["condition", "loop", "subworkflow"],
  },
  {
    label: "Data",
    color: CATEGORY_STYLES.data.color,
    types: ["transform", "google_sheets"],
  },
  {
    label: "Network",
    color: CATEGORY_STYLES.network.color,
    types: ["http", "ai"],
  },
  {
    label: "Communication",
    color: CATEGORY_STYLES.communication.color,
    types: ["email", "slack", "discord", "telegram"],
  },
  {
    label: "Waiting",
    color: CATEGORY_STYLES.wait.color,
    types: ["delay", "wait", "approval"],
  },
];

function StepLibrary() {
  return (
    <section className="border-y border-border bg-card/40">
      <div className="mx-auto max-w-6xl px-6 py-10">
        <p className="text-center text-xs font-medium tracking-wider text-muted-foreground uppercase">
          Fourteen building blocks, five groups
        </p>
        <div className="mt-6 flex flex-wrap justify-center gap-x-8 gap-y-5">
          {STEP_GROUPS.map((group) => (
            <div key={group.label} className="flex items-center gap-3">
              <span className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <span
                  className="size-1.5 rounded-full"
                  style={{ backgroundColor: group.color }}
                />
                {group.label}
              </span>
              <div className="flex gap-1.5">
                {group.types.map((type) => {
                  const visual = NODE_VISUALS[type];
                  if (!visual) return null;
                  const Icon = visual.icon;
                  return (
                    <span
                      key={type}
                      title={visual.label}
                      className="flex size-8 items-center justify-center rounded-lg border"
                      style={{
                        borderColor: `${group.color}55`,
                        backgroundColor: `color-mix(in oklab, ${group.color} 14%, var(--card))`,
                      }}
                    >
                      <Icon
                        aria-label={visual.label}
                        className="size-4"
                        style={{ color: group.color }}
                      />
                    </span>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

interface Feature {
  icon: LucideIcon;
  title: string;
  body: string;
}

const FEATURES: Feature[] = [
  {
    icon: Workflow,
    title: "Build on a canvas",
    body: "Drag steps into place and connect them. Conditions branch on true or false, loops repeat for every item, and sub-workflows call each other.",
  },
  {
    icon: GitBranch,
    title: "Data flows between steps",
    body: "Any step can read what came before, with short expressions like steps.fetch_user.output.name. Fields suggest names as you type.",
  },
  {
    icon: History,
    title: "Draft, publish, roll back",
    body: "Test whatever is on the canvas safely. Triggers run only the published version, and every publish is kept so you can go back.",
  },
  {
    icon: RotateCcw,
    title: "Replay from any step",
    body: "A run failed on step 6? Replay from there and reuse everything that already worked. Re-run or cancel with one click.",
  },
  {
    icon: ShieldCheck,
    title: "People in the loop",
    body: "Pause a run until someone approves or rejects it, with a comment. It carries on down the matching path, even days later.",
  },
  {
    icon: KeyRound,
    title: "Credentials kept safe",
    body: "Add each key or password once and pick it from a dropdown. Secrets are encrypted and never shown in the app again.",
  },
];

function SectionHeading({
  eyebrow,
  title,
  body,
}: {
  eyebrow: string;
  title: string;
  body: string;
}) {
  return (
    <div className="mx-auto max-w-2xl text-center">
      <p className="text-xs font-semibold tracking-wider text-brand uppercase">
        {eyebrow}
      </p>
      <h2 className="mt-3 text-3xl font-semibold tracking-tight">{title}</h2>
      <p className="mt-3 text-base text-muted-foreground">{body}</p>
    </div>
  );
}

function Features() {
  return (
    <section id="features" className="scroll-mt-14">
      <div className="mx-auto max-w-6xl px-6 py-20">
        <SectionHeading
          eyebrow="Features"
          title="Everything a workflow needs, nothing it doesn't"
          body="From a two-step notification to a multi-branch pipeline with approvals, it all happens on one canvas."
        />
        <div className="mt-12 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map((feature) => {
            const Icon = feature.icon;
            return (
              <div
                key={feature.title}
                className="rounded-xl border border-border bg-card p-6 transition-colors hover:border-input"
              >
                <span className="flex size-9 items-center justify-center rounded-lg bg-primary/12 text-brand">
                  <Icon className="size-[18px]" />
                </span>
                <h3 className="mt-4 text-[15px] font-semibold">
                  {feature.title}
                </h3>
                <p className="mt-1.5 text-sm text-muted-foreground">
                  {feature.body}
                </p>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}

const TRIGGERS: { icon: LucideIcon; label: string; body: string }[] = [
  {
    icon: Webhook,
    label: "Webhook",
    body: "A URL that starts a run, optionally signed.",
  },
  {
    icon: CalendarClock,
    label: "Schedule",
    body: "Every few minutes, weekdays at 9, or any cron.",
  },
  {
    icon: Radar,
    label: "Polling",
    body: "Watch a feed, an inbox or a Google Sheet.",
  },
  {
    icon: MousePointerClick,
    label: "Manual",
    body: "Press a button with whatever input you like.",
  },
];

const STEPS: { title: string; body: string }[] = [
  {
    title: "Lay out the steps",
    body: "Press N to add a step and drag between handles to connect them. Run a test and click any step to see its real input and output.",
  },
  {
    title: "Publish and pick a trigger",
    body: "Publish when you're happy, then choose what starts it. You can keep editing the draft without touching what's live.",
  },
  {
    title: "Watch it run",
    body: "Every run is listed with a timeline of each step and attempt. Runs still in progress update live, right on the canvas.",
  },
];

function HowItWorks() {
  return (
    <section
      id="how-it-works"
      className="scroll-mt-14 border-y border-border bg-card/40"
    >
      <div className="mx-auto max-w-6xl px-6 py-20">
        <SectionHeading
          eyebrow="How it works"
          title="From idea to running automation in minutes"
          body="Three steps, and the hard parts (retries, timeouts, crash recovery) are already done for you."
        />
        <ol className="mt-12 grid gap-6 md:grid-cols-3">
          {STEPS.map((step, index) => (
            <li key={step.title} className="relative">
              <span className="flex size-8 items-center justify-center rounded-full border border-input bg-background text-sm font-semibold text-brand">
                {index + 1}
              </span>
              <h3 className="mt-4 text-[15px] font-semibold">{step.title}</h3>
              <p className="mt-1.5 text-sm text-muted-foreground">
                {step.body}
              </p>
            </li>
          ))}
        </ol>
        <div className="mt-14 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {TRIGGERS.map((trigger) => {
            const Icon = trigger.icon;
            return (
              <div
                key={trigger.label}
                className="flex items-start gap-3 rounded-xl border border-border bg-background p-4"
              >
                <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-[#ff7a66]/14 text-[#ff7a66]">
                  <Icon className="size-4" />
                </span>
                <div>
                  <div className="text-sm font-medium">{trigger.label}</div>
                  <div className="mt-0.5 text-xs text-muted-foreground">
                    {trigger.body}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}

const TIMELINE: {
  step: string;
  detail: string;
  tone: "success" | "warning" | "info";
}[] = [
  { step: "New order", detail: "Webhook received", tone: "success" },
  {
    step: "Fetch customer",
    detail: "Attempt 1 failed: 503, retrying in 2s",
    tone: "warning",
  },
  { step: "Fetch customer", detail: "Attempt 2 succeeded", tone: "success" },
  {
    step: "Worker restarted",
    detail: "Claim expired, another worker took over",
    tone: "info",
  },
  { step: "Tell #sales", detail: "Posted to Slack", tone: "success" },
];

const TONE_CLASS = {
  success: "bg-success",
  warning: "bg-warning",
  info: "bg-info",
} as const;

function Reliability() {
  return (
    <section id="reliability" className="scroll-mt-14">
      <div className="mx-auto grid max-w-6xl items-center gap-12 px-6 py-20 lg:grid-cols-2">
        <div>
          <p className="text-xs font-semibold tracking-wider text-brand uppercase">
            Reliability
          </p>
          <h2 className="mt-3 text-3xl font-semibold tracking-tight">
            Built for the unhappy path
          </h2>
          <p className="mt-3 text-base text-muted-foreground">
            Every attempt is written to the database before and after it runs,
            so nothing is lost and nothing quietly gives up.
          </p>
          <ul className="mt-6 space-y-3 text-sm">
            {[
              "Retries with a growing delay, so a flaky API has room to recover.",
              "Timeouts per step, and an error path to carry on or send an alert.",
              "If a worker dies mid-step, another one takes over where it stopped.",
              "An error workflow runs whenever another workflow fails.",
            ].map((line) => (
              <li key={line} className="flex gap-3">
                <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-brand" />
                <span className="text-muted-foreground">{line}</span>
              </li>
            ))}
          </ul>
        </div>
        <div className="rounded-xl border border-border bg-card p-6 shadow-pop">
          <div className="flex items-center justify-between">
            <span className="text-sm font-medium">Run #128</span>
            <span className="rounded-full border border-success/40 bg-success/10 px-2 py-0.5 text-[11px] font-medium text-success">
              Succeeded
            </span>
          </div>
          <ol className="relative mt-5 space-y-4 border-l border-border pl-5">
            {TIMELINE.map((item, index) => (
              <li
                // biome-ignore lint/suspicious/noArrayIndexKey: a fixed list.
                key={index}
                className="relative"
              >
                <span
                  className={`absolute top-1.5 -left-[24.5px] size-2 rounded-full ring-4 ring-card ${TONE_CLASS[item.tone]}`}
                />
                <div className="text-sm font-medium">{item.step}</div>
                <div className="text-xs text-muted-foreground">
                  {item.detail}
                </div>
              </li>
            ))}
          </ol>
        </div>
      </div>
    </section>
  );
}

function ClosingCta({ cta }: { cta: string }) {
  return (
    <section className="px-6 pb-20">
      <div className="relative mx-auto max-w-6xl overflow-hidden rounded-2xl border border-border bg-card px-8 py-14 text-center">
        <div
          aria-hidden
          className="pointer-events-none absolute inset-0 opacity-25"
          style={{
            background:
              "radial-gradient(600px circle at 50% 0%, color-mix(in oklab, var(--primary) 60%, transparent), transparent 70%)",
          }}
        />
        <div className="relative">
          <h2 className="text-3xl font-semibold tracking-tight">
            Ready to automate something?
          </h2>
          <p className="mx-auto mt-3 max-w-xl text-base text-muted-foreground">
            Sign in with a Gmail address and build your first workflow in a
            private workspace. Or run your own copy with one Docker command.
          </p>
          <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
            <Button asChild size="lg" className="h-11 px-6 text-[15px]">
              <a href={APP_PATH}>
                {cta}
                <ArrowRight />
              </a>
            </Button>
            <a
              href={`${REPO_URL}#running-your-own-copy`}
              target="_blank"
              rel="noreferrer"
              className="inline-flex h-11 items-center gap-2 rounded-md border border-input bg-background px-4 font-mono text-[13px] text-muted-foreground transition-colors hover:text-foreground"
            >
              <Terminal className="size-4" />
              docker compose up --build
            </a>
          </div>
        </div>
      </div>
    </section>
  );
}

function Footer() {
  return (
    <footer className="border-t border-border">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-4 px-6 py-6 text-xs text-muted-foreground">
        <Logo />
        <span>Python, FastAPI and Postgres · React and React Flow</span>
        <div className="ml-auto flex items-center gap-4">
          <a
            href={REPO_URL}
            target="_blank"
            rel="noreferrer"
            className="hover:text-foreground"
          >
            GitHub
          </a>
          <ThemeToggle />
        </div>
      </div>
    </footer>
  );
}

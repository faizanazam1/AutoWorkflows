# AutoWorkflows

**Connect a few steps on a canvas, choose when they should run, and let it handle the rest.**

AutoWorkflows is a visual automation tool. You lay out a workflow as a chain of steps: call an API, reshape the data, branch on a condition, ask an AI model, post to Slack, send an email, wait for someone to approve. Then you decide what starts it: a webhook, a schedule, a new email in an inbox, or just a button press.

Every run is written to a database one step at a time, so a step that fails is retried on its own, and a run that crashes halfway through carries on from where it stopped rather than starting over or quietly giving up.

**Try it online:** https://autoworkflows.pages.dev

Sign in with any Gmail address. Cloudflare emails you a one-time code, and you land in a private workspace of your own, with nothing to install. Prefer to keep everything on your own computer? It also runs locally with one Docker command (see [Running your own copy](#running-your-own-copy)).

## Building a workflow

### Adding steps

Press **N**, or the **+** in the corner of the canvas, to add a step. Then drag from one step's handle to the next to connect them. Here's what's available:

| Group | Steps | Good for |
|---|---|---|
| **Flow** | Condition, Loop, Sub-workflow | Branching on true or false, repeating something for every item in a list, or calling another workflow and using its answer |
| **Data** | Transform, Google Sheets | Reshaping data, and reading or adding rows in a spreadsheet |
| **Network** | HTTP, AI | Calling any URL, or sending a prompt to Claude, OpenAI, Gemini or any OpenAI-compatible model |
| **Communication** | Email, Slack, Discord, Telegram | Sending a message somewhere |
| **Waiting** | Delay, Wait, Approval | Pausing for a set time, until a link is called, or until a person says yes or no |

A Condition step has two exits, **true** and **false**, so data can take a different path depending on what it contains.

### Using data from earlier steps

Any step can read what came before it. In a step's settings you write short expressions such as:

```
trigger.email                     the "email" field of whatever started the run
steps.fetch_user.output.name      the "name" field from the step called fetch_user
trigger.total >= 100              true or false, which is handy in a Condition
```

The fields suggest names as you type, so you don't have to remember the exact shape of your data. You can also run a test and click a step to browse its real input and output.

### Shortcuts

| Keys | What it does |
|---|---|
| `N` | Add a step after the selected one |
| `Ctrl+Z` / `Ctrl+Shift+Z` | Undo / redo |
| `Ctrl+C` / `Ctrl+X` / `Ctrl+V` | Copy, cut and paste steps |
| `Ctrl+D` | Duplicate the selection |
| `Delete` | Delete the selection |
| `Shift` + drag | Select several steps |
| `Shift+Alt+T` | Tidy up the layout |
| Double-click | Open a step |
| `?` | List every shortcut |

Everything saves as you go.

## Making it run by itself

**Test workflow** runs whatever is on the canvas right now, so experimenting is safe. Once you're happy, press **Publish**. Triggers always run the published version, so you can keep editing the draft without touching what's live. Each publish is kept in **Version history**, and you can roll back to any earlier version.

Then add a trigger to decide when it runs:

- **Webhook.** You get a URL, and any request sent to it starts a run with the request body as input. You can require requests to be signed so strangers can't trigger it.
- **Schedule.** Every few minutes, every weekday at 9, or any cron expression you like.
- **Polling.** Check something on an interval and start a run for each new item. It can watch a URL (a JSON API or a feed), an email inbox over IMAP, or a Google Sheet.
- **Manual.** Start a run yourself, with whatever input you type in.

## When things go wrong

Every step has a **Settings** tab for the unhappy path:

- **Retry on failure:** how many more tries to give it, and how long to wait in between. The wait grows each time, giving a flaky API room to recover.
- **Timeout:** give up on the step if it takes longer than this.
- **On error:** normally a failure stops that branch. **Continue on error** adds a separate failure path, so the workflow can carry on, for example to send you an alert.

You can also choose one workflow in **Settings** as your **Error workflow**. Whenever another workflow fails, it runs with the details of what broke.

## Keeping track of runs

- **Runs** lists every run, filtered by workflow, status or trigger. Open one for a timeline of every step and every attempt. Runs that are still going update live.
- **Replay from** a step reuses everything that already worked and starts again from that step. It's perfect when a run failed on step 6 and you don't want to repeat steps 1 to 5. **Re-run** starts over with the same input on the current version, and **Cancel** stops a run in progress.
- **Failed runs** gathers the failures you haven't dealt with yet, each with a one-click replay.
- **Approvals** lists runs waiting on a person. Approve or reject, with an optional comment, and the run continues down the matching path.

Any workflow can be exported as a JSON file and imported again later, into another workspace or another copy of the app.

## Connecting your accounts

Steps that talk to other services need a key, token or password. Add each one once on the **Credentials** page, give it a name, and pick it from a dropdown in any step that needs it. Credentials are stored encrypted, and once saved the secret is never shown in the app again.

Supported: SMTP and Resend for email, Slack, Discord, Telegram, Claude, OpenAI, Gemini, Google service accounts (for Sheets), IMAP inboxes, and plain API keys or bearer tokens for the HTTP step.

## How it works

AutoWorkflows is one app made of three parts, a web server, a pool of workers and a scheduler, all sharing a single Postgres database.

1. **A run starts.** A trigger fires (or you press a button), and the app writes the run and its first steps into Postgres as jobs.
2. **Workers pick up the jobs.** A worker claims a step, runs it, saves the output and queues whatever comes next. Steps on separate branches run side by side.
3. **Failures are expected.** Every attempt is recorded before and after it runs. A failed step is retried with a growing delay. If a worker dies mid-step, its claim expires and another worker takes over. Waits and approvals can last for days without tying anything up.
4. **You see it live.** Each step's status and output goes into an append-only log for the run. Your browser streams that log as it grows, and the same log drives the playback on the canvas, Replay and the run timeline.

There's no separate queue or cache: Postgres handles the jobs, the schedules and the live updates. The online version puts Cloudflare in front, which serves the website and handles sign-in, and runs the same app on Render with its database on Neon.

## Made with

Python, FastAPI, SQLAlchemy and Postgres on the server, and React, TypeScript, Vite, React Flow and Tailwind in the browser.

## Running your own copy

Running it yourself keeps everything on your computer, with no sign-in and a built-in mail catcher. You'll need [Docker](https://www.docker.com/) with Compose:

```sh
git clone https://github.com/faizanazam1/AutoWorkflows.git
cd AutoWorkflows
docker compose up --build
```

The first build takes a few minutes. Then open **http://localhost:8000**. There's no sign-in on your own copy: one hidden workspace is ready and waiting.

A few things that are different locally:

- **Email works without setup.** An Email step with no credential sends to the built-in mail catcher, which you can read at **http://localhost:8025**, so you can build and test email workflows before connecting a real mail account.
- **It only listens on your machine.** With no sign-in, the app is reachable from `localhost` only. Please don't expose it to the internet as it is. To receive webhooks from outside services (GitHub, Stripe and so on), use a tunnel such as ngrok or Cloudflare Tunnel. Polling triggers work without one, because they reach out instead of waiting to be called.
- **Runs are kept 30 days** before they're cleaned up. **Settings** shows the current value.
- **Stopping and resetting.** `docker compose down` stops it and keeps your work. `docker compose down -v` deletes every workflow, run and credential for a clean start.
- **Set your own encryption key** before storing real credentials. The `SECRET_KEYS` value in `docker-compose.yml` is public so that things work out of the box.

### Without Docker

You'll need [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 for you), Node 22 and Postgres 17. The easiest route is to let Compose run only the database:

```sh
cp .env.example .env
docker compose up -d db

uv sync
uv run alembic upgrade head

cd frontend
npm ci
npm run build
cd ..

uv run uvicorn autoworkflows.main:app --host 127.0.0.1 --port 8000
```

Then open http://localhost:8000. To work on the interface with hot reload, also run `npm run dev` in `frontend/` and open the address it prints.

### Tests

| Where | Command | What it checks |
|---|---|---|
| root | `uv run pytest` | The engine, API, steps and crash recovery (it starts its own Postgres, so Docker must be running) |
| `frontend/` | `npm test` | The interface |

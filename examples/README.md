# Examples

Workflow files you can import through the editor's import (`POST /api/v1/workflows/import`). Each
one is a Workflow export (`format_version` 1). Credentials and Triggers are not in the file, so
you add them by hand.

## GitHub releases to Discord

`github-releases-to-discord.json` posts a message to Discord for each new release of a GitHub
repository. It shows the polling Trigger end to end. The Draft has two Nodes: a Transform that
builds the message from the release, and a Discord Node that posts it through a webhook Credential.

Steps:

1. Create a Credential of kind `discord_webhook`, named `Discord`. Its secret is the URL of a
   Discord channel webhook (Channel settings, Integrations, Webhooks, Copy Webhook URL).
2. Import `examples/github-releases-to-discord.json`. The import reconnects the Discord Node to
   the Credential named `Discord`, and refuses with a list of problems if it does not exist yet.
3. Publish and enable the imported Workflow. Then add a polling Trigger to it with this config
   (`POST /api/v1/workflows/{id}/triggers` with `{"kind": "poll", "config": ...}`, or the Trigger
   form in the editor):

   ```json
   {
     "request": {
       "method": "GET",
       "url": "https://api.github.com/repos/<owner>/<repo>/releases",
       "headers": {
         "Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28"
       }
     },
     "items": "$",
     "dedupe_key": "id",
     "interval_s": 300
   }
   ```

   Replace `<owner>/<repo>` with the repository to watch. The first poll is the Baseline: it
   records the releases that already exist and starts no Runs. Each later poll starts one Run
   for each release it has not seen, and each Run posts one message.

The message reads `New release <name> (<tag>): <url>`. The GitHub API returns the 30 most recent
releases, so a poll sees at most that many.

Note: the Trigger config is not in the file, because an export never carries Triggers. Enabling
the Workflow starts polling at the next interval.

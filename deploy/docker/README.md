# Run the Semantic Workspace in Docker

The image runs the V2 Semantic Workspace (v2.5 behaviour) on one machine. Run every command from the repository root.

## Build

PostgreSQL in the image is Debian's PostgreSQL 17. Local and AMP runs use pgserver's PostgreSQL 16.

    docker build --platform linux/amd64 -f deploy/docker/Dockerfile --target standalone -t v2-workspace:standalone .

An image built from this source tree carries internal names. Build an image for anyone else from the published export of this repository, not from a private working tree.
A fresh clone lacks the git-ignored folder `demo_data/finance/local/finance_workbook`; the finance tables are missing until it is added (the export ships it).

The build downloads a pinned public sample (Microsoft AdventureWorks) and checks its checksums. It needs the network.

## Prepare the demo state

Stop the app first (`docker compose -f deploy/docker/compose.yaml down`): the state has one lock.
Put your key in the shell (`export MISTRAL_API_KEY=...`) or in `deploy/docker/.env` (copy `env.example`).

    docker compose -f deploy/docker/compose.yaml run --rm workspace prepare

This makes live Mistral calls and takes about 15 minutes. It is resumable: run it again after a stop.
Options: `--dataset`, `--hold-out`, `--source`. Mistral receives the content of every processed file.

## Start

    docker compose -f deploy/docker/compose.yaml up

Open http://localhost:8137/. The port is published on 127.0.0.1 only. Without a key the pages read, but model calls fail.

## Reset

    docker compose -f deploy/docker/compose.yaml down -v

This deletes the `workspace-state` volume and all state.

## Stop and recover

Stop the app with `docker compose stop` or `down`. PostgreSQL then stops cleanly.
After a hard kill (power loss, `kill -9`), the server will not start the database while `/data/state/pgdata/postmaster.pid` exists.
Remove that file only when no other container uses the volume:

    docker compose -f deploy/docker/compose.yaml run --rm --entrypoint sh workspace -c 'rm /data/state/pgdata/postmaster.pid'

## One replica only

Run one container per volume. The embedded PostgreSQL and the state lock allow a single writer. Do not scale it.

## Tracing and guardrails

Tracing is off unless a target is set (`V2_TRACE_DIR` or `PHOENIX_COLLECTOR_ENDPOINT` in `deploy/docker/.env`; see `env.example`).
For `V2_TRACE_DIR` use a folder on the volume, for example `/data/state/traces`. Other folders are read-only or are lost with the container.
Start without a collector:

    docker compose -f deploy/docker/compose.yaml up

Start with the Phoenix collector beside the workspace:

    docker compose -f deploy/docker/compose.yaml --profile trace up

Set `PHOENIX_COLLECTOR_ENDPOINT=http://phoenix:6006` and `V2_TRACE_UI_URL=http://127.0.0.1:6006` in `deploy/docker/.env` first. Open Phoenix at http://127.0.0.1:6006/.
Spans sent while Phoenix is down are lost. Clear `PHOENIX_COLLECTOR_ENDPOINT` when you start without the profile.
The trace profile starts Phoenix with its login turned off. It is published on 127.0.0.1 only. Do not change that while it holds question text. For a Phoenix with its login on, set `PHOENIX_API_KEY`.
Remove Phoenix and its traces:

    docker compose -f deploy/docker/compose.yaml --profile trace down -v

This also deletes the workspace state. `V2_PHOENIX_PORT` changes the Phoenix host port (default 6006).
The text of questions is recorded only with `V2_TRACE_CONTENT=full`.
Guardrails are off unless `V2_GUARD_MODEL` is set.
`V2_PROVIDER_BASE_URL` moves every role, OCR and transcription included. OCR and transcription requests stay Mistral-shaped, so they need a Mistral-compatible server or their own `V2_OCR_BASE_URL` and `V2_TRANSCRIBE_BASE_URL`.
Every provider address receives `MISTRAL_API_KEY` as the bearer token. Point it only at a server you trust, and use https off this machine.
`V2_HOST_PORT` changes the host port (default 8137). Use a port above 1024.

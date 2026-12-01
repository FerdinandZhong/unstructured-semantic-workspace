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

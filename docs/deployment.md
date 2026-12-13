# Deployment

The workspace ships as an AMP for Cloudera AI.
The AMP creates two jobs and two applications.
The jobs build a Python environment and the demo state. One application serves the workspace. The other serves this documentation site.

!!! warning "Untested on a real workspace"
    The AMP has not yet run on a real Cloudera AI workspace.
    The dependency lock records a tested macOS arm64 environment. Linux installation is untested.
    The public-host setting for the application proxy is an assumption until it runs.

## What the AMP creates

```mermaid
flowchart LR
  J1[Job 1<br/>setup_environment<br/>no provider call] --> J2[Job 2<br/>prepare_demo<br/>live Mistral calls]
  J2 --> APP[Application<br/>Semantic Workspace]
  DOCS[Application<br/>Semantic Workspace docs<br/>no dependency]
  J1 -.creates.-> V[(venv)]
  J1 -.creates.-> AC[(app copy)]
  J2 -.builds.-> ST[(state directory)]
  APP -.reads.-> ST
```

| Step | Script | What it does | Resources |
| --- | --- | --- | --- |
| Application `Semantic Workspace docs` | `cai/start_docs.py` | Builds this documentation site with `mkdocs build` from its own small venv and serves it on `CDSW_APP_PORT`. It needs neither job and calls no provider | 1 CPU, 2 GB |
| Job `setup_environment` | `cai/setup_environment.py` | Installs `requirements-v2.lock` and `pgserver` into a venv; copies the code to an app folder; downloads the pinned AdventureWorks sample and builds its tables; checks the PostgreSQL tools and the imports | 2 CPU, 8 GB, 45 min timeout |
| Job `prepare_demo` | `cai/prepare_demo.py` | Ingests the registered sources of both datasets and builds each concept catalog | 2 CPU, 8 GB, 90 min timeout |
| Application `Semantic Workspace` | `cai/start_app.py` | Serves the workspace on `CDSW_APP_PORT` with the private PostgreSQL of the demo state | 2 CPU, 8 GB |

The docs application is the first task. It waits for no job and does not read the workspace state.

The runtime is a PBJ Workbench editor with a Python 3.12 kernel, Standard edition.

On the launch page:

- If the page says the recommended runtime is not present, pick PBJ Workbench, Python 3.12 and Standard by hand.
- Switch **Enable Spark** off. The workspace does not use Spark, and the first step fails when the Spark add-on is not available.
- `MISTRAL_API_KEY` cannot be empty; the launch page refuses it.

The setup turns the runtime's "install for the user" default of pip off (`PIP_USER=0`) for its own commands, because pip cannot install "for the user" into the venv.

`setup_environment` calls no provider. It is safe to rerun. Rerun it after a `git pull`.
`prepare_demo` is resumable. It takes about 15 minutes.
Stop the application before a rerun of `prepare_demo`, because the state has one lock.

## Folders

All folders sit under `/home/cdsw`, the only folder that jobs and the application share.

| Folder | Holds |
| --- | --- |
| `/home/cdsw` | The AMP checkout |
| `/home/cdsw/.venv-semantic-workspace` | The venv |
| `/home/cdsw/.semantic-workspace-app` | The app copy the jobs and the application run from |
| `/home/cdsw/.semantic-workspace-state` | Private PostgreSQL, evidence index, catalog, connections |

The app copy exists for one reason.
The server refuses a state folder inside the repository, and on Cloudera AI the repository is `/home/cdsw` itself.

### The state directory

| Path | Holds |
| --- | --- |
| `pgdata/` | The private PostgreSQL data directory |
| `mapped-evidence/chunk-index/` | The LanceDB chunk index |
| `mapped-evidence/embedding-cache/` | Cached embeddings |
| `connections.json` | Write-target settings, owner-only |

PostgreSQL 16 comes from the `pgserver` wheel. It needs no root and no Docker.
Without the PostgreSQL tools, the server still starts, read-only, without review, evidence or answers.

## Environment variables

### Declared in the AMP manifest

| Variable | Required | Default | Meaning |
| --- | --- | --- | --- |
| `MISTRAL_API_KEY` | Yes | — | Mistral API key. A secret. Never printed. |
| `MISTRAL_OCR_MODEL` | No | `mistral-ocr-4-1` | OCR model |
| `MISTRAL_AUDIO_MODEL` | No | `voxtral-mini-transcribe-3` | Transcription model for audio uploads. The code default, when unset, is `voxtral-mini-2602`. |
| `DEMO_HOLD_OUT` | No | `MFG-114` | Comma-separated source keys that `prepare_demo` leaves new for a live ingest. Empty prepares every source. |
| `V2_ICEBERG_ROUTE` | No | empty | `trino` writes confirmed rows to Iceberg through Cloudera Lakehouse Engine (Trino) |
| `V2_TRINO_URL` | No | empty | HTTPS URL of the Trino endpoint |
| `V2_TRINO_CA` | No | empty | CA bundle for the Trino endpoint, inside the project |
| `CDE_TOKEN` | No | empty | Workload token (JWT) for the Trino route. A secret. Never printed. |
| `V2_PROVIDER_BASE_URL` | No | empty | Base address for every model call (chat, OCR, transcription, embeddings), for example `http://host:8000/v1`. The address must end in `/v1`. A bad address stops the server at start. Empty keeps Mistral. |
| `V2_CHAT_BASE_URL` | No | empty | Base address for chat calls only. Wins over `V2_PROVIDER_BASE_URL`. |
| `V2_OCR_BASE_URL` | No | empty | Base address for OCR only. Wins over `V2_PROVIDER_BASE_URL`. |
| `V2_TRANSCRIBE_BASE_URL` | No | empty | Base address for transcription only. Wins over `V2_PROVIDER_BASE_URL`. |
| `V2_EMBED_BASE_URL` | No | empty | Base address for embeddings only. Wins over `V2_PROVIDER_BASE_URL`. A changed embedding space needs a new index. |
| `V2_EMBED_MODEL` | No | empty | Embedding model name; default `mistral-embed`. A changed embedding space needs a new index. |
| `V2_EMBED_DIMENSION` | No | empty | Embedding dimension; default `1024`. A changed embedding space needs a new index. |

OCR and transcription keep Mistral-shaped requests, so their address must serve that request shape. The API key setting keeps its name; for a server without authentication set any value.

### Injected by Cloudera AI

| Variable | Use |
| --- | --- |
| `CDSW_APP_PORT` | The application port. The server binds the loopback address on it. Local default: 8137. |
| `CDSW_DOMAIN` | With the subdomain `semantic-workspace`, it gives the public host |

### Set by the launch scripts

| Variable | Use |
| --- | --- |
| `V2_PG_BIN` | Folder of the PostgreSQL tools from `pgserver` |
| `V2_ALLOWED_HOSTS` | Public host names the server accepts in the `Host` header |

### Optional tuning, read by the code

| Variable | Default | Meaning |
| --- | --- | --- |
| `V2_ANSWER_MODEL` | `mistral-small-2603` | Answer plan and read model |
| `V2_INTERPRETER_MODEL` | `mistral-small-2603` | Pipeline A decision model |
| `V2_INTERPRET_PROMPT` | `interp-v3` | Pipeline A decision prompt |
| `V2_CANDIDATE_VARIANT` | `two_step` | Candidate method |
| `V2_SHORTLIST_POOL` | 60 | First-step list size |
| `V2_WHOLE_CATALOG_MAX` | 150 | Catalog size at or below which the whole catalog is offered |
| `V2_SHORTLIST_EXTRA` | 0 | Extra candidates added to a shortlist |
| `V2_INTERPRET_WORKERS` | 4 | Parallel decision calls |
| `V2_MAX_LINKED_CHUNKS` | 256 | Chunks interpreted per source |
| `V2_FIELD_PASSAGES` | on | `0` turns field passages off |
| `V2_ASK_CATALOG` | `published` | Any other value stops answers from reading the published catalog |
| `V2_LINK_FIXES` | off | `1` turns on newer passage cutting and record-key rules for linking. The version profile sets it to `1` |
| `V2_LINK_P2` | off | Unset is off. `1` turns on a second round of linking improvements: value-by-value follow-up on prose, up to 8 links for a passage with more than 3 values, record keys for line items, and a softer "no" from the check per link. A comma list of `prose`, `cap`, `linekeys`, `verify` turns on only those. The version profile sets it to `1` |
| `V2_VALUE_COVERAGE` | off | Unset is off. `1` changes the link decision prompt from "most passages need zero or one link" to "one link per value the passage states that an offered candidate records", and raises the link cap from 3 to 6. The stored method tag gains `+coverage-v1` |

Tracing and guardrails are off unless set.

| Variable | Default | Meaning |
| --- | --- | --- |
| `V2_TRACE_DIR` | unset | Folder for trace files, one JSON line per span. Unset means no tracing |
| `PHOENIX_COLLECTOR_ENDPOINT` | unset | Address of a Phoenix collector. Traces are also sent there |
| `PHOENIX_API_KEY` | unset | Key of the Phoenix collector when its login is on. Never printed |
| `V2_TRACE_CONTENT` | unset | `full` records the text of questions, passages and replies. The default records ids, counts, model names and durations only |
| `V2_TRACE_UI_URL` | unset | Address (http or https) of the tracing UI. The Administration page and Ask replies link to it. A bad address stops the server at start |
| `V2_GUARD_MODEL` | unset | Guard model for Ask. It checks the question before the answer runs and the reply before it is sent. Unset means guardrails are inactive |
| `V2_GUARD_CARDS_OFF` | unset | The default: comma list of guard card ids to switch off. An admin can switch each card on or off on the Guardrails admin page; that stored choice wins over this setting for the card. For example `off_topic,personal_data`. A card that is off is not sent to the guard model and is never reported. Unknown ids are ignored and shown on the Guardrails page. If every card of a stage is off, that stage makes no guard call and shows `inactive`. `secret_leak` here removes only the model card: the code check for a configured secret in the answer stays on |

A Phoenix collector has its login on by default; without a key it refuses traces, and the Tracing page then shows that the collector refuses traces.

Tracing needs the `trace` extra of the package (the lock file includes it).
A trace never holds a secret, an exception message or a stack trace.
A violated guardrail replaces the answer with a notice. The out-of-scope card only flags the question: the answer is returned and marked `flagged`.
When the guard model fails or times out, the answer is returned with the status `not_checked`.
The guardrails cover `/api/ask` and `/api/answer`. They do not cover the write preview and confirm routes, or document text at ingestion.

## Version profile

The application and the `prepare_demo` job start with these switches, as the demo does.
A project setting with the same name overrides them.
Iceberg and Trino settings are not part of it.
An empty project setting counts as unset; to turn a switch off, set it to `0`.

| Switch | Value | What it turns on |
| --- | --- | --- |
| `V2_AMENDMENTS` | `1` | cuts numbered clauses into their own passages, and links a passage that amends a clause or changes a value to the definition it changes; the old value is kept with the role "earlier" and the link is flagged for review. Writes no file |
| `V2_ASK_AGENT` | `1` | the Ask agent loop |
| `V2_ASK_ONTOLOGY` | `1` | lets the Ask agent loop look up a record by its key and follow the given ontology's links from it |
| `V2_ASK_VERIFY` | `1` | checks each Ask answer: the conditions the question states against the plan, and whether the cited passages answer it; an unreadable check never passes |
| `V2_CONCEPT_GATES` | `1` | new concepts wait as candidates and reach review only when they recur in documents, attach to a known entity and pass the vote; only approved ones are used |
| `V2_DOC_CONCEPTS` | `1` | approved new concepts that have no definition become link targets, linked to the semantic layer |
| `V2_FORM_FIELDS` | `1` | splits any form, in any language, into label-and-value passages |
| `V2_FOUNDATION` | `1` | reads the given ontology and its model mapping, so links use the record identity and relationships they declare; without both files the pipelines run as before |
| `V2_LINK_VERIFY` | `flag` | asks once more about a labelled field the model left without a link; a link found this way is flagged for review. Existing links are not rechecked |
| `V2_ONTOLOGY` | `1` | builds new entities and links in new Ossie files beside the given ontology, for each catalog version, and releases them with the catalog |
| `V2_PROSE_PASS` | `1` | asks again about values left unlinked in prose, and ignores numbers that are only clause references or part of a longer number |
| `V2_RECORD_KEYS` | `1` | matches order, purchase order and account numbers written in a passage to the table row that holds them |
| `V2_TURN_PASSAGES` | `1` | passages split by speaker turn |
| `V2_ZH_LINKING` | `1` | Chinese-aware linking: normalised dates and numbers, an English gloss for retrieval, and Chinese entity words |
| `V2_ZH_SOURCES` | `1` | adds the Chinese manufacturing contracts to the sources |
| `V2_DECISION_MODEL` | `mistral-medium-2604` | the model that decides links |
| `V2_LINK_FIXES` | `1` | the first round of linking improvements: newer passage cutting and record-key rules |
| `V2_LINK_P2` | `1` | the second round: follow-up on prose value by value, up to 8 links for a passage with more than 3 values, record keys for line items, and a softer "no" from the check per link |
| `V2_SHORTLIST_MODEL` | `mistral-medium-2604` | the model that shortlists candidates |
| `V2_ASK_ROUTE` | `one` | Ask starts with one routing call that picks the direct path, the summary path or the agent loop. `0` gives the earlier single-plan chain |
| `V2_GATE3_EXAMPLE_UNIT` | `1` | the concept gates type a new concept by the unit of its examples |

## Proxy host setting

The server accepts same-origin requests only.
Behind the Cloudera AI application proxy, the browser uses the application's public host.
The server must know that host.

`cai/start_app.py` builds `V2_ALLOWED_HOSTS` from any hosts already listed plus `semantic-workspace.<CDSW_DOMAIN>`.
It prints the result at start.
If the public host differs, set `V2_ALLOWED_HOSTS` to the right name in the project settings.
`SEMANTIC_WORKSPACE_SUBDOMAIN` changes the subdomain part.

## Provider traffic

Mistral receives the content of every processed file.
`prepare_demo` sends the registered sources of both datasets.
The application sends uploaded files, passages for links and questions for answers.

## Access

The demo accounts are simulated. They have no passwords.
Keep the application private to the project.
See [Access and masking](access-and-masking.md).

## Optional Iceberg write

With `V2_ICEBERG_ROUTE=trino`, `V2_TRINO_URL` and `CDE_TOKEN` set, a confirmed write also goes to Iceberg through Trino.
The generated Spark job is then for download only.
See [Table rows](output-c.md).

The Cloudera Data Engineering connection can also be set in the workspace, in `connections.json`.
Sign-in by access key exchanges a key pair for a workload token with the `cdp` CLI.
That exchange has not been run against a live service.

## Administration pages

An admin account sees a group "Administration" in the left menu. The three pages are read-only. A change is made in the settings above and needs a restart.

| Page | Shows |
| --- | --- |
| Tracing & monitoring | Whether tracing is on and where it goes, a link to the tracing UI, and the runs of the last 24 hours with status, duration, model calls and guard results |
| Guardrails | The guard model and the pre-built cards for questions and answers. Each card shows what it checks and whether it blocks or flags |
| Models | The address, the model names and the key state of each role (chat, OCR, transcription, embeddings), with a Test button |

The pages never show a key, a header or a full address. The Test button asks the provider for its model list; it calls no model.
On the Ask page an answer shows a chip when a guardrail blocked or flagged it, or could not check it.

## What is untested

| Item | Status |
| --- | --- |
| The AMP on a real Cloudera AI workspace | Not yet run |
| The guard cards against a live guard model | Not yet run |
| The Phoenix collector beside the Docker container | Not yet run |
| A provider address other than Mistral | Not yet run |
| Linux installation of the lock file | Untested |
| Public host from `CDSW_DOMAIN` | Assumed |
| Sign-in by access key | Not run against a live service |
| Spark job write to Iceberg | Submitted twice in one environment; refused by the catalog |
| Trino write to Iceberg | Run live in one environment |

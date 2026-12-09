# AI Meeting Intelligence Agent

Convert meeting audio/video into timestamped transcripts, speaker labels, summaries, action items, decision histories and evidence-backed answers.

## Project documentation

- [Model benchmarks and inference times](docs/01_Model_Benchmark_Results.md)
- [Selected model and selection reasons](docs/02_Selected_Model_and_Reason.md)
- [Pipeline details](docs/03_Pipeline_Details.md)
- [Final evaluation, timings and outputs](docs/04_Evaluation_Results_Timing_and_Outputs.md)

The final v9 action extractor achieved **88.24% precision, 75% recall and 81.08% F1** on the same 20-task development set. Recall improved from 55%; these tuned cases are not a new unseen benchmark. The original decision and QA aggregate results remain available in `evaluation/decision_qa/metrics.json`. Model accuracy limitations remain; this is a local single-user application.

## Quick demo on the configured machine

Run from this repository in PowerShell:

```powershell
$runtime = 'C:\Users\shara\Projects\ai-meeting-intelligence'
$python = "$runtime\.venv\Scripts\python.exe"
& $python -m meeting_intelligence.web --environment-root $runtime --port 8001
```

Open http://127.0.0.1:8001. Upload audio/video and start with a short excerpt. Inspect the transcript, summary, actions, decisions and supporting evidence; ask a self-contained question and download JSON. Press Ctrl+C in the terminal to stop the server.

## Setup and operation

### Remote access for invited users

Use **Tailscale Serve**, not public Funnel, for private HTTPS access. Each person
must have authorized Tailscale access to this computer and a separate application
account. The browser displays a username/password prompt. Passwords are stored
as salted scrypt hashes, not plaintext. The backend remains on `127.0.0.1:8001`.

Install Tailscale on the host and each user's device, sign in, and approve
Serve/HTTPS when prompted. Share this device only with the intended users or
configure your tailnet access rules accordingly. See the official
[Serve setup](https://tailscale.com/docs/features/tailscale-serve) and
[device sharing instructions](https://tailscale.com/docs/features/sharing).

Build the image, then create one account per person from an interactive terminal.
The password prompt does not echo your input. Do not put passwords in shell
arguments, chat, Git or shared screenshots:

```powershell
$envFile = 'C:\Users\shara\Projects\ai-meeting-intelligence\.env'
docker compose --env-file $envFile build
docker compose --env-file $envFile run --rm --no-deps meeting python -m meeting_intelligence.auth --environment-root /runtime add alice
& scripts/start-private-remote.ps1 -EnvironmentFile $envFile
```

Run the start command from an Administrator PowerShell session if Tailscale
requires it. It discovers this computer's Tailscale DNS name and starts Compose
with `compose.remote.yaml`, which enforces login and an exact HTTPS origin.
Share the resulting HTTPS address and each person's own credentials through a
private channel. Do not share your own account. HTTP Basic authentication is used
over HTTPS; browsers may retain credentials until their windows are closed, so
use a separate browser profile on shared computers.

Each user can list, open, download, retry and ask questions only about meetings
they uploaded. Older unowned recordings remain preserved but are hidden from
remote users. This is application-level separation; the host administrator can
still access disk files. There is one processing worker, at most eight accepted
jobs and at most two per user. Interrupted queued jobs can be retried after a
restart. QA allows one concurrent request. All users share the configured Gemini
project quota; this is not per-user billing or a guaranteed daily quota.

To revoke an account, replace `alice` with its username:

```powershell
docker compose --env-file $envFile run --rm --no-deps meeting python -m meeting_intelligence.auth --environment-root /runtime remove alice
```

Removal denies subsequent requests but does not delete recordings or cancel an
already accepted job. Never reuse a username for a different person: meeting
ownership follows the username. Keep account hashes in `/runtime/access` protected;
meeting backups deliberately exclude accounts. To restore access after disaster
recovery, recreate the same usernames only for their original owners.

After authenticated mode starts, a runtime marker prevents accidentally starting
the same data directory in unauthenticated local mode. Always use the remote
override/start script for this runtime. To stop sharing, use
`tailscale serve --https=443 off`; this does not delete meetings.

### Private Docker deployment

Build and start using Docker Desktop's Linux engine or a Linux Docker host:

```powershell
docker compose --env-file "C:\Users\shara\Projects\ai-meeting-intelligence\.env" build
docker compose --env-file "C:\Users\shara\Projects\ai-meeting-intelligence\.env" up -d
docker compose logs --tail 100
```

Open http://127.0.0.1:8001. Compose exposes the service on host loopback only;
authentication is still required before shared/public exposure. Use a single replica.
The named `meeting-runtime` volume retains uploads, results and downloaded models.
`docker compose down` stops the service without deleting that volume. Tokens are
injected at runtime and excluded from the build context; do not publish resolved
Compose configuration because it can contain credentials.

`/health/live` checks HTTP responsiveness. `/health/ready` checks media tool paths
and Gemini key configuration only; it does not call providers, validate quota, load
models or establish Hugging Face access. The container runs as a non-root user.
The image uses the current dependency pins, originally collected on Windows.
[CI run 48077487059](https://github.com/sharanjaikumar11/ai-meeting-intelligence/actions/runs/48077487059)
passed the Linux image build, non-root execution, imports of PyTorch, Whisper,
pyannote.audio and TorchCodec, and HTTP liveness startup checks on commit `7895e85`.
The Windows lint, formatting, JavaScript and regression job also passed. These
checks do not download model weights or run live transcription, diarization or
Gemini requests. Local verification on December 8, 2026 also passed the Compose
build, liveness/readiness checks, non-root execution, and real Whisper/pyannote
processing of a 60-second public AMI excerpt (12 segments, 3 speaker labels).
Saved transcript JSON was byte-identical after a container restart. On December 9,
the saved job resumed successfully through live Gemini summary, action extraction,
decision tracking and QA. Downloaded JSON matched the saved result. Speaker labels
and segment counts are smoke-test observations, not accuracy scores.

### Private operation and data lifecycle

Keep Docker Desktop running and use `docker compose ... up -d` after building.
Without the remote override, the service is available only on this computer at `http://127.0.0.1:8001`; do not
change the port binding to `0.0.0.0` or configure router forwarding. This setup
relies on your operating-system account and local-machine access, and has no
application login for a fresh local runtime. Use the remote setup above for invited
users; do not downgrade an authenticated runtime. Transcript text still goes to Gemini. Recordings, results and
model caches stay in the named Docker volume. Do not use `down -v` to stop the app.

Check service health with `docker compose --env-file <env-file> ps` and inspect
logs with `docker compose --env-file <env-file> logs --tail 100`. Docker rotates
logs at 10 MB and retains three files. A health check reports responsiveness;
Docker's restart policy restarts an exited process, not an unhealthy running one.
Stop the app while idle for maintenance. Docker allows 60 seconds for graceful
shutdown; a longer-running job may be interrupted, retaining completed stages.

Retention is opt-in: no meeting is automatically deleted. Choose a retention
period appropriate for your recordings. Stop the app before backup or deletion.
For example, from this checkout in PowerShell:

```powershell
$envFile = 'C:\Users\shara\Projects\ai-meeting-intelligence\.env'
docker compose --env-file $envFile stop meeting
docker compose --env-file $envFile run --rm --no-deps meeting python -m meeting_intelligence.maintenance backup --environment-root /runtime --archive /runtime/meetings-backup.zip --offline
docker compose --env-file $envFile cp meeting:/runtime/meetings-backup.zip .cache/meetings-backup.zip
docker compose --env-file $envFile run --rm --no-deps meeting python -m meeting_intelligence.maintenance retention --environment-root /runtime --days 30
docker compose --env-file $envFile start meeting
```

The retention command only previews eligible terminal jobs. To delete them, stop
the app and rerun it with `--apply --offline`. Active or queued jobs are excluded.
Backup refuses an existing archive path; use a new filename for later backups.
Backups include audio and meeting results but exclude API keys and model caches.
Copy the archive to protected storage on another disk for disaster recovery;
the copy inside the Docker volume alone is not sufficient.

Restore into a new directory, never over existing data. For example, with the
local project Python environment:

```powershell
& $python -m meeting_intelligence.maintenance restore --archive .cache/meetings-backup.zip --destination .cache/restored-runtime
```

Verify the restored meetings before switching runtimes. Restore does not configure
credentials or download models. There is no scheduled deletion or backup job;
run these operator commands when needed.

### Engineering foundations branch

To check a running deployment with a public recording, use the local Python
environment (with `httpx` installed):

```powershell
& 'C:\Users\shara\Projects\ai-meeting-intelligence\.venv\Scripts\python.exe' scripts/verify_deployment.py --recording 'C:\Users\shara\Projects\ai-meeting-intelligence\data\day02_fixtures\ami_excerpt.mp4' --report .cache/deployment-smoke.json
```

This processes the first 60 seconds with diarization, runs live Gemini extraction
and one QA question, and compares downloaded JSON with the saved job. It consumes
provider quota and may download model weights. Reusing the same report resumes
inspection of the same job; it does not automatically retry failed processing.
The report is operational evidence, not a new accuracy benchmark. Transient
connection failures while reading job status get at most two retries; uploads,
extraction retries and QA requests are never automatically retried by this script.

Shared validated transcription defaults now live in `meeting_intelligence/config.py`.
The CLI and web interface use the same model, language, thread count and speaker-context
defaults. Explicit CLI options still override them. The lower-level transcription API
keeps its historical defaults for existing evaluation callers.

Processing stages are separated from HTTP routes in `meeting_intelligence/jobs.py`.
The web lifecycle shuts down its single-worker executor on exit. This remains an
in-process worker, not a distributed queue. Atomic meeting JSON persistence is
encapsulated in `JsonStore`; the service still
supports one server process per runtime directory. The logger
`meeting_intelligence.observability` emits INFO-level JSON events for summary, action
and decision extraction, including elapsed seconds, status and exception class.
The web CLI enables that logger, and Docker collects its output. It excludes
transcript content, credentials and exception messages. These timings cover each
extraction operation, including its review/correction work; they are not individual
provider-request latency measurements.

The reference templates were adapted selectively: their placeholder prediction/JWT
implementations, unbounded metric buffers and nonblocking integration-test command
are unsuitable as drop-in production components. The selected deployment is a
private service with optional authenticated access through Tailscale Serve.
Public hosting, enterprise identity management and a distributed worker queue
are outside this deployment's scope. Existing frozen scores require their archived
source after application changes; this branch does not establish new model accuracy.

### Automatic pre-commit hooks

GitHub Actions runs `Project checks` on pushes to `main` and `codex/**`, and on pull
requests to `main`. It installs the Windows CPU dependency pins, Node dependencies
and FFmpeg, then runs the same lint and regression script used locally. Media
integration tests are enabled through `MEETING_ENV_ROOT`. Tests use mocked model
responses and require no Hugging Face or Gemini secrets. Any check failure fails
the job. Repository branch protection must separately require this check before
merging. A separate Linux job builds the Docker image, verifies non-root execution
and model-library imports, and checks HTTP startup. The workflow verifies software
behavior, not live model accuracy.

After installing development dependencies, run these commands once per clone:

```powershell
$runtime = 'C:\Users\shara\Projects\ai-meeting-intelligence'
$python = "$runtime\.venv\Scripts\python.exe"
npm ci
& $python -m pre_commit install
& $python -m pre_commit run --all-files
```

Every commit checks staged Python files with pinned Ruff lint and formatting checks,
runs the JavaScript ESLint checks, and rejects whitespace errors or conflict markers
in the staged diff. Hooks report failures without automatically rewriting files.
Ruff runs in an isolated hook environment; Node.js and `npm ci` are required for ESLint.
The first hook run needs network access to install the pinned Ruff dependency.
JSON evaluation evidence is never reformatted by these hooks.

Run the complete regression suite before pushing:

```powershell
& scripts/check.ps1 -Python $python -EnvironmentRoot $runtime
```

Hook setup follows the [pre-commit documentation](https://pre-commit.com/).

### Tested environment

Windows, Python 3.11, CPU PyTorch 2.9.1, Whisper small, pyannote Community-1, Gemini 2.5 Flash and FFmpeg 8.1 shared libraries. Python dependencies are pinned in the repository's `requirements.lock.txt`; development tools add Ruff in `requirements-dev.txt`. Node dependencies are pinned in `package-lock.json`. These pins were collected from the working environment, not from a separate clean-machine installation.

### Install

Run in PowerShell from the source checkout. Choose a runtime directory with space for models and recordings:

```powershell
$runtime = 'C:\Users\shara\Projects\ai-meeting-intelligence'
New-Item -ItemType Directory -Force $runtime
py -3.11 -m venv "$runtime\.venv"
$python = "$runtime\.venv\Scripts\python.exe"
& $python -m pip install --upgrade pip
& $python -m pip install torch==2.9.1+cpu torchaudio==2.9.1+cpu --index-url https://download.pytorch.org/whl/cpu
& $python -m pip install -r requirements-dev.txt
& $python -m pip check
```

Install a Windows x64 shared FFmpeg build containing `ffmpeg.exe`, `ffprobe.exe` and its DLLs under `$runtime\tools\ffmpeg\<build-name>\bin`. The tested build is `ffmpeg-n8.1-latest-win64-lgpl-shared-8.1`. The media pipeline also accepts FFmpeg on PATH, but the environment smoke test expects the bundled directory above. A static executable alone does not supply TorchCodec's required shared libraries.

Copy `.env.example` to `$runtime\.env` only if that file does not already exist, then edit it locally. Set `HF_TOKEN`, `GEMINI_API_KEY`, and optionally `GEMINI_MODEL`. Accept the access conditions for `pyannote/speaker-diarization-community-1` using the same Hugging Face account as the token. Do not commit credentials. First inference downloads model weights and requires internet access; Gemini analysis requires internet access and available project quota.

```powershell
if (-not (Test-Path "$runtime\.env")) { Copy-Item .env.example "$runtime\.env" }
& $python environment_smoke_test.py --environment-root $runtime
npm ci
& scripts/check.ps1 -Python $python -EnvironmentRoot $runtime
& $python -m meeting_intelligence.web --environment-root $runtime --port 8001
```

Open http://127.0.0.1:8001. Compiled Tailwind CSS is included; `npm run build:css` rebuilds it after styling changes. The smoke test checks imports, audio decoding, a local FastAPI request and metric calculations; it does not verify credentials or model access.

### Use and recovery

Upload a recording, optionally specify its actual meeting date and an excerpt interval, and select speaker identification. The app saves each completed stage under `$runtime\outputs\web\<meeting-id>`. A failed or interrupted job can retry its unfinished stages. JSON download can contain partial results if the job failed. Ask self-contained questions; the app does not maintain conversational follow-up memory.

Audio and generated files stay in the runtime directory. Transcript text is sent to Gemini. The app is a local single-user service without login; bind it to loopback as shown. Keep one server process per runtime directory.

Gemini quota belongs to the Google project and may be shared with other clients. The validation scripts use a persistent cap of 20 attempted calls, cache successes and avoid automatic retries; this cap is not a guarantee of available account quota. The ordinary web app does not use that validation ledger. Do not run the final validation API stages and the budgeted demo server concurrently, because they share a single ledger.

For reproducible evaluation, read the evidence JSON under `evaluation` and the historical documentation in the preserved revision linked below. Historical scores use preserved outputs and frozen source hashes. A current-code rerun is a new experiment and must not replace the baseline.

Historical evaluation scripts require their matching frozen source or archived evaluation bundle, including its original protocol documents. They should not be run as a new experiment from this documentation-only checkout. [Preserved documentation and protocol](https://github.com/sharanjaikumar11/ai-meeting-intelligence/tree/1aa610bbf3363f2b398ebbcca90b99d79f940492/docs).

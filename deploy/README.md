# Run Chiron and Ask on your own machine, with Docker

One command brings up Chiron, its UI with the Ask tab, and demo data, behind one address
such as `https://chiron.example.org` and one password. Everything runs in Docker; the only
thing you do by hand is log the server in to Claude.

| Service | What it is | Reachable from outside |
| --- | --- | --- |
| web | Caddy: the built UI, HTTPS, the password gate, routing | Yes, the only one |
| chiron | Chiron's Django app (gunicorn); builds the demo data on first start | No |
| ask | The Ask server, running the Claude Code CLI with chiron-mcp as its tools | No |
| db | Postgres 17: the warehouse and Chiron's metadata | No |
| tunnel | Optional Cloudflare tunnel, only with `--mode tunnel` | Outbound only |

Chiron's metadata lives in Postgres here, not in a SQLite file, so the containers never
share a file lock (the problem that corrupts reads when they do).

Already running a Chiron of your own? Add Ask to it instead, without changing it:
[../askpatch/README.md](../askpatch/README.md).

## Before you start

- Docker Desktop, running, with at least 6 GB of memory (Settings, Resources).
- About 10 GB of disk.
- A Claude account (Pro or Max) for the Ask tab. Every question uses its usage limits.
- For a real address: the DNS name, plus one of the two ways in below.

## Pick how the address reaches this machine

| Mode | Use it when | What it needs |
| --- | --- | --- |
| `tunnel` | The domain's DNS is on Cloudflare (`dig +short NS example.org` shows `*.ns.cloudflare.com`). The easiest: no router changes, no open ports | A new Cloudflare tunnel, its token in `deploy/.env`, and a public hostname pointed at `http://web:80` |
| `https` | The name points at your public IP and the router forwards ports 80 and 443 to this machine | Nothing else; Caddy gets and renews the certificate |
| `local` | Trying it on this machine only | Nothing; serves `http://localhost:8088` |

**Tunnel mode, step by step (in the Cloudflare dashboard).** Zero Trust, then Networks,
Tunnels, Create a tunnel, Cloudflared. Name it `chiron`. Create a new tunnel for this, and
never reuse one that already runs somewhere else: two connectors on one tunnel share its
traffic. Copy the token, the long string after `--token` in the install command it shows,
and put it in `deploy/.env` as `CLOUDFLARE_TUNNEL_TOKEN=...` yourself. Then add a public
hostname: subdomain `chiron`, your domain, type HTTP, URL `web:80`. Cloudflare creates the
DNS record for you.

**Https mode on a domain whose DNS is on Cloudflare.** Make the record DNS only (grey
cloud), at least until Caddy has its certificate; with the orange proxy on, set SSL/TLS to
Full (strict). Tunnel mode avoids all of this.

## Set it up

```bash
git clone https://github.com/ri-ds/chiron-mcp.git
cd chiron-mcp/deploy
./setup.sh --domain chiron.example.org --mode tunnel      # or --mode https, or --local
```

The first run builds the images and then the demo data (a real Chiron ETL), about 10
minutes in all; if you drive it from Claude Code, run it in the background with a log.
It is safe to re-run: secrets in `deploy/.env` are kept, and an interrupted first start
finishes on the next one.

When it finishes it prints the address and the site password (also saved in
`deploy/.gate-password`). Then log the server in to Claude, yourself, in a separate
Terminal window (it needs a real terminal):

```bash
cd chiron-mcp/deploy && docker compose exec -it ask claude
```

Pick a theme if asked, choose **Claude account with subscription**, open the link it
prints, approve it in your browser, and paste the code back. If it skips straight to a
prompt, type `/login`. Then `/exit`. The login is kept in a Docker volume, so this is
once per machine.

Check everything, through the same front door a browser uses:

```bash
python3 check.py
```

Every line should say PASS; the last one asks Ask a real question. In https mode, if the
site works from a phone on mobile data but not from this machine, the router cannot reach
its own public address: run `python3 check.py --here`.

## Bring the 10,000-patient dataset

The demo has about 300 synthetic patients plus Chiron's small test datasets. To add
synthea-10k (or any other dataset), export it on a machine that has it and import it here.

```bash
# on the machine that has it (from the repo root, with its venv)
CHIRON_MCP_METADATA_DB=... CHIRON_MCP_WAREHOUSE_URL=... CHIRON_MCP_USERNAME=demouser \
  .venv/bin/python scripts/export_dataset.py synthea-10k        # writes a ~400 MB file

# copy the file over (AirDrop, USB), then here
./import-dataset.sh ~/Downloads/synthea-10k.chiron.tar.gz
```

The file holds the data dictionary and the warehouse tables, so no ETL runs here (about a
minute). The import then writes Chiron's own record of the load, as its ETL does: the
dataset's page shows "Date of last import" (the day the copy came in) and Ask can say when
the data was loaded. A bundle is trusted content, like any database dump: import only your
own. Only ever move synthetic data this way.

A dataset imported before this record was written (15 December 2026) shows "Unknown"
there. To give it one, run `import-dataset.sh` with the same file again (the warehouse is
replaced with the same data, the dictionary kept), or add the record in Chiron's admin
(ETL logs) with the day it came in.

## Serve it under a path, behind another web server

To put the whole site at a path such as `https://example.org/chiron/`, behind a web
server that forwards that path with its prefix intact (Apache:
`ProxyPass /chiron http://localhost:8088/chiron`), set two lines in `deploy/.env`:

```bash
BASE_PATH=/chiron
PUBLIC_URL=https://example.org/chiron
```

Then rebuild and restart: `docker compose up -d --build`. The UI is built for that prefix,
Django adds it to every URL it makes, the Ask tab moves to `/chiron/ask/`, and
`python3 check.py` tests through `PUBLIC_URL` as before. The bare host redirects to the
prefix; anything else outside it is a 404. Leave `BASE_PATH` empty (the default) to serve
at the root.

## Connect your own Claude (MCP over HTTPS)

People can also use the Chiron tools from their own MCP client (Claude Code, ...): each
signs in once as their own Chiron user and every call acts with that account's
permissions. The `mcp` service is off by default because it needs an HTTPS address;
chiron-mcp refuses to publish its sign-in over plain http. In `deploy/.env`:

```bash
COMPOSE_PROFILES=mcp
MCP_PUBLIC_URL=https://example.org/chiron     # the site's public HTTPS address, BASE_PATH included
```

Then `docker compose up -d`. People add it with

```bash
claude mcp add --transport http chiron https://example.org/chiron/mcp
```

and the first call opens a browser on the Chiron sign-in page. The endpoint is
`<MCP_PUBLIC_URL>/mcp`; its OAuth discovery documents are at the site root, so a web
server in front that only forwards the prefix must forward these two paths as well
(Apache, for `/chiron`):

```apache
ProxyPass /.well-known/oauth-protected-resource/chiron   http://localhost:8088/.well-known/oauth-protected-resource/chiron
ProxyPass /.well-known/oauth-authorization-server/chiron http://localhost:8088/.well-known/oauth-authorization-server/chiron
```

`MCP_OAUTH_SECRET` (made by setup.sh) signs the tokens; changing it signs everyone out.
`MCP_MAX_ACCESS_LEVEL` caps what any caller gets (default `deid`).

## Day to day

| To | Run (in `deploy/`) |
| --- | --- |
| See what is running | `docker compose ps` |
| Read a service's log | `docker compose logs --tail 100 chiron` (or ask, web, db, tunnel) |
| Follow every model call and Chiron call | `docker compose logs -f --no-log-prefix ask \| grep ' ask '` (one line each, with user, dataset, model, tokens, cost, tool, status and time; see "The call log" in the main README) |
| One conversation, end to end | `docker compose logs --no-log-prefix ask \| grep thread=<id>` (the id is in the page's address and in every line of the conversation) |
| See who Ask takes you for, and what a sign-on gateway in front sends | open `<PUBLIC_URL>/ask/whoami` in the browser, signed in: name, email and access level per dataset; a staff account also sees the request headers that arrived, with the values of those that may carry a sign-on identity |
| See what Ask is used for and what it costs, per person, model, dataset and day | open `<PUBLIC_URL>/ask/usage` signed in as `admin` (everyone's; anyone else sees their own, and so do the members of the Django group `ASK_USAGE_GROUP` in `.env` names); "Who has what" lists every account's access per dataset, and a superuser changes levels, identifying-column rights and admin there, with a change log. The ledger behind it lives in the `ask-home` volume, one row per answer, no question text (see "The usage page" in the main README) |
| Add the answers given before the ledger existed | `docker compose logs --no-log-prefix ask \| docker compose exec -T ask python /app/scripts/usage_backfill.py` (safe to repeat) |
| Prove what each kind of account can and cannot get out of Ask | `docker compose exec -T ask env ASK_URL=http://localhost:8900 CHIRON_API=http://chiron:8000 python /app/tests/permissions.py` (six identities, one question set, about ten minutes; makes and removes its own `perm_*` accounts) |
| Attack it: every way past one's access level (tool calls, questions, the web server) | `docker compose exec -T ask env ASK_URL=http://localhost:8900 CHIRON_API=http://chiron:8000 python /app/tests/permissions_adversarial.py` (about five minutes; `--no-model` runs the tool and web-server layers alone in under a minute; makes and removes its own `perm_*` accounts and reports) |
| Keep more or fewer chats per person (default: the 50 latest, plus every saved or shared chat; `0` keeps all) | `ASK_KEEP_CHATS=100` in `.env`, then `docker compose up -d ask` |
| Keep conversations for a limited time instead of for good | `ASK_THREAD_TTL_HOURS=168` in `.env` (idle hours; unset or `0` keeps every conversation, its transcript and its traces until the person clears it), then `docker compose up -d ask` |
| See what people reported under answers ("Report a problem") and the answers that said something could not be done | open `<PUBLIC_URL>/ask/usage` as `admin`: the "Said it could not" tile, and "Reported answers" at the foot of the Usage tab, each with the question, the answer and a "Mark handled" button |
| Decide who may read a shared answer | `ASK_SHARE_RULE=at_least` (the default: the reader's access on the dataset is at least the level the answer was given at, identifying columns only if the reader may see them) or `ASK_SHARE_RULE=identical` in `.env`, then `docker compose up -d ask`. The same rule holds back a person's own answers after their access is reduced. Continuing a colleague's conversation always needs identical permissions |
| Run Ask on a model server of your own (no Bedrock, no Anthropic account) | `ASK_BASE_URL` (and `ASK_AUTH_TOKEN`, `ASK_MODELS`) in `.env`, then `docker compose up -d ask`; see "Ask on your own model server" below |
| Check that a patient's records come back paired (dates with values) and gated | `docker compose exec -T ask python /app/tests/records.py` (in-process, no model; compares the tool's rows with the warehouse) |
| Check figures per patient, time between events and counts over time ("which patient has the most readings") | `docker compose exec -T ask python /app/tests/per_patient.py` (in-process, no model; compares every figure with the warehouse) |
| Give a Synthea dataset a "patient ID" variable (first in Demographics) | `docker cp scripts/add_patient_id.py chiron-ask-chiron-1:/tmp/ && docker compose exec -T chiron python /tmp/add_patient_id.py synthea-10k --category demographics --first` (`--dry-run` first; `--remove` takes it out again; copies dataset1_stored's patient_id settings, fills the IDs Chiron kept at load time, no ETL re-run) |
| Stop, keeping everything | `docker compose stop` |
| Start again | `docker compose up -d` |
| Update to the latest code | `git pull && ./setup.sh` with the same options as before |
| Keep the Mac awake while testing | `caffeinate -dims` in a Terminal window (Ctrl-C to end) |

In tunnel mode `setup.sh` sets `COMPOSE_PROFILES=tunnel` in `.env`, so all of these include
the tunnel container.

## Let people pick the model

By default every question goes to the model Claude Code is set to (`ANTHROPIC_MODEL`
in your override). To offer a choice on the page, list the models in `deploy/.env`,
each a model id Claude Code accepts with a label after `=`:

```
ASK_MODELS=us.anthropic.claude-opus-5-5=Opus 5.5,us.anthropic.claude-sonnet-5-5=Sonnet 5.5,us.anthropic.claude-haiku-5-5=Haiku 5.5
```

Then `docker compose up -d ask`. The composer shows a small menu. Haiku is the default
when it is listed, else Opus, else the first. A question runs with every
Claude Code model slot pinned to the chosen model, so nothing else is called, and the
trace under the answer names the model that answered. Only listed models can be chosen.
On Bedrock, the AWS role must be allowed to call each listed model. A model Bedrock
refuses is dropped from the menu for as long as the server runs, and the question is
answered by the next one (Opus when it is listed); the trace under the answer says so.

## Ask on your own model server

Ask's engine is the Claude Code CLI, and it talks to any server that speaks Anthropic's
Messages API, so a site without Bedrock or an Anthropic account can point it at a model
server of its own. Two forms work, both proven with the benchmark arena in this repository's
companion `chiron-benchmark`:

- **Ollama** speaks the API natively: `ASK_BASE_URL=http://ollama.example.org:11434`.
- **vLLM, TGI, or an OpenAI-style gateway**: put [LiteLLM](https://docs.litellm.ai) in front
  (it translates Anthropic's API to OpenAI's) and point Ask at it:
  `ASK_BASE_URL=http://litellm:4000`, `ASK_AUTH_TOKEN=<its key>`.

In `deploy/.env`:

```
ASK_BASE_URL=http://ollama.example.org:11434
ASK_AUTH_TOKEN=not-needed            # whatever the server wants; Ollama wants none
ASK_DISABLE_PROMPT_CACHING=1          # caching and the betas are Anthropic's
ASK_DISABLE_BETAS=1
ASK_MODELS=qwen3-next:80b=Qwen3-Next 80B,gpt-oss:120b=gpt-oss 120B
```

then `docker compose up -d ask`, with no Claude login and no Bedrock settings. A question
runs with every model slot pinned to the chosen model, as with Bedrock; the trace under an
answer names the model and the server it answered from. A LiteLLM service for the second
form, in `compose.override.yml`:

```yaml
services:
  litellm:
    image: ghcr.io/berriai/litellm:main-stable
    command: ["--config", "/litellm.yaml", "--port", "4000"]
    volumes: ["./litellm.yaml:/litellm.yaml:ro"]
    environment: { LITELLM_MASTER_KEY: "sk-local" }
  ask:
    environment: { ANTHROPIC_BASE_URL: "http://litellm:4000", ANTHROPIC_AUTH_TOKEN: "sk-local" }
```

```yaml
# litellm.yaml: one entry per model Ask may offer, named as ASK_MODELS names it
model_list:
  - model_name: qwen3-next-80b
    litellm_params: { model: openai/Qwen/Qwen3-Next-80B-A3B-Instruct, api_base: http://vllm:8000/v1, api_key: none }
```

What to expect: the model has to call tools well and hold a 64k context (the data brief,
the tool results and a long conversation). Measured on the 49-question benchmark on
Synthea 100k, Haiku 5.5 scores 48, Qwen3-VL 235B 41, Qwen3-Coder Next 41, Qwen3-Next 80B
(3B active, cheap to serve) 39, and gpt-oss-20b on a laptop 22 with 20 timeouts. A
Qwen3-class model of 80B or more is the recommendation; run `chiron-benchmark` against the
server before committing to one.

## The code tool

Ask can run Python or R on a person's own data, in a locked box, for what Chiron itself
cannot work out: a statistical test, a model, a chart of its own. It is off until you
switch it on. `sandbox/README.md` says how the parts fit and what every box gets.

```sh
cd ~/chiron-mcp

# 1. The two boxes. Each build downloads its packages once; a box itself never has a network.
docker build -f sandbox/python/Dockerfile -t ask-sandbox-python:1 sandbox
docker build -f sandbox/r/Dockerfile -t ask-sandbox-r:1 sandbox

# 2. The runner: the only part that can start a box.
cd deploy
echo "DOCKER_GID=$(stat -c %g /var/run/docker.sock)" >> .env
#    and add "code" to COMPOSE_PROFILES in .env (COMPOSE_PROFILES=code, or tunnel,code)
docker compose up -d runner

# 3. The walls, tried on this machine: every way out of a box, and the runner's own limits.
docker compose exec -T -e HOME=/tmp -e CODE_PARTS=1 runner python tests/code_tool.py

# 4. On: put ASK_CODE=1 in .env, then
docker compose up -d ask
```

Step 3 must end with `ALL PASS` before step 4. `python3 check.py --code` sends one line of
Python and one of R through Ask's own path and does nothing else (no login is made and no
question is asked): run it after step 2, and again after step 4. The whole `python3 check.py`
includes those two lines once the tool is on. To switch the tool off again, set `ASK_CODE=0`
and run `docker compose up -d ask`: the page stops offering it at once, and
`docker compose stop runner` stops the runner too.

- **Who gets it.** Anyone whose account sees patient rows, in their own conversations.
  Never an aggregate-only account, and not in group chats. `ASK_CODE_USERS=ann,ben` in
  `.env` keeps it to those people.
- **What a box gets.** No network at all, read-only system files, the user nobody, no
  Linux capabilities, 60 seconds, 768 MB and one CPU; it is deleted when the run ends.
  The data is only what that person may see, with no field that identifies a patient.
- **What it costs the machine.** One box at a time; other runs wait their turn (up to 90
  seconds), and people take turns. One answer runs code at most six times. A box is not
  started while the machine has less free memory than a box's own and 256 MB more: the run
  waits, and is refused when its wait runs out. `ASK_CODE_SECONDS`, `ASK_CODE_MEMORY`,
  `ASK_CODE_AT_ONCE` and `ASK_CODE_FREE_MB` in `.env` change these. On a machine with 4 GB,
  `ASK_CODE_MEMORY=512m` leaves more room for answers; count about 300 MB for each answer
  in progress.
- **The data on its way to a box.** A table has at most 1,000,000 rows (`ASK_CODE_ROWS`),
  and all the tables of a run 80 MB. A table is read from the database and written a part
  at a time, so making it takes little memory (about 90 MB for 350,000 rows). A table
  with more rows than the limit ends with a whole patient, and the answer is told how
  many patients it holds. One answer makes its tables at a time, and only while 300 MB is
  free (`ASK_CODE_BUILD_MB`): on the machine, and under the Ask container's own memory
  limit if you gave it one. Otherwise the run waits up to a minute, then says that the
  server is short of memory.
  The runner itself is held to 768 MB (`ASK_CODE_RUNNER_MEMORY`).
- **What a run may keep.** The files code makes are kept beside the answer: at most 12
  files of 12 MB from one run, 64 MB from one answer, and 512 MB across one person's
  conversations (`ASK_CODE_KEEP_MB`). Past a ceiling a file is not kept, and the answer
  says so. Deleting a conversation deletes its files.
- **A stopped answer stops its code.** When a person closes the page, asks again in the
  same conversation, or the answer runs out of time, everything the answer started ends
  with it and its box is removed within a few seconds, so the next run never waits behind
  code nobody is waiting for.
- **gVisor, a second wall.** Where the machine has gVisor's `runsc` set up as a Docker
  runtime, `ASK_CODE_RUNTIME=runsc` in `.env` puts each box inside it; run
  `docker compose up -d runner` and step 3 again. gVisor needs a recent Linux kernel:
  try it on the machine, do not assume it.
- **The runner and Docker's socket.** Starting a box takes Docker's socket, which is as
  powerful as root on the machine. So the runner is its own small service, apart from
  Ask: it has no network, no database address and no secret of the site's, it takes one
  kind of request, and every setting of a box is fixed in its code. Ask, or a model
  that has been talked into something, can only say "run this code on this data".

## Undo it all after testing

1. Log Claude out: `docker compose exec -it ask claude`, then `/logout`, then `/exit`.
2. Remove the containers, images and data: `docker compose down -v --rmi all`
   (this also deletes the Claude login and the conversations).
3. Tunnel mode: delete the tunnel, and its public hostname and DNS record, in the
   Cloudflare dashboard. Https mode: remove the router's port forwards and the DNS record.
4. Optionally delete `deploy/.env`, `deploy/gate.caddy` and `deploy/.gate-password`.

## Who is asking: a sign-on gateway in front

Chiron has its own login page, so on a site that already signs people in (an access
manager, a Shibboleth service provider) everyone meets a second login and ends up as a
demo account, and Ask, the traces, the call log and the usage ledger then say
"demouser" rather than who it was. Such a gateway forwards every request with headers
that name the person (`OBLIX_UID`, `REMOTE_USER`, `eppn`, `X-Remote-User` and the like),
and with those Chiron can log the person in itself (`chiron_mcp/header_login.py`).
In this order:

1. **See what arrives.** Open `<PUBLIC_URL>/ask/whoami` in the browser, signed in as
   `admin`: `headers.names` lists every request header the server received, and
   `headers.identity` the values of those that may carry an identity.
2. **Check that a visitor cannot forge one.** In the browser's console, on any page of
   the site, signed in (the site's own path before `/ask`):
   ```js
   await (await fetch('/app/chiron/ask/whoami', {headers: {'OBLIX_UID': 'forged'}})).json()
   ```
   If `headers.identity` shows `forged` under the header you meant to use, the gateway
   passes a visitor's own value through, and that header is not safe to sign on with.
   Only a header the gateway strips or overwrites may be used. Measured on the PCGC
   gateway on 2026-11-04: it overwrites its own `Oblix-Uid`, `Oblix-Fname`,
   `Oblix-Lname` and `Oblix-Email`, but passes a visitor's `eppn` and `X-Remote-User`
   straight through, so there only `Oblix-Uid` will do.
3. **Check that nothing but the gateway reaches the web server.** `HTTP_PORT` in
   `deploy/.env` must bind the loopback address the proxy in front uses
   (`127.0.0.1:8088`), never every interface: a request that skipped the gateway could
   carry any header.
4. **Lower Chiron's auto-create rule.** In the Django admin each dataset has "autocreate
   chiron user" and "auto access level": Chiron's own pages give anyone new that level
   on their first visit, and the demo datasets ship with full access there. Set it to
   aggregate or switch it off; the usage page's "Who has what" warns while it is above
   aggregate, and `tests/permissions.py` fails on it once sign-on is on.
5. **Turn it on**, in `deploy/.env`:
   ```
   SSO_USER_HEADER=OBLIX_UID           # the header that names the person (step 1)
   SSO_FIRST_NAME_HEADER=OBLIX_FNAME   # optional, with SSO_LAST_NAME_HEADER and SSO_EMAIL_HEADER;
                                       # or SSO_DISPLAY_NAME_HEADER for one "First Last" header
   SSO_STRIP_DOMAIN=1                  # optional: abc1de@example.org signs in as abc1de
   SSO_DEFAULT_ACCESS=agg              # a newcomer's level on every dataset: agg (default), deid, phi, none
   SSO_DEFAULT_DATASETS=synthea-10k    # optional: those datasets only; unset, all of them
   SSO_LOGOUT_URL=https://...          # optional: the gateway's logout, so Logout ends both sessions
   ```
   then `docker compose up -d chiron ask`. From then on a person who reaches the site is
   logged into Chiron as themselves on their first request. The account is made on first
   sight, with names and email from the headers and no rights, and gets the default
   access on each dataset; an administrator raises individuals to de-identified or full
   access in Chiron's admin (Chiron users) or with `scripts/grant_access.py`. Nobody
   behind the gateway has a password, so the login page sends a signed-in person on to
   the site (or to the page they were going to) instead of asking for one; its password
   form, for `admin` and for test accounts, shows only to a request from inside. Logout
   in the UI, and the UI's hour without activity, end the Chiron session and land on a
   page that says so, with a button back in (or on the gateway's logout, with
   `SSO_LOGOUT_URL`). A request that
   carries the header is that person from start to end, in Chiron and in Ask. Chiron
   switches a session that is someone else's, does not run a password form sent with the
   header, and undoes any login as another account before the request ends. Ask takes a
   session only when it belongs to the person the header names on that very request, and
   answers as nobody otherwise. So someone behind the gateway who knows another
   account's password (the demo accounts' is published), or who sits down at a browser
   a colleague just used, never acts as that account. A request
   without the header is left as it is, since the gateway adds it to everything it lets
   through and only the deploy check and the test suites, from inside, send none. To
   retire `ADMIN_BUTTON`, sign in once through the gateway so your account exists, make
   it a superuser in the Django admin (Users, "superuser status") or with
   `docker compose exec -T chiron python -c "..."`, and remove the line from `.env`.
   Do retire it: behind sign-on the login page shows no admin button, so the line only
   leaves `admin` with the published demo password, and `check.py` fails on it.
6. **Prove it**: step 1 again as yourself (your name top right, `/ask/whoami` naming
   you), then the permission suite from "Day to day".

## Security

- **The password gate is on by default**, because the site is on the internet and
  Chiron's demo login page has one-click buttons for accounts with known passwords.
  Without it anyone could log in and ask questions on your Claude account. Use
  `--no-gate` only when something else guards the site, such as Cloudflare Access.
- **No one-click admin.** The deployment's login page keeps buttons only for the two
  limited demo accounts. `admin` (full access) signs in with its own password,
  `ADMIN_PASSWORD` in `deploy/.env`, which setup.sh generates; read it with
  `grep ADMIN_PASSWORD deploy/.env`. When something else already guards the site (an
  SSO in front of it, say), `ADMIN_BUTTON=1` in `deploy/.env` followed by
  `docker compose up -d --build chiron` puts the admin button back; admin then signs in
  with the demo password the button posts, and gets `ADMIN_PASSWORD` again once the
  line is removed and the container restarted. `admin` is a Django superuser: Chiron's
  admin views open for any staff account, but the Django admin at `/admin/`, where the
  data dictionary is edited (a collection's event date, say), needs it.
- **Ask answers only people logged into Chiron** (`CHIRON_MCP_REQUIRE_SESSION=1`), and
  refuses requests another site's page makes a visitor's browser send.
- **A question can only call Chiron.** Each answer runs Claude with every built-in tool
  (shell, files, web) switched off and only the Chiron tools allowed, so nobody can talk
  it into reading files on the server, the Claude login among them.
- **Chiron's published secret key is replaced** with a random one in `deploy/.env`.
  Django signs login sessions with it; the one in Chiron's repository is public.
- **Only the web service publishes a port.** Postgres, Chiron and Ask are reachable only
  inside Docker.
- **The app containers hold none of root's powers.** Chiron, Ask and the MCP service run
  as an ordinary user, with every Linux capability dropped and no way for a program
  inside to gain one (`no-new-privileges`), so a fault in the app stays an ordinary
  user's fault.
- **Only the code runner can reach Docker**, and only when the code tool is switched on
  (see "The code tool"). No other container is given Docker's socket.
- **Questions go to Anthropic** under the logged-in Claude account, with the figures
  and rows they return. Fine for synthetic data; check your rules before real data.
- `deploy/.env`, `deploy/gate.caddy` and `deploy/.gate-password` hold secrets. They are
  git-ignored; keep them that way, and do not paste them anywhere.

## When something goes wrong

| Symptom | Cause and fix |
| --- | --- |
| 502 from the site right after setup | Chiron is still building the demo; `docker compose logs -f chiron` |
| The new name does not resolve | A lookup made before the record existed can be cached for up to 30 minutes. Check with `dig +short chiron.example.org @1.1.1.1`; if that answers, wait, or flush the DNS cache |
| Certificate errors in `https` mode | Ports 80 and 443 do not reach this machine, the DNS name points elsewhere, or Cloudflare's proxy is on. `docker compose logs web` says which |
| Works from a phone, not from this Mac (https mode) | The router has no NAT loopback; `python3 check.py --here` checks it locally |
| check.py says "blocked by Cloudflare" | Cloudflare's bot protection rejected it before it reached you; the site itself is fine for browsers |
| "Ask is not connected to a Claude account" | Log the server in: `docker compose exec -it ask claude`, then `/login` |
| "Log in to Chiron first" in Ask | Open the site's Chiron login page and click a demo login button |
| `setup.sh` says a port is in use | Something else has 80 or 443; stop it, or use `--mode tunnel` |
| Login page says "CSRF verification failed" | The address in the browser differs from `PUBLIC_URL` in `deploy/.env`; re-run setup with the right `--domain` |

## Let Claude set it up

Paste this to Claude Code on the machine that will run it. Change the two lines at the
top; everything else refers to them.

````text
DOMAIN = chiron.example.org        (the address the site will have)
ZONE   = example.org               (the domain it belongs to)

Set up Chiron with its Ask tab on this Mac with Docker, reachable at https://DOMAIN.

Repo: https://github.com/ri-ds/chiron-mcp. Clone it to ~/chiron-mcp (or git pull if it is
already there) and work in ~/chiron-mcp/deploy. Read deploy/README.md first; it explains
every step below.

Limits: only touch this project (the chiron-ask Docker containers and ~/chiron-mcp). Ask
me before anything that deletes data (docker prune, docker compose down -v, removing
volumes), before using sudo, and before installing anything. Do not edit the repo's code.
Never print or paste the contents of deploy/.env, deploy/gate.caddy or
deploy/.gate-password, except the site password in the final summary.

1. Check that Docker Desktop is installed and running with at least 6 GB of memory, and
   that git, python3, openssl and nc exist. If something is missing, tell me.
2. Work out how DOMAIN will reach this Mac, and tell me what you found before changing
   anything: `dig +short NS ZONE` (Cloudflare nameservers mean tunnel mode is the easy
   choice), `dig +short DOMAIN @1.1.1.1`, this Mac's public IP (`curl -s https://api.ipify.org`),
   whether cloudflared is installed or running, and whether ports 80 or 443 are in use
   (`nc -z -w 1 127.0.0.1 80; nc -z -w 1 127.0.0.1 443`). Recommend a mode and wait for me
   to agree. For tunnel mode, walk me through creating a NEW tunnel (see "Tunnel mode, step
   by step" in the README) and wait while I put the token into deploy/.env myself. Never
   reuse a tunnel that already runs on this Mac.
3. If ~/Downloads/synthea-10k.chiron.tar.gz exists, add --import with that path. If it is
   not there, ask me whether I meant to copy it before going on.
4. Run ./setup.sh --domain DOMAIN --mode <mode> [--import ...] in the background, with
   its output in ~/chiron-mcp/deploy/setup.log, and follow the log until it prints
   "==> done" or fails. The first run takes about 10 minutes. If it fails, read
   `docker compose logs --tail 100 <service>`, fix the cause and re-run; it is safe to
   re-run.
5. Do not log in to Claude for me and do not type any password or token. When setup is
   done, tell me to open a separate Terminal window and run
   `cd ~/chiron-mcp/deploy && docker compose exec -it ask claude`, choose "Claude account
   with subscription" (or type /login), approve it in my browser, paste the code back, and
   type /exit. Wait until I say it is done.
6. Run python3 check.py and show me the output. Every line should PASS. If one fails, use
   the README's "When something goes wrong" table, fix it, and run it again. (A new DNS
   name can take up to 30 minutes to resolve everywhere.)
7. Finish with: the address, the site password (from deploy/.gate-password), which demo
   login button to click, how to keep this Mac awake (caffeinate -dims), and the README's
   "Undo it all after testing" steps for when I am done.
````

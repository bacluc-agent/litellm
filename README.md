# Wrapper chart for [litellm](https://github.com/BerriAI/litellm)

This wrapper chart is intended to be used in conjunction with [AppFlow](https://control.vshn.net/appflow/apps)

## Initial Setup

### Setup with VSHNPostgreSQL

Helm tries to install the dependencies before it installs manifests from the wrapper chart.
This fails due to postgres not being available.
This means the [VSHNPostgresql](/templates/vshnpostgresql.yaml) needs to be rendered locally and applied to the cluster before trying to roll out a deployment for the first time.

## Configuration

### Environment Variables

Apart from the usual AppFlow variables, additionally environment variable can be set via environment variables in CI/CD settings.
You need to have the APPFLOW_ prefix to inject them.

#### API-Keys to llm providers

In addition to setting them in the environment pipeline settings they need to be referenced in the model_list, like:

```yaml
      - model_name: "opencode/deepseek-v4"
        litellm_params:
          model: "openai/deepseek-v4"
          api_base: "os.environ/OPENCODE_API_BASE"
          api_key: "os.environ/OPENCODE_2_API_KEY"
```

### Namespace

The namespace is created via AppFlow.
Once the namespace is created we need to additionally set the label for the [solution-base-monitoring](https://github.com/appuio/component-solution-base-monitoring) and the cluster-monitoring label `openshift.io/cluster-monitoring: "true"`.

## Model abstractions

That the users don't have to think about the model to use,
and that some common use cases work all the time,
it is possible to define abstract model names like `chat` or `coding`.
But then, all these fallbacks would lead to alerts.
So the pattern for the "catchAll" fallbacks where it is really a problem when they fail is that
they contain the word "fallback", e.g. `opencode-fallback/glm-5.3`.

## Local Docker Compose setups

Two self-contained local setups reproduce the prod VSHN litellm configuration:

- `compose.yaml` (`litellm-local`): one `litellm` instance on `http://localhost:4000`.
- `compose.multi.yaml` (`litellm-local-multi`): two `litellm` instances (`litellm-1`, `litellm-2`) behind Caddy on `http://localhost:4000`.

Prerequisites: Docker with Docker Compose. The committed `local/config.yaml` is already rendered from the prod Helm values; regenerating it with `./scripts/render-local-config.sh` uses Dockerized Helm and may need network access to download chart dependencies.

### Configure

```bash
cp .env.example .env
```

Fill in `.env` (gitignored):

- `PROXY_MASTER_KEY`: the litellm master key and the API key opencode sends.
- `OPENROUTER_API_KEY`, `PHOENIQS_API_KEY` (with `PHOENIQS_API_BASE`): provider keys and endpoint.
- `OPENCODE_1_API_KEY`..`OPENCODE_5_API_KEY`: slot 1 backs the abstract models (`chat`, `coding`, ...), slot 3 is used by `opencode-fallback/*`, and slots 2, 4 and 5 are rotation entries for `opencode/*`.
- `OPENCODE_API_BASE` and `PHOENIQS_API_BASE` default to the prod endpoints.

### Single instance

```bash
docker compose up -d
docker compose ps
curl -i http://localhost:4000/health/readiness
export PROXY_MASTER_KEY=$(grep '^PROXY_MASTER_KEY=' .env | cut -d= -f2-)
curl -i -H "Authorization: Bearer $PROXY_MASTER_KEY" http://localhost:4000/v1/models
curl -sS -H "Authorization: Bearer $PROXY_MASTER_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"chat","messages":[{"role":"user","content":"ping"}]}' \
  http://localhost:4000/v1/chat/completions
```

Without auth, `/v1/models` returns 401 like prod. With placeholder/dummy provider keys, chat requests reproduce the prod-like provider auth or fallback errors.

### Two instances behind Caddy

Run only one setup at a time on port 4000. Switch with `docker compose down -v`, then:

```bash
docker compose -f compose.multi.yaml up -d
docker compose -f compose.multi.yaml ps
```

Caddy round-robins between `litellm-1:4000` and `litellm-2:4000`, checks `/health/readiness`, and reports the chosen backend in `X-Upstream`:

```bash
export PROXY_MASTER_KEY=$(grep '^PROXY_MASTER_KEY=' .env | cut -d= -f2-)
for i in 1 2 3 4; do
  curl -sS -o /dev/null -D - -H "Authorization: Bearer $PROXY_MASTER_KEY" http://localhost:4000/v1/models | grep -i '^X-Upstream:'
done
docker compose -f compose.multi.yaml logs -f
```

### Lifecycle and configuration

- `local/config.yaml` is bind-mounted read-only (`:ro`). Edit the chart values, regenerate with `./scripts/render-local-config.sh`, then restart or recreate the litellm services.
- Check committed config drift with `./scripts/render-local-config.sh --check`.
- `.env` is read only when containers are created; after editing `.env`, recreate with `docker compose up -d --force-recreate` (or the multi-file equivalent).
- Reset all local state, including Postgres, with `docker compose down -v` or `docker compose -f compose.multi.yaml down -v`.

### Point opencode at the local proxy

Set the base URL to `http://localhost:4000/v1` and the API key to `PROXY_MASTER_KEY`, using `@ai-sdk/openai-compatible`:

```json
{
  "provider": {
    "litellm": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "Local litellm",
      "options": {
        "baseURL": "http://localhost:4000/v1",
        "apiKey": "{env:PROXY_MASTER_KEY}"
      },
      "models": {
        "chat": { "name": "chat" }
      }
    }
  }
}
```

### Reproduction and debugging notes

- Redis is not configured, matching prod (`store_model_in_db: true` uses Postgres).
- In the two-instance setup, cooldown state is per litellm replica; requests served by different replicas can behave differently while Postgres state is shared.
- The local Postgres is throwaway (`litellm`/`litellm`, database `litellm_prod`); do not use real credentials or data.

## Fake LLM upstreams (local testing)

Configurable mock upstreams for testing litellm fallback, cooldown, timeout and error handling without calling real providers. They accept dummy API keys only and never forward requests anywhere. Implemented with Python stdlib (`local/fake-llm/server.py`, `local/fake-llm/Dockerfile`), configured via env vars and/or a JSON config file (`local/fake-llm/config.example.json`), and added as an additive overlay `compose.fake-llm.yaml` that defines only fake services (no litellm overrides, no host ports).

### Start

Add the overlay to either existing setup (run one setup at a time on port 4000):

```bash
# Single instance
docker compose -f compose.yaml -f compose.fake-llm.yaml up -d --build

# Two instances behind Caddy
docker compose -f compose.multi.yaml -f compose.fake-llm.yaml up -d --build
```

The fake services are reachable inside the compose network by service name on port 8080 (e.g. `http://fake-llm-ok:8080`). `GET /health` always returns 200 unless explicitly configured otherwise.

### Point litellm at a fake upstream

Set these in `.env` (gitignored) and recreate litellm with `docker compose -f compose.yaml -f compose.fake-llm.yaml up -d --force-recreate` (or the multi-file equivalent):

```dotenv
OPENCODE_GO_API_BASE=http://fake-llm-ok:8080/v1
PHOENIQS_API_BASE=http://fake-llm-ok:8080
OPENROUTER_API_BASE=http://fake-llm-ok:8080
REQUEST_TIMEOUT=30
```

- `OPENCODE_GO_API_BASE` is the real knob for `opencode_go/*` in litellm 1.112.3; `OPENCODE_API_BASE` is not used by this provider path.
- `PHOENIQS_API_BASE` backs `swiss/*` and `swiss-phoeniqs/*`; `OPENROUTER_API_BASE` backs `openrouter/*` and `openrouter-fallback/*`.
- `REQUEST_TIMEOUT` defaults to 6000s in litellm, so set a short value (e.g. `30`) when testing `fake-llm-timeout` or slow responses.
- Dummy keys such as `sk-fake` are sufficient for all provider key variables.

Swap `fake-llm-ok` for any service below to test that failure mode. The fake server implements OpenAI chat completions (JSON + SSE), embeddings, `/v1/models`, Anthropic `/v1/messages` (JSON + SSE), and Gemini `generateContent` / `streamGenerateContent?alt=sse`, echoing the requested model.

### Service matrix

| Service | Behavior |
| --- | --- |
| `fake-llm-ok` | Always succeeds for all models |
| `fake-llm-fail-401` | Always 401 |
| `fake-llm-fail-403` | Always 403 |
| `fake-llm-fail-404` | Always 404 |
| `fake-llm-fail-429` | Always 429 |
| `fake-llm-fail-500` | Always 500 |
| `fake-llm-fail-502` | Always 502 |
| `fake-llm-fail-503` | Always 503 |
| `fake-llm-timeout` | Sleeps 120000ms, then returns 504 (litellm client times out first with short `REQUEST_TIMEOUT`) |
| `fake-llm-malformed` | 200 with invalid JSON |
| `fake-llm-intermittent` | Every 2nd request fails with 500 (`FAKE_LLM_EVERY_N=2`, `FAKE_LLM_FAIL_PERCENT=0`, `FAKE_LLM_SEED=42`) |

### Customize behavior

Env vars on any fake service: `FAKE_LLM_MODE` (`ok|error|timeout|malformed`), `FAKE_LLM_STATUS`, `FAKE_LLM_BODY`, `FAKE_LLM_LATENCY_MS`, `FAKE_LLM_MALFORMED_KIND` (`invalid_json|empty_body|wrong_schema|bad_sse`), `FAKE_LLM_EVERY_N`, `FAKE_LLM_FAIL_PERCENT` (0-100), `FAKE_LLM_SEED`, `FAKE_LLM_WARMUP_OK`, `FAKE_LLM_INTERMITTENT_ENABLED`, `FAKE_LLM_FAIL_MODE`, `FAKE_LLM_FAIL_STATUS`, `FAKE_LLM_FAIL_BODY`, `FAKE_LLM_FAIL_LATENCY_MS`, `FAKE_LLM_FAIL_MALFORMED_KIND`, `FAKE_LLM_HEALTH_MODE`, `FAKE_LLM_HOST`, `FAKE_LLM_PORT`, and `FAKE_LLM_CONFIG` (path to a JSON config file).

For per-model or per-endpoint rules, mount a JSON config file (see `local/fake-llm/config.example.json`) via a compose override file, e.g. `compose.fake-llm.custom.yaml`:

```yaml
services:
  fake-llm-ok:
    environment:
      FAKE_LLM_CONFIG: /etc/fake-llm/config.json
    volumes:
      - ./local/fake-llm/config.example.json:/etc/fake-llm/config.json:ro
```

Run with `docker compose -f compose.yaml -f compose.fake-llm.yaml -f compose.fake-llm.custom.yaml up -d --force-recreate`. JSON config values override env vars. Precedence per request: `health` > first matching `rules` entry (glob `*` on `method`, `path`, `model`, plus `stream`) > intermittent trigger > `default`.

Intermittent failures are deterministic: `every_n` triggers on request numbers divisible by N, and `percent` uses a seeded hash of `(seed, request_number)` rather than pure randomness. Health checks do not advance the counter; the counter resets when the fake container restarts.

### Caveats and cleanup

- `cooldown_time: 3600` in `local/config.yaml` is in-memory per litellm replica; restart the litellm replicas (`docker compose ... up -d --force-recreate litellm` / `litellm-1 litellm-2`) to reset cooldowns between tests.
- `REQUEST_TIMEOUT` defaults to 6000s, so slow/timeout upstreams will appear to hang unless overridden.
- Remove the fake services and all local state with `docker compose -f compose.yaml -f compose.fake-llm.yaml down -v --remove-orphans` (or the `compose.multi.yaml` equivalent).

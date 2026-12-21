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

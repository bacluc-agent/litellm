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
      - model_name: "public/opencode/deepseek-v4-pro"
        litellm_params:
          model: "openai/deepseek-v4-pro"
          api_base: "os.environ/OPENCODE_API_BASE"
          api_key: "os.environ/OPENCODE_2_API_KEY"
```

### Namespace

The namespace is created via AppFlow.
Once the namespace is created we need to additionally set the label for the [solution-base-monitoring](https://github.com/appuio/component-solution-base-monitoring) and the cluster-monitoring label `openshift.io/cluster-monitoring: "true"`.

## Model abstractions

That the users don't have to think about the model to use,
and that some common use cases work all the time,
it is possible to define abstract model names like `public/chat` or `public/coding`.
But then, all these fallbacks would lead to alerts.
So the pattern for the "catchAll" fallbacks where it is really a problem when they fail is that
they contain the word "fallback", e.g. `public/opencode-fallback/glm-5.3`.

The previously un-prefixed public names are now exposed under the `public/` prefix: the
8 model abstractions `chat`, `chat+thinking`, `web-research`, `fast`, `coding`,
`coding+thinking`, `complex-coding` and `embedding`, plus the 11 `opencode/<model>`
deepseek/glm/qwen/kimi family models (`opencode/deepseek-v4-pro`,
`opencode/deepseek-v4.1-flash`, `opencode/glm-5.3`, `opencode/glm-5.3-flash`,
`opencode/glm-5.2`, `opencode/kimi-k3.1-pro`, `opencode/kimi-k3`,
`opencode/kimi-k2.7-code`, `opencode/qwen3.8-max`, `opencode/qwen3.8-flash`,
`opencode/qwen3.7-plus`).

For backwards compatibility, exactly these old names still work as
`router_settings.model_group_alias` entries pointing at their `public/*` equivalent.
The other previously un-prefixed names are intentionally **not** aliased: the non-family
`opencode/<model>` models (gpt/claude/gemini/minimax/longcat/step/beam/mimo/hy), and the
`openrouter/*`, `openrouter-fallback/*` and `opencode-fallback/*` wildcard groups.

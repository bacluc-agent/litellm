#!/usr/bin/env bash
set -euo pipefail

# renovate: datasource=docker depName=ghcr.io/appuio/helm-v4
HELM_VERSION=4.3.0
# renovate: datasource=docker depName=prom/prometheus
PROM_VERSION=v3.5.0

tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT

docker run --rm -v "$PWD:/data:ro" -w /data "ghcr.io/appuio/helm-v4:$HELM_VERSION" /bin/helm \
  template test . --namespace rabbitmq \
  -f values.yaml -f test/values/prometheus-rules.yaml \
  --show-only templates/prometheusrules.yaml \
  | sed -e '1,/^spec:$/d' -e 's/^  //' > "$tmpdir/rules.yml"

cp test/prometheus-rules.test.yaml "$tmpdir/"

docker run --rm --user "$(id -u):$(id -g)" -v "$tmpdir:/data" -w /data \
  --entrypoint promtool "prom/prometheus:$PROM_VERSION" check rules rules.yml

docker run --rm --user "$(id -u):$(id -g)" -v "$tmpdir:/data" -w /data \
  --entrypoint promtool "prom/prometheus:$PROM_VERSION" test rules prometheus-rules.test.yaml

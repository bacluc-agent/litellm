#!/bin/sh

set -eu

key="llm.vshn/config-hash"
current=$(
  for ref in $WATCH_REFS; do
    kubectl get "$ref" -o jsonpath='{.data}' --ignore-not-found
  done | sha256sum | cut -d' ' -f1
)
previous=$(kubectl get "deploy/$DEPLOYMENT_NAME" -o jsonpath="{.metadata.annotations.llm\.vshn/config-hash}" --ignore-not-found)
if [ "$current" != "$previous" ] && [ "$previous" != "" ]; then
  kubectl rollout restart "deploy/$DEPLOYMENT_NAME"
fi
kubectl annotate "deploy/$DEPLOYMENT_NAME" "$key=$current" --overwrite

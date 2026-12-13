#!/bin/sh
# Installs the chart in a temporary kind cluster, upgrades it and runs the smoke test.
# Needs Docker, kind, kubectl, Helm and the images that `docker compose build` makes.
set -eu
cd "$(dirname "$0")/../../.."
export KUBECONFIG="${TMPDIR:-/tmp}/support-app-kind.yaml"
cluster=support-app-chart
port=18080

finish() {
    result=$?
    if [ "$result" -ne 0 ]; then
        kubectl get pods,jobs || true
        kubectl describe pods -l app.kubernetes.io/name=support-app | tail -n 60 || true
        kubectl logs -l app.kubernetes.io/name=support-app --prefix --tail 30 || true
    fi
    kind delete cluster --name "$cluster"
    exit "$result"
}
trap finish EXIT

chart=deploy/helm/support-app
set -- --set "publicUrl=http://localhost:$port" --set existingSecret=support-app \
    --set image.tag=local --set env.SUPPORTAPP_STORAGE_URL=s3://supportapp \
    --set env.AWS_ENDPOINT=http://storage:8333 --set-string env.AWS_ALLOW_HTTP=true \
    --set env.AWS_REGION=us-east-1
helm lint --strict "$chart" "$@"

kind create cluster --name "$cluster" --wait 120s
kind load docker-image --name "$cluster" support-app/api:local support-app/web:local
# The API server checks these too, although no controller serves them here.
helm template support-app "$chart" "$@" --set ingress.enabled=true --set ingress.tlsSecret=tls \
    | kubectl apply --dry-run=server -f -

kubectl apply -f deploy/helm/ci/dependencies.yaml
kubectl wait --for=condition=Available --timeout=300s deployment/postgres deployment/storage

helm install support-app "$chart" "$@" --wait --timeout 5m
helm upgrade support-app "$chart" "$@" --set api.replicas=1 --wait --timeout 5m
kubectl exec deployment/support-app-api -- \
    python -m supportapp.cli demo --password demo-password

kubectl port-forward service/support-app-web "$port:80" >/dev/null &
forward=$!
sleep 3
BASE_URL="http://127.0.0.1:$port" "${PYTHON:-python3}" scripts/dev.py smoke
kill "$forward"

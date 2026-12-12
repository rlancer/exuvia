#!/usr/bin/env bash
# Runs one of the container job's post-build deployment checks (ci.yml) so
# several of them can run side by side through bg.sh on distinct ports.
#
#   container-checks.sh hub-e2e     container mode (ephemeral port)
#   container-checks.sh compose     deploy/compose.yaml on :7420
#   container-checks.sh swarm       deploy/swarm.yaml on :7421
#   container-checks.sh swarm-exec  deploy/swarm.yaml + swarm-executor.yaml on :7423
set -euo pipefail

case "${1:-}" in
  hub-e2e)
    CONTAINER_ENGINE=docker E2E_IMAGE=exuvia:ci E2E_SKIP_BUILD=1 \
      python3 tests/e2e/container_e2e.py
    ;;
  compose)
    export EXUVIA_IMAGE=exuvia:ci
    export EXUVIA_API_TOKEN=ci-token
    export EXUVIA_PORT=7420
    export E2E_URL=http://127.0.0.1:7420
    export E2E_TOKEN=ci-token
    docker compose -f deploy/compose.yaml up -d --wait --wait-timeout 120
    status=0
    python3 tests/e2e/container_e2e.py || {
      status=$?
      docker compose -f deploy/compose.yaml logs || true
    }
    docker compose -f deploy/compose.yaml down -v || true
    exit "$status"
    ;;
  swarm)
    export EXUVIA_IMAGE=exuvia:ci
    export EXUVIA_PORT=7421
    export E2E_URL=http://127.0.0.1:7421
    export E2E_TOKEN=ci-token
    docker stack deploy -c deploy/swarm.yaml --resolve-image never --detach=false exuvia
    status=0
    python3 tests/e2e/container_e2e.py || {
      status=$?
      docker service ps --no-trunc exuvia_hub || true
      docker service logs exuvia_hub || true
    }
    docker stack rm exuvia || true
    exit "$status"
    ;;
  swarm-exec)
    export EXUVIA_IMAGE=exuvia:ci
    export EXUVIA_PORT=7423
    export E2E_URL=http://127.0.0.1:7423
    export E2E_TOKEN=ci-token
    export E2E_SEPARATE_EXECUTOR=1
    docker stack deploy -c deploy/swarm.yaml -c deploy/swarm-executor.yaml \
      --resolve-image never --detach=false exuvia-exec
    status=0
    python3 tests/e2e/container_e2e.py || {
      status=$?
      for s in hub executor; do
        docker service ps --no-trunc "exuvia-exec_$s" || true
        docker service logs "exuvia-exec_$s" || true
      done
    }
    docker stack rm exuvia-exec || true
    exit "$status"
    ;;
  *)
    echo "usage: container-checks.sh {hub-e2e|compose|swarm|swarm-exec}" >&2
    exit 2
    ;;
esac

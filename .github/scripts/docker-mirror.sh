#!/usr/bin/env bash
# Route anonymous Docker Hub pulls through Google's public cache (mirror.gcr.io)
# so shared GitHub-hosted runner IPs do not trip Docker Hub 429 rate limits (#573).
set -euo pipefail

cfg=/etc/docker/daemon.json
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT

if [ -s "$cfg" ]; then
  jq '.["registry-mirrors"] = ((.["registry-mirrors"] // []) + ["https://mirror.gcr.io"] | unique)' "$cfg" > "$tmp"
else
  printf '{"registry-mirrors": ["https://mirror.gcr.io"]}\n' > "$tmp"
fi

sudo install -m 0644 "$tmp" "$cfg"
sudo systemctl restart docker
for _ in $(seq 1 30); do
  if docker info >/dev/null 2>&1; then
    exit 0
  fi
  sleep 1
done
echo "docker daemon did not become ready after configuring registry-mirrors" >&2
exit 1

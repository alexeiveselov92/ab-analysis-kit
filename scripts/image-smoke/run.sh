#!/usr/bin/env bash
# A live smoke of the `abk serve` image on PostgreSQL (m17 APP-4's DoD, run at
# the APP-9 exit gate). Needs only Docker and python3 on the host.
#
#   scripts/image-smoke/run.sh                 # build the image from this checkout
#   IMAGE=ghcr.io/<owner>/ab-analysis-kit:0.10.2 SKIP_BUILD=1 scripts/image-smoke/run.sh
#
# The image plays both of its roles against one PostgreSQL: a scheduled job
# (`abk run`) computes the scaffolded example, then the hosted door (`abk serve`)
# answers it to a gateway-shaped client. The call through a real gateway — its
# Accept header, its identity header — is the deployment's own step.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
IMAGE="${IMAGE:-abkit:smoke}"
TAG="abk-smoke-$$"
WORK="$(mktemp -d)"
EXP=example_signup_test
MCP_TOKEN="mcp-$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')"
WEB_TOKEN="web-$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')"
PG_PASSWORD="pg-$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"

cleanup() {
  docker rm -f "$TAG-serve" "$TAG-pg" >/dev/null 2>&1 || true
  docker network rm "$TAG" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

if [ -z "${SKIP_BUILD:-}" ]; then
  echo "── building $IMAGE"
  docker build -q -t "$IMAGE" "$ROOT" >/dev/null
fi

echo "── PostgreSQL + the seed"
docker network create "$TAG" >/dev/null
docker run -d --name "$TAG-pg" --network "$TAG" --network-alias pg \
  -e POSTGRES_PASSWORD="$PG_PASSWORD" -e POSTGRES_DB=warehouse postgres:16-alpine >/dev/null
# pg_isready answers during initdb's temporary server too, which then shuts
# down; the init is over only once the entrypoint says so. The logs are read
# into a variable: `docker logs | grep -q` can die of SIGPIPE under pipefail
# even when the line is there.
pg_ready=
for _ in $(seq 90); do
  pg_logs="$(docker logs "$TAG-pg" 2>&1 || true)"
  if [[ "$pg_logs" == *"PostgreSQL init process complete"* ]] &&
    docker exec "$TAG-pg" pg_isready -U postgres -d warehouse >/dev/null 2>&1; then
    pg_ready=1
    break
  fi
  sleep 1
done
if [ -z "$pg_ready" ]; then
  echo "PostgreSQL did not finish its init within 90s" >&2
  docker logs "$TAG-pg" >&2
  exit 1
fi
docker exec -i -e PGOPTIONS="-c client_min_messages=warning" "$TAG-pg" psql -q -U postgres -d warehouse -v ON_ERROR_STOP=1 \
  <"$HERE/seed_postgres.sql" >/dev/null

echo "── abk init (in the image), pointed at PostgreSQL"
as_me=(--user "$(id -u):$(id -g)" -e HOME=/tmp)
docker run --rm "${as_me[@]}" -v "$WORK:/w" -w /w "$IMAGE" init demo >/dev/null
cat >"$WORK/demo/profiles.yml" <<YAML
default_profile: smoke
profiles:
  smoke:
    type: postgres
    host: pg
    port: 5432
    user: postgres
    password: "{{ env_var('ABK_SMOKE_PG_PASSWORD') }}"
    database: warehouse
    internal_schema: abkit_internal
    data_schema: analytics
YAML

echo "── the job role: abk run"
docker run --rm "${as_me[@]}" --network "$TAG" -e ABK_SMOKE_PG_PASSWORD="$PG_PASSWORD" \
  -v "$WORK/demo:/projects/demo" -w /projects/demo "$IMAGE" run --select "$EXP" | tail -n 4

echo "── the serve role: abk serve (read-only mount)"
docker run -d --name "$TAG-serve" --network "$TAG" -p 127.0.0.1::8000 \
  -e ABK_SMOKE_PG_PASSWORD="$PG_PASSWORD" \
  -e ABK_SERVE_PROJECTS=/projects/demo \
  -e ABK_SERVE_MCP_TOKEN="$MCP_TOKEN" -e ABK_SERVE_WEB_TOKEN="$WEB_TOKEN" \
  -e ABK_SERVE_MCP_IDENTITY_HEADER=X-Identity -e ABK_SERVE_WEB_IDENTITY_HEADER=X-Identity \
  -v "$WORK/demo:/projects/demo:ro" "$IMAGE" >/dev/null
PORT="$(docker port "$TAG-serve" 8000/tcp | head -n1 | sed 's/.*://')"
# the image's HEALTHCHECK probes every 30 s: give it three probes
for _ in $(seq 100); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' "$TAG-serve")" = healthy ] && break
  if [ "$(docker inspect -f '{{.State.Running}}' "$TAG-serve")" != true ]; then
    docker logs "$TAG-serve"; exit 1
  fi
  sleep 1
done
status="$(docker inspect -f '{{.State.Health.Status}}' "$TAG-serve")"
uid="$(docker exec "$TAG-serve" id -u)"
echo "  container: $status, user $uid"
if [ "$status" != healthy ]; then
  echo "the serve container is $status, not healthy" >&2
  docker logs "$TAG-serve" >&2
  exit 1
fi
if [ "$uid" != 10001 ]; then
  echo "the serve container runs as uid $uid, not the image's non-root 10001" >&2
  exit 1
fi

echo "── the gateway-shaped client"
if ! python3 "$HERE/check.py" "http://127.0.0.1:$PORT" "$MCP_TOKEN" "$WEB_TOKEN" "$EXP"; then
  docker logs "$TAG-serve" >&2 # before the trap removes the container
  exit 1
fi

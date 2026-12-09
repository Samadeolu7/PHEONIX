#!/usr/bin/env bash
# Build (or rebuild) the private OSRM street-routing data for the Staff
# Location Map, then start the server and check it answers.
#
# Run on the server from the deploy folder:
#   cd /opt/phoenix-kti && bash osrm/setup-osrm.sh
#
# Safe to re-run every few months to pick up new streets. Routing is down
# for the few minutes the rebuild takes; the map just draws journeys without
# following streets meanwhile.
#
# Optional overrides in .env (see docker-compose.yml):
#   OSRM_BBOX=min_lon,min_lat,max_lon,max_lat   area to keep (default Lagos + Ogun)
#   OSRM_PBF_URL=...                             OpenStreetMap extract to download
set -euo pipefail

cd "$(dirname "$0")/.."

if ! docker compose config --services >/dev/null 2>&1; then
  echo "ERROR: run this from the folder holding docker-compose.yml (e.g. /opt/phoenix-kti)." >&2
  exit 1
fi

# The routing data needs about 1-2 GB of memory to build for Lagos + Ogun.
avail_mb=$(awk '/MemAvailable/ {print int($2 / 1024)}' /proc/meminfo 2>/dev/null || echo 0)
if [ "${avail_mb:-0}" -gt 0 ] && [ "$avail_mb" -lt 1500 ]; then
  echo "WARNING: only ${avail_mb} MB of memory available; the build may be killed." >&2
  echo "         Free some memory or narrow OSRM_BBOX, then try again." >&2
fi

echo "==> 1/4 Downloading and cutting the OpenStreetMap extract..."
docker compose --profile routing-setup run --rm osrm_download

echo "==> 2/4 Stopping the routing server while its files are rebuilt..."
docker compose --profile routing stop osrm 2>/dev/null || true

echo "==> 3/4 Building routing data (walking profile)..."
docker compose --profile routing-setup run --rm osrm_build

echo "==> 4/4 Starting the routing server..."
docker compose --profile routing up -d osrm

for i in $(seq 1 30); do
  status=$(docker inspect --format='{{.State.Health.Status}}' phoenix_kti_osrm 2>/dev/null || echo starting)
  [ "$status" = "healthy" ] && break
  if [ "$i" = "30" ]; then
    echo "ERROR: OSRM did not become healthy." >&2
    docker compose --profile routing logs --tail=40 osrm >&2
    exit 1
  fi
  sleep 5
done

echo "==> Checking a route near Ibafo from the backend container..."
if docker compose ps -q backend >/dev/null 2>&1 && [ -n "$(docker compose ps -q backend)" ]; then
  docker compose exec -T backend python - <<'PY'
import json, urllib.request
url = "http://osrm:5000/route/v1/foot/3.4300,6.7300;3.4400,6.7400?overview=false"
data = json.load(urllib.request.urlopen(url, timeout=10))
assert data.get("code") == "Ok", data
print(f"   OK: {data['routes'][0]['distance']:.0f} m walking route found")
PY
else
  echo "   (backend not running; skipped)"
fi

cat <<'EOF'

Done. If not already set, add these to .env and restart:
  COMPOSE_PROFILES=routing
  LOCATION_ROUTING_ENABLED=1
  LOCATION_ROUTING_BASE_URL=http://osrm:5000
  LOCATION_ROUTING_PROFILE=foot

  docker compose up -d osrm backend
EOF

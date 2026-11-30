set -eu

# Managed E2E starts API/workers/relay in-process; compose only supplies Postgres/Temporal/S3.
# ClamAV is skipped — workers use an in-process fake scanner.
cp .env.example .env
mkdir -p ci-reports

wait_tcp() {
  local port="$1" name="$2" seconds="${3:-180}"
  local i=0
  until bash -c "echo >/dev/tcp/127.0.0.1/${port}" 2>/dev/null; do
    i=$((i + 1))
    if (( i > seconds )); then
      printf '%s did not become ready on :%s\n' "$name" "$port" >&2
      docker compose ps -a | tee ci-reports/e2e-compose-ps.log
      docker compose logs --no-color --tail=200 | tee ci-reports/e2e-compose-logs.log
      return 1
    fi
    sleep 1
  done
  printf '%s ready on :%s\n' "$name" "$port"
}

docker compose up -d --wait postgres rustfs
docker compose run --rm storage-init

docker compose up -d temporal
wait_tcp 5435 postgres
wait_tcp 9000 rustfs
wait_tcp 7233 temporal
docker compose run --rm temporal-namespace

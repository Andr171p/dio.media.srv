set -eu

mkdir -p ci-reports
docker compose logs --no-color > ci-reports/e2e-compose.log || true
docker compose down -v --remove-orphans || true

set -eu

# Managed E2E starts API/workers/relay in-process; compose only supplies Postgres/Temporal/S3.
# ClamAV is skipped — workers use an in-process fake scanner.
cp .env.example .env
mkdir -p ci-reports
sudo apt-get update
sudo apt-get install -y ffmpeg libvips42t64

# Silero VAD ONNX for transcription worker (committed fixture; fetch if missing).
VAD_MODEL="tests/resources/models/silero_vad.onnx"
if [ ! -f "$VAD_MODEL" ]; then
  mkdir -p tests/resources/models
  curl -fsSL -o "$VAD_MODEL" \
    "https://github.com/snakers4/silero-vad/raw/v5.1/src/silero_vad/data/silero_vad.onnx"
fi
export SILERO_VAD_MODEL_PATH="${SILERO_VAD_MODEL_PATH:-$PWD/$VAD_MODEL}"
printf 'SILERO_VAD_MODEL_PATH=%s\n' "$SILERO_VAD_MODEL_PATH" >> .env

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

docker compose up -d --wait postgres rustfs rabbit
docker compose run --rm storage-init

docker compose up -d temporal
wait_tcp 5435 postgres
wait_tcp 9000 rustfs
wait_tcp 7233 temporal
wait_tcp 5672 rabbit
docker compose run --rm temporal-namespace

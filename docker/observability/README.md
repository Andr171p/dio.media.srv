# Локальный мониторинг (OTLP → Prometheus → Grafana)

Вариант **A**: приложение шлёт OTLP HTTP на collector; Prometheus скрейпит collector; Grafana читает Prometheus.

```bash
docker compose up -d otel-collector prometheus grafana
```

| Сервис | URL |
|---|---|
| Grafana | http://localhost:3000 (`admin` / `admin`) |
| Load overview | http://localhost:3000/d/media-load-overview/media-load-overview |
| Processing | http://localhost:3000/d/media-processing/media-processing |
| Prometheus | http://localhost:9090 |
| Collector Prom | http://localhost:8889/metrics |
| OTLP HTTP | `http://127.0.0.1:4318` |

## Env для API / workers (host ManagedStack / load)

```bash
OBSERVABILITY_ENABLED=true
OTEL_SERVICE_NAME=media-api          # обязательно; у workers — своё имя
OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
OTEL_METRIC_EXPORT_INTERVAL=5000     # опционально, быстрее видно на load
```

Load-сессия включает это сама:

```bash
uv run python -m tests.load.harness.run_load_session --keep-seconds 90
```

После load смотрите **Media Processing** (jobs rate, fail ratio, prepare/recognize p95, reuse, provider errors, purge).

Domain metrics живут в `src/infra/observability/metrics.py` (`media.processing.*` / `media.transcription.*`); в Prometheus — с префиксом `otel_`.

## Важно

- `/metrics` на Media API **не нужен** — scrape идёт с `otel-collector:8889`.
- Без collector при `OBSERVABILITY_ENABLED=true` в логах будут ошибки export на `:4318`.
- Traces сейчас только в debug-логах collector; для UI трейсов добавьте Tempo/Jaeger отдельно.
- Grafana подхватывает JSON из `docker/observability/grafana/provisioning/dashboards/json/` (reload ~30s или restart grafana).

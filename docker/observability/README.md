# Локальный мониторинг (OTLP → Prometheus → Grafana)

Вариант **A**: приложение шлёт OTLP HTTP на collector; Prometheus скрейпит collector; Grafana читает Prometheus.

```bash
docker compose up -d otel-collector prometheus grafana
```

| Сервис | URL |
|---|---|
| Grafana | http://localhost:3000 (`admin` / `admin`) |
| Dashboard | http://localhost:3000/d/media-load-overview/media-load-overview |
| Prometheus | http://localhost:9090 |
| Collector Prom | http://localhost:8889/metrics |
| OTLP HTTP | `http://127.0.0.1:4318` |

## Env для API / workers (host ManagedStack / load)

```bash
OBSERVABILITY_ENABLED=true
OTEL_SERVICE_NAME=media-api          # обязательно; у workers — своё имя
OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
```

Load-сессия включает это сама:

```bash
uv run python -m tests.load.harness.run_load_session --keep-seconds 90
```

## Важно

- `/metrics` на Media API **не нужен** — scrape идёт с `otel-collector:8889`.
- Без collector при `OBSERVABILITY_ENABLED=true` в логах будут ошибки export на `:4318`.
- Traces сейчас только в debug-логах collector; для UI трейсов добавьте Tempo/Jaeger отдельно.

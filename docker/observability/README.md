# Локальный мониторинг (Prometheus + Grafana)

Нужен для наблюдения за load/e2e прогонами.

```bash
docker compose up -d prometheus grafana
```

- Prometheus: http://localhost:9090  
- Grafana: http://localhost:3000 (admin/admin по умолчанию)

Datasource Prometheus провижинится автоматически. Дашборд **Media Load Overview** — стартовый; дополняйте метриками DDF/`/metrics` API и Temporal по мере необходимости.

`prometheus.yml` скрейпит `host.docker.internal:18080/metrics` (managed E2E API). Если метрики на другом порту — поправьте targets.

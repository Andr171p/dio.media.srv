# Provider Simulator

Test-only FastAPI service virtualizing AI Tunnel and Yandex SpeechKit HTTP contracts.

See [docs/development/provider-simulator.md](../../../docs/development/provider-simulator.md).

```bash
uv run uvicorn tests.support.provider_simulator.app:app --host 127.0.0.1 --port 18181
```

Admin: `/__admin/reset`, `/__admin/scenario`, `/__admin/counters`.

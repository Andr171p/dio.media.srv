# Live smoke

Минимальные проверки **реальных** AI Tunnel / SpeechKit. Платные, вне default CI.

```bash
MEDIA_LIVE=1 uv run pytest tests/live -m live_provider -v
```

Требуются реальные `AITUNNEL_*` / `SPEECHKIT_*` в окружении. Цель — совместимость контракта, не качество ASR и не нагрузка.

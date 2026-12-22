"""ASGI entry managed-стека для load: e2e app и env overrides поверх ``apply_e2e_env``.

``apply_e2e_env`` при импорте e2e app перечитывает ``.env`` и принудительно направляет OCR в симулятор Yandex,
а часть конфигов API создаётся уже при импорте ``src.api.app``. Поэтому overrides из ``MEDIA_LOAD_ENV_OVERRIDES``
применяются сразу после каждого вызова ``apply_e2e_env`` в этом процессе.
"""

import json
import os

from tests.e2e.harness import env

_OVERRIDES: dict[str, str] = json.loads(os.environ.get("MEDIA_LOAD_ENV_OVERRIDES", "{}"))
_apply_e2e_env = env.apply_e2e_env


def _apply_with_overrides(*, providers: env.ProviderMode | None = None) -> None:
    _apply_e2e_env(providers=providers)
    os.environ.update(_OVERRIDES)


env.apply_e2e_env = _apply_with_overrides

from tests.e2e.harness.app import app

__all__ = ["app"]

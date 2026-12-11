"""
# Lifecycle и Dependency Injection

Следует создавать один экземпляр ``PillowImagePreparer`` на весь worker, a не на каждую activity,
так как semaphore должен быть общим для всех параллельных операций.

```python
from concurrent.futures import ThreadPoolExecutor

from src.infrastructure.imaging.pillow import PillowConfig, PillowImagePreparer


Pillow_config = PillowConfig()

Image_executor = ThreadPoolExecutor(
    max_workers=pillow_config.max_concurrent_preparations,
    thread_name_prefix="media-imaging",
)

Image_preparer = PillowImagePreparer(pillow_config, executor=image_executor)
```
"""

from .config import PillowConfig
from .preparation import PillowImagePreparer

__all__ = ["PillowConfig", "PillowImagePreparer"]

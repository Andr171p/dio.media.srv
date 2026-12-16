CHAT_COMPLETIONS_ENDPOINT = "https://api.aitunnel.ru/v1/chat/completions"

SUPPORTED_MODELS = frozenset({"gemini-3.5-flash-lite", "gpt-5.4-mini"})

SUPPORTED_CONTENT_TYPES = frozenset({"image/png", "image/jpeg"})

# Внутренняя защита ресурсов
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000

MIN_OUTPUT_TOKENS = 128
MAX_OUTPUT_TOKENS = 4096
MAX_RESPONSE_BYTES = 2 * 1024 * 1024

MAX_PROMPT_LENGTH = 4000
MAX_SYSTEM_PROMPT_LENGTH = 16_000

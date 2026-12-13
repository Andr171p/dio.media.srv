from typing import Annotated

from pydantic import Field, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict

ColorChannel = Annotated[int, Field(ge=0, le=255)]


class PyVipsConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PYVIPS_")

    max_input_bytes: PositiveInt = Field(
        default=20 * 1024 * 1024,
        description="Ограничивает размер входного файла",
    )
    max_output_bytes: PositiveInt = Field(
        default=50 * 1024 * 1024,
        description="Защищает от чрезмерного увеличения размера после перекодирования",
    )
    max_pixels: PositiveInt = Field(
        default=16_000_000,
        description="Основной лимит декодирования",
    )
    max_width: PositiveInt = Field(
        default=10_000,
        description="Защита от экстремальных пропорций изображения (ширина)",
    )
    max_height: PositiveInt = Field(
        default=10_000,
        description="Защита от экстремальных пропорций изображения (высота)",
    )
    max_icc_profile_bytes: PositiveInt = Field(
        default=4 * 1024 * 1024,
        description="Ограничивает размер профиля цвета",
    )
    background_color: tuple[ColorChannel, ColorChannel, ColorChannel] = Field(
        default=(255, 255, 255),
        description="Определяет обработку прозрачности",
    )
    png_compress_level: int = Field(
        default=3,
        ge=0,
        le=9,
        description="Баланс между CPU time и размером результата",
    )
    max_concurrent_preparations: PositiveInt = Field(
        default=2,
        description="Ограничивает одновременно выполняемые операции",
    )
    cache_max_operations: int = Field(
        default=100,
        ge=0,
        description="Максимальное число операций в кэше libvips",
    )
    cache_max_memory_bytes: int = Field(
        default=128 * 1024 * 1024,
        ge=0,
        description="Максимальный объём кэша libvips в байтах",
    )
    cache_max_files: int = Field(
        default=20,
        ge=0,
        description="Максимальное число открытых дескрипторов/файлов в кэше libvips",
    )

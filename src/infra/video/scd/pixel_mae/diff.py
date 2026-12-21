import numpy as np

from src.application.video.dtos import FrameDifference, FrameSignature


def compare(previous: FrameSignature, current: FrameSignature, *, tile_size: int) -> FrameDifference:
    if tile_size <= 0:
        raise ValueError("Tile size must be positive")

    if (
        previous.width != current.width
        or previous.height != current.height
        or previous.source_width != current.source_width
        or previous.source_height != current.source_height
    ):
        return FrameDifference(global_score=1.0, local_score=1.0, geometry_changed=True)

    if previous.rgb == current.rgb:
        return FrameDifference(global_score=0.0, local_score=0.0)

    shape = (current.height, current.width, 3)

    before = np.frombuffer(previous.rgb, dtype=np.uint8).reshape(shape)
    after = np.frombuffer(current.rgb, dtype=np.uint8).reshape(shape)

    # int16 защищает от переполнения при вычитании uint8.
    difference = np.abs(after.astype(np.int16) - before.astype(np.int16))

    pixel_scores = difference.mean(axis=2, dtype=np.float32) / 255.0
    global_score = float(pixel_scores.mean())

    # Векторизованный подсчёт суммы каждого tile.
    rows = np.arange(0, current.height, tile_size)
    cols = np.arange(0, current.width, tile_size)

    row_sums = np.add.reduceat(pixel_scores, rows, axis=0)
    tile_sums = np.add.reduceat(row_sums, cols, axis=1)

    row_sizes = np.minimum(tile_size, current.height - rows)
    col_sizes = np.minimum(tile_size, current.width - cols)

    tile_areas = row_sizes[:, None] * col_sizes[None, :]

    local_score = float((tile_sums / tile_areas).max())

    return FrameDifference(global_score=global_score, local_score=local_score)

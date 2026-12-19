from enum import StrEnum


class FrameSelectionReason(StrEnum):
    INITIAL = "initial"
    GLOBAL_CHANGE = "global_change"
    LOCAL_CHANGE = "local_change"
    GEOMETRY_CHANGE = "geometry_change"
    PERIODIC = "periodic"
    COVERAGE = "coverage"

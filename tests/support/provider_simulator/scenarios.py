from enum import StrEnum


class ProviderScenario(StrEnum):
    SUCCESS = "success"
    SLOW = "slow"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    INVALID_RESPONSE = "invalid_response"
    TRUNCATED_RESPONSE = "truncated_response"
    OPERATION_FAILED = "operation_failed"
    RESPONSE_LOST = "response_lost"
    PAUSED = "paused"


class LatencyProfile(StrEnum):
    INSTANT = "instant"
    NORMAL = "normal"
    SLOW = "slow"
    DEGRADED = "degraded"


# Artificial delays (seconds) for load / e2e control.
LATENCY_SECONDS: dict[LatencyProfile, float] = {
    LatencyProfile.INSTANT: 0.01,
    LatencyProfile.NORMAL: 0.05,
    LatencyProfile.SLOW: 0.5,
    LatencyProfile.DEGRADED: 0.2,
}

# Extra delay before SpeechKit operation becomes done.
OPERATION_READY_SECONDS: dict[LatencyProfile, float] = {
    LatencyProfile.INSTANT: 0.0,
    LatencyProfile.NORMAL: 0.1,
    LatencyProfile.SLOW: 1.0,
    LatencyProfile.DEGRADED: 0.3,
}


__all__ = [
    "LATENCY_SECONDS",
    "OPERATION_READY_SECONDS",
    "LatencyProfile",
    "ProviderScenario",
]

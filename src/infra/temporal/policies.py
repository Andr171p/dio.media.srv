from datetime import timedelta

from temporalio.common import RetryPolicy

PERSISTENCE_RETRY = RetryPolicy(
    initial_interval=timedelta(milliseconds=500),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=10),
    maximum_attempts=8,
)


STORAGE_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(minutes=1),
    maximum_attempts=8,
)


SECURITY_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=5),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(minutes=2),
    maximum_attempts=6,
)

DEFAULT_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    maximum_interval=timedelta(seconds=30),
    backoff_coefficient=2.0,
    maximum_attempts=3,
    non_retryable_error_types=[
        "ValueError",
        "ValidationError",
        "ProcessingSourceUnavailableError",
        "ProcessingNotRunningError",
        "UnsupportedTranscriptionConfigurationError",
        "TranscriptionProviderUnavailableError",
        "InferenceRecoveryRequiredError",
        "InferenceCallConflictError",
        "RecognitionFailedError",
        "GeneratedAssetConflictError",
        "AudioDurationLimitError",
        "AudioChunkLimitError",
        "InvalidAudioDurationError",
    ],
)


LIFECYCLE_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=5,
)

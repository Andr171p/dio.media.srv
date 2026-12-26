from datetime import timedelta

from temporalio.common import RetryPolicy

PERSISTENCE_RETRY = RetryPolicy(
    initial_interval=timedelta(milliseconds=500),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=10),
    maximum_attempts=8,
)


# Business / validation failures must not burn storage retry budget (esp. prepare).
_STORAGE_NON_RETRYABLE = [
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
    "InvalidVideoError",
    "UnsupportedVideoError",
    "VideoLimitExceededError",
    "InvalidVideoTimestampError",
    "FrameMaterializationError",
    "VideoDecodingCancelledError",
    "UnsupportedVideoInputError",
    "PreparationConflictError",
    "ExtractionConflictError",
]

STORAGE_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(minutes=1),
    maximum_attempts=8,
    non_retryable_error_types=list(_STORAGE_NON_RETRYABLE),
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
    non_retryable_error_types=list(_STORAGE_NON_RETRYABLE),
)


LIFECYCLE_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=5,
)

OCR_LOCAL_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=3,
)

OCR_CLOUD_RETRY_POLICY = RetryPolicy(maximum_attempts=1)

VISION_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    maximum_interval=timedelta(seconds=30),
    backoff_coefficient=2.0,
    maximum_attempts=3,
    non_retryable_error_types=[
        *_STORAGE_NON_RETRYABLE,
        "ImageTooLargeError",
        "InvalidImageError",
        "ObjectSizeLimitError",
        "UnsupportedImageFormatError",
        "UnsupportedVisionConfigurationError",
        "UnsupportedVisionInputError",
        "InferenceCallFailedError",
    ],
)

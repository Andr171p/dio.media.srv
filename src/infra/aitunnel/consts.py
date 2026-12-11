PROVIDER = "aitunnel"

WORD_TIMESTAMP_MODELS = frozenset(
    {
        "whisper-1",
        "mai-transcribe-2",
        "mai-transcribe-2.5",
        "scribe-v2",
        "scribe-v2-medical",
    }
)

WORD_DIARIZATION_MODELS = frozenset({"scribe-v2", "scribe-v2-medical"})

SEGMENT_DIARIZATION_MODELS = frozenset({"gpt-4o-transcribe-diarize"})

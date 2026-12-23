class VideoError(RuntimeError):
    pass


class InvalidVideoError(VideoError):
    pass


class UnsupportedVideoError(VideoError):
    pass


class VideoLimitExceededError(VideoError):
    pass


class InvalidVideoTimestampError(VideoError):
    pass


class VideoDecodingCancelledError(VideoError):
    pass


class VideoDecodingError(VideoError):
    pass


class FrameMaterializationError(VideoError):
    pass

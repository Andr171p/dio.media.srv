"""Устойчивые нейминги Temporal Activities & Workflows."""


class ActivityName:
    # upload / ingestion
    FINALIZE_UPLOAD = "media.upload.finalize"
    ACCEPT_UPLOAD = "media.upload.accept"
    RECORD_INGESTION_FAILURE = "media.ingestion.record_failure"

    # security
    RESOLVE_SCAN_TARGET = "media.asset.resolve_scan_target"
    SCAN_ASSET = "media.asset.scan"
    APPLY_SECURITY_REPORT = "media.asset.apply_security_report"

    # deletion / maintenance / storage
    PREPARE_DELETION = "media.asset.prepare_deletion"
    DELETE_OBJECTS = "media.asset.delete_objects"
    COMPLETE_DELETION = "media.asset.complete_deletion"
    EXPIRE_UPLOADS = "media.upload.expire_batch"
    RECONCILE = "media.reconcile_batch"
    PURGE_PROCESSING_WORKSPACE = "media.processing.purge_workspace"

    # processing lifecycle & multi-artifact publication (media.processing)
    START_PROCESSING = "media.processing.start"
    FAIL_PROCESSING = "media.processing.fail"
    REQUEST_PROCESSING_CANCELLATION = "media.processing.request_cancellation"
    CONFIRM_PROCESSING_CANCELLATION = "media.processing.confirm_cancellation"
    STAGE_ARTIFACT = "media.processing.stage_artifact"
    COMPLETE_PROCESSING = "media.processing.complete"

    # processing task builders & result finalizers (media.processing)
    BUILD_OCR_TASK = "media.ocr.build_task"
    FINALIZE_OCR = "media.ocr.finalize"
    BUILD_VISION_TASK = "media.vision.build_task"
    FINALIZE_VISION = "media.vision.finalize"
    BUILD_TRANSCRIPTION_PLAN = "media.transcription.build_plan"
    FINALIZE_TRANSCRIPTION = "media.transcription.finalize"
    ASSEMBLE_VIDEO_RESULTS = "media.video_analysis.assemble_results"

    # capability compute pools
    EXECUTE_OCR_BATCH = "media.ocr.execute_batch"
    EXECUTE_VISION_BATCH = "media.vision.execute_batch"
    PREPARE_AUDIO_CHUNKS = "media.transcription.prepare_chunks"
    EXECUTE_SPEECH_BATCH = "media.transcription.execute_batch"
    SUBMIT_SPEECH_TASK = "media.transcription.submit_task"
    CHECK_SPEECH_TASK = "media.transcription.check_task"
    COLLECT_SPEECH_TASK = "media.transcription.collect_task"
    ASSEMBLE_TRANSCRIPT = "media.transcription.assemble_transcript"
    PREPARE_VIDEO_PLAN = "media.video.prepare_plan"
    EXTRACT_FRAMES = "media.video.extract_frames"


class WorkflowName:
    DELETION = "media.asset.deletion"
    EXPIRATION = "media.upload.expiration"
    INGESTION = "media.asset.ingestion"
    TRANSCRIPTION = "media.processing.transcription"
    OCR = "media.processing.ocr"
    VISION = "media.processing.vision"
    VIDEO_ANALYSIS = "media.processing.video_analysis"
    FRAME_EXTRACTION = "media.processing.frame_extraction"

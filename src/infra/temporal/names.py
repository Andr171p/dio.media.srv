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

    # deletion / maintenance
    PREPARE_DELETION = "media.asset.prepare_deletion"
    DELETE_OBJECTS = "media.asset.delete_objects"
    COMPLETE_DELETION = "media.asset.complete_deletion"
    EXPIRE_UPLOADS = "media.upload.expire_batch"
    RECONCILE = "media.reconcile_batch"

    # processing lifecycle
    START_PROCESSING = "media.processing.start"
    FAIL_PROCESSING = "media.processing.fail"
    REQUEST_PROCESSING_CANCELLATION = "media.processing.request_cancellation"
    CONFIRM_PROCESSING_CANCELLATION = "media.processing.confirm_cancellation"

    STAGE_ARTIFACT = "media.processing.stage_artifact"
    COMPLETE_PROCESSING = "media.processing.complete"

    # transcription
    PURGE_PROCESSING_WORKSPACE = "media.processing.purge_workspace"
    PREPARE_RECOGNITION_TARGETS = "media.transcription.prepare_targets"
    RECOGNIZE_AUDIO = "media.transcription.recognize"
    SUBMIT_RECOGNITION = "media.transcription.submit"
    CHECK_RECOGNITION = "media.transcription.check"
    COLLECT_RECOGNITION = "media.transcription.collect"
    MERGE_TRANSCRIPTS = "media.transcription.merge"
    STAGE_TRANSCRIPT = "media.transcription.stage"
    PUBLISH_TRANSCRIPT = "media.transcription.publish"

    # OCR
    RESOLVE_OCR_PROVIDER = "media.ocr.resolve_provider"
    RECOGNIZE_IMAGE = "media.ocr.recognize_image"
    STAGE_OCR = "media.ocr.stage"
    PUBLISH_OCR = "media.ocr.publish"

    BUILD_OCR_TASK = "media.ocr.build_task"
    EXECUTE_OCR_BATCH = "media.ocr.execute_batch"
    FINALIZE_OCR = "media.ocr.finalize"

    # vision
    ANALYZE_IMAGE = "media.vision.analyze_image"
    FINALIZE_VISION = "media.vision.finalize"
    STAGE_VISION = "media.vision.stage"
    PUBLISH_VISION = "media.vision.publish"

    EXECUTE_VISION_BATCH = "media.vision.execute_batch"

    # video
    PREPARE_VIDEO_PLAN = "media.video.prepare_plan"

    # video analysis
    ASSEMBLE_VIDEO_RESULTS = "media.video_analysis.assemble_results"


class WorkflowName:
    DELETION = "media.asset.deletion"
    EXPIRATION = "media.upload.expiration"
    INGESTION = "media.asset.ingestion"
    TRANSCRIPTION = "media.processing.transcription"
    OCR = "media.processing.ocr"
    VISION = "media.processing.vision"
    VIDEO_ANALYSIS = "media.processing.video_analysis"

"""Устойчивые нейминги Temporal Activities."""


class ActivityName:
    FINALIZE_UPLOAD = "media.upload.finalize"
    ACCEPT_UPLOAD = "media.upload.accept"

    SCAN_ASSET = "media.asset.scan"
    APPLY_SECURITY_REPORT = "media.asset.apply_security_report"

    RECORD_INGESTION_FAILURE = "media.ingestion.record_failure"

    PREPARE_DELETION = "media.asset.prepare_deletion"
    DELETE_OBJECTS = "media.asset.delete_objects"
    COMPLETE_DELETION = "media.asset.complete_deletion"

    EXPIRE_UPLOADS = "media.upload.expire_batch"
    RECONCILE = "media.reconcile_batch"

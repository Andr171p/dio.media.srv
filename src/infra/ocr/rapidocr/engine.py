"""Создание и инициализация RapidOCR."""

from rapidocr import (
    EngineType,
    LangCls,
    LangDet,
    LangRec,
    ModelType,
    OCRVersion,
    RapidOCR,
)

from .config import RapidOcrConfig

SUPPORTED_LANGUAGES = frozenset({"en", "ru", "be", "uk"})


def create_engine(config: RapidOcrConfig) -> RapidOCR:
    for path in (config.detection_model_path, config.classification_model_path, config.recognition_model_path):
        if not path.is_file():
            raise FileNotFoundError(f"Required OCR model is missing: {path}")

    return RapidOCR(
        params={
            "Global.use_det": True,
            "Global.use_cls": True,
            "Global.use_rec": True,

            "Global.text_score": config.text_score_threshold,
            "Global.max_side_len": config.max_side_len,

            "Global.return_word_box": False,
            "Global.return_single_char_box": False,
            "Global.log_level": "warning",

            # ONNX Runtime
            "EngineConfig.onnxruntime.use_cuda": False,
            "EngineConfig.onnxruntime.intra_op_num_threads": config.intra_op_num_threads,
            "EngineConfig.onnxruntime.inter_op_num_threads": config.inter_op_num_threads,
            "EngineConfig.onnxruntime.enable_cpu_mem_arena": config.enable_cpu_mem_arena,

            # Text detection
            "Det.engine_type": EngineType.ONNXRUNTIME,
            "Det.ocr_version": OCRVersion.PPOCRV5,
            "Det.model_type": ModelType.MOBILE,
            "Det.lang_type": LangDet.CH,
            "Det.model_path": str(config.detection_model_path),

            "Det.limit_type": "max",
            "Det.limit_side_len": config.max_side_len,
            "Det.thresh": config.detection_threshold,
            "Det.box_thresh": config.box_threshold,
            "Det.unclip_ratio": config.unclip_ratio,
            "Det.max_candidates": config.max_candidates,

            # Text orientation classification (PP-OCRv5 server — точнее mobile/v4)
            "Cls.engine_type": EngineType.ONNXRUNTIME,
            "Cls.ocr_version": OCRVersion.PPOCRV5,
            "Cls.model_type": ModelType.SERVER,
            "Cls.lang_type": LangCls.CH,
            "Cls.model_path": str(config.classification_model_path),
            "Cls.cls_batch_num": config.classification_batch_size,

            # Text recognition
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.model_type": ModelType.MOBILE,
            "Rec.lang_type": LangRec.ESLAV,
            "Rec.model_path": str(config.recognition_model_path),
            "Rec.rec_batch_num": config.recognition_batch_size,
        },
    )


__all__ = ["SUPPORTED_LANGUAGES", "create_engine"]

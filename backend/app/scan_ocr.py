"""Local, bounded-memory PP-OCRv5 inference for scanned Hindi/English pages."""

from functools import lru_cache
import hashlib
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "data" / "ocr-models"
# RapidOCR 3.10.1 model manifest. Pin both weights, including the Devanagari
# character dictionary embedded in the recognition model.
MODELS = {
    "det/ch_PP-OCRv5_det_mobile.onnx": "4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae",
    "rec/devanagari_PP-OCRv5_rec_mobile.onnx": "d6f0a906580e3fa6b324a318718f1f31f268b6ea8ef985f91c2012a37f52c91e",
}


def _verified(path, digest):
    try:
        return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest
    except OSError:
        return False


def setup():
    """Explicit setup only. The processing path never fetches a model."""
    from tempfile import NamedTemporaryFile
    from urllib.request import urlopen

    ROOT.mkdir(parents=True, exist_ok=True)
    for name, digest in MODELS.items():
        path = ROOT / Path(name).name
        if _verified(path, digest):
            continue
        url = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/" + name
        with urlopen(url, timeout=90) as response:
            data = response.read(16 * 1024**2)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Checksum mismatch for {name}")
        with NamedTemporaryFile(dir=ROOT, delete=False) as tmp:
            tmp.write(data)
        Path(tmp.name).replace(path)


@lru_cache(maxsize=1)
def available():
    from importlib.util import find_spec

    return (find_spec("rapidocr") is not None and find_spec("onnxruntime") is not None
            and all(_verified(ROOT / Path(name).name, digest) for name, digest in MODELS.items()))


def enabled():
    return (os.getenv("SCAN_OCR_ENGINE", "auto") == "auto"
            and os.getenv("PADDLEOCR_LANG", "hi") == "hi" and available())


@lru_cache(maxsize=1)
def reader():
    from rapidocr import RapidOCR, LangRec, ModelType, OCRVersion

    threads = max(1, int(os.getenv("OCR_CPU_THREADS", str(min(4, os.cpu_count() or 1)))))
    limit = int(os.getenv("OCR_DET_MAX_PX", "2048"))
    detector, recognizer = (str(ROOT / Path(name).name) for name in MODELS)
    return RapidOCR(params={
        "Global.use_cls": False, "Global.log_level": "warning",
        "Global.text_score": 0.0, "Global.max_side_len": max(2600, limit),
        "Det.model_path": detector, "Det.model_type": ModelType.MOBILE,
        "Det.ocr_version": OCRVersion.PPOCRV5, "Det.limit_side_len": limit,
        "Det.limit_type": "max", "Det.use_dilation": False, "Det.box_thresh": .5,
        "Det.unclip_ratio": 1.5, "Det.mean": [.485, .456, .406], "Det.std": [.229, .224, .225],
        "Rec.model_path": recognizer, "Rec.model_type": ModelType.MOBILE,
        "Rec.ocr_version": OCRVersion.PPOCRV5, "Rec.lang_type": LangRec.DEVANAGARI,
        "Rec.rec_batch_num": max(1, int(os.getenv("OCR_BATCH_SIZE", "4"))),
        "EngineConfig.onnxruntime.intra_op_num_threads": threads,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    })


if __name__ == "__main__":
    setup()
    reader()
    print("Local scan OCR ready.")

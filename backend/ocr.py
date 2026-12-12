"""本地 RapidOCR 识别：页级兜底、浅色水印抑制与置信度评估。"""
import os
import threading
import numpy as np
from PIL import Image, ImageOps
from .config import settings

_engine = None
_engine_lock = threading.Lock()
_run_lock = threading.Lock()


def engine():
    """按需加载 RapidOCR（ONNX Runtime，CPU 可用），避免服务启动变慢。"""
    global _engine
    with _engine_lock:
        if _engine is None:
            from rapidocr_onnxruntime import RapidOCR
            # 限制 ONNX 线程数：CPU 被其他程序占用时，默认的全核并行反而因争用变慢数倍。
            threads = max(1, min(settings.ocr_threads, os.cpu_count() or 1))
            _engine = RapidOCR(intra_op_num_threads=threads, inter_op_num_threads=1)
        return _engine


def suppress_watermark(image, threshold=185):
    """灰度化并拉伸对比度后，把浅于阈值的半透明背景与水印提亮为白色，保留深色笔画。"""
    gray = ImageOps.autocontrast(ImageOps.grayscale(image), cutoff=1)
    array = np.asarray(gray, dtype=np.uint8).copy()
    array[array > threshold] = 255
    return Image.fromarray(array)


def recognize(image, min_score=0.5):
    """识别图像文字，返回保留行、平均置信度与有效字符数。"""
    prepared = suppress_watermark(image.convert("RGB"))
    array = np.ascontiguousarray(np.asarray(prepared.convert("RGB"))[:, :, ::-1])
    with _run_lock:
        result, _ = engine()(array)
    lines = [(str(text).strip(), float(score)) for _, text, score in (result or []) if str(text).strip()]
    kept = [text for text, score in lines if score >= min_score]
    weight = sum(len(text) for text, _ in lines)
    confidence = sum(len(text) * score for text, score in lines) / weight if weight else 0.0
    return dict(lines=kept, confidence=round(confidence, 4), chars=sum(len(text) for text in kept))


def pixmap_image(pixmap):
    """将 PyMuPDF 渲染结果转换为 PIL 图像。"""
    mode = "RGBA" if pixmap.alpha else "RGB"
    return Image.frombytes(mode, (pixmap.width, pixmap.height), pixmap.samples).convert("RGB")

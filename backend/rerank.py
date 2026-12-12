"""可选的本地 Cross-Encoder 重排序器（ONNX Runtime + HuggingFace tokenizers，CPU 推理）。"""
import logging
import os
import threading
from pathlib import Path
from .config import settings

MODEL_FILES = ("model_quantized.onnx", "onnx/model_quantized.onnx", "model.onnx", "onnx/model.onnx")


class OnnxReranker:
    """加载 bge-reranker 等交叉编码器的 ONNX 导出，对 (问题, 片段) 成对打分。"""

    def __init__(self, directory, max_length=512, batch_size=8):
        """读取模型目录中的 ONNX 权重与 tokenizer.json。"""
        import onnxruntime
        from tokenizers import Tokenizer
        directory = Path(directory)
        model = next((directory / name for name in MODEL_FILES if (directory / name).exists()), None)
        if model is None or not (directory / "tokenizer.json").exists():
            raise FileNotFoundError(f"重排序模型目录缺少 ONNX 权重或 tokenizer.json：{directory.name}")
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=max_length, strategy="longest_first")
        self.tokenizer.enable_padding()
        options = onnxruntime.SessionOptions()
        options.graph_optimization_level = onnxruntime.GraphOptimizationLevel.ORT_ENABLE_ALL
        options.intra_op_num_threads = min(settings.rerank_threads, os.cpu_count() or 1)
        self.session = onnxruntime.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
        self.inputs = {item.name for item in self.session.get_inputs()}
        self.batch_size = batch_size
        self.name = f"{directory.name}/{model.name}"
        self.lock = threading.Lock()

    def score(self, query, texts):
        """返回每个片段与问题的相关性 logit，越大越相关。"""
        import numpy
        scores = []
        for start in range(0, len(texts), self.batch_size):
            encodings = self.tokenizer.encode_batch([(query, text) for text in texts[start:start + self.batch_size]])
            feed = {"input_ids": numpy.array([item.ids for item in encodings], dtype=numpy.int64),
                    "attention_mask": numpy.array([item.attention_mask for item in encodings], dtype=numpy.int64)}
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = numpy.array([item.type_ids for item in encodings], dtype=numpy.int64)
            with self.lock:
                logits = self.session.run(None, {name: value for name, value in feed.items() if name in self.inputs})[0]
            scores.extend(float(value) for value in logits.reshape(len(encodings), -1)[:, 0])
        return scores


def load_reranker():
    """按配置加载重排序器，返回 (重排序器或 None, 错误说明)。"""
    if not settings.enable_rerank:
        return None, ""
    try:
        return OnnxReranker(settings.rerank_model_dir), ""
    except Exception as error:
        logging.warning("重排序器未加载：%s", error)
        return None, f"{type(error).__name__}: {error}"

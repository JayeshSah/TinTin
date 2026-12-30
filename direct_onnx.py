"""Explicit text-only BGE adapter, reusing verified local model assets. No FastEmbed/Pillow or downloads."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import stat
from typing import Sequence

MODEL_NAME = "BAAI/bge-small-en-v1.5"
MODEL_DIR = Path.home() / "hey-jarvis" / "review_staging" / "tintin-rag-public-artifacts-20261227" / "model"
PINNED = {
    "model_optimized.onnx": "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431",
    "config.json": "13582bcf2effc85b7bf3d3f5532e686bc1c9ce86bb009d10f0ec33cbe92299dd",
    "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    "tokenizer_config.json": "0b29c7bfc889e53b36d9dd3e686dd4300f6525110eaa98c76a5dafceb2029f53",
    "special_tokens_map.json": "5d5b662e421ea9fac075174bb0688ee0d9431699900b90662acd44b2a350503a",
}


def _pinned_bytes(path: Path, expected: str) -> bytes:
    info = path.lstat()
    if (path.resolve(strict=True) != path or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1 or getattr(info, "st_file_attributes", 0) & 0x400):
        raise ValueError("unsafe fixture artifact")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("fixture artifact digest mismatch")
    return data


class DirectOnnxEmbedder:
    """Existing Embedder protocol, deliberately only the exact pinned BGE model."""
    model_name = MODEL_NAME

    def __init__(self):
        # Verify exact bytes before parser or ONNX initialization; no caller model path.
        artifacts = {name: _pinned_bytes(MODEL_DIR / name, digest) for name, digest in PINNED.items()}
        import numpy as np
        import onnxruntime as ort
        from tokenizers import AddedToken, Tokenizer
        import tokenizers
        if (ort.__version__, tokenizers.__version__, np.__version__) != ("1.32.0", "0.23.3", "2.5.5"):
            raise RuntimeError("unreviewed fixture runtime versions")
        self._np = np
        config = json.loads(artifacts["config.json"])
        tok_config = json.loads(artifacts["tokenizer_config.json"])
        if config["hidden_size"] != 384 or tok_config["model_max_length"] != 512:
            raise ValueError("unexpected model configuration")
        tokenizer = Tokenizer.from_str(artifacts["tokenizer.json"].decode("utf-8"))
        tokenizer.enable_truncation(max_length=512, direction="right")
        for token in json.loads(artifacts["special_tokens_map.json"]).values():
            tokenizer.add_special_tokens([AddedToken(**token)])
        if tokenizer.token_to_id("[PAD]") != 0:
            raise ValueError("unexpected pad token")
        tokenizer.enable_padding(direction="right", pad_token="[PAD]", pad_id=0, pad_type_id=0)
        self._tokenizer = tokenizer
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 2
        session = ort.InferenceSession(artifacts["model_optimized.onnx"], sess_options=options,
                                       providers=["CPUExecutionProvider"])
        if ({(i.name, i.type) for i in session.get_inputs()} !=
                {(name, "tensor(int64)") for name in ("input_ids", "attention_mask", "token_type_ids")}
                or len(session.get_outputs()) != 1
                or session.get_outputs()[0].name != "last_hidden_state"
                or session.get_outputs()[0].type != "tensor(float)"
                or session.get_outputs()[0].shape[-1] != 384):
            raise RuntimeError("unreviewed ONNX input/output contract")
        self._session = session

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if isinstance(texts, (str, bytes)) or not all(isinstance(t, str) for t in texts):
            raise ValueError("expected sequence of text strings")
        np = self._np
        result = []
        for offset in range(0, len(texts), 16):
            encoded = self._tokenizer.encode_batch(list(texts[offset:offset + 16]))
            ids = np.asarray([e.ids for e in encoded], dtype=np.int64)
            mask = np.asarray([e.attention_mask for e in encoded], dtype=np.int64)
            if not np.all(mask[:, 0]) or ids.shape[1] > 512:
                raise ValueError("unexpected BGE tokenization")
            hidden, = self._session.run(["last_hidden_state"], {
                "input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids),
            })
            if hidden.shape != (*ids.shape, 384):
                raise ValueError("unexpected BGE output shape")
            # Exact selected FastEmbed algorithm: first non-padding token + L2 normalization.
            pooled = hidden[:, 0, :]
            norm = np.linalg.norm(pooled, ord=2, axis=1, keepdims=True)
            if not np.all(np.isfinite(pooled)) or not np.all(norm > 1e-12):
                raise ValueError("invalid BGE embedding")
            result.extend((pooled / norm).tolist())
        return result

"""Session-only, owner-opted-in hybrid document recall for Jarvis.

No private index is persisted; explicit folder selection is required each run.
The model binding is an explicit permission to include selected local excerpts
in that named model's prompt. It does not grant another fallback model access.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

import memory
import places

class Mark3Recall:
    def __init__(self, *, factory=None, log=lambda _msg: None):
        self._lock = threading.RLock()
        self._generation = 0
        self._root = None
        self._model = ""
        self._rag = None
        self._state = "disabled"
        self._processed = 0
        self._mode = ""
        self._factory = factory or self._make_rag
        self.log = log

    @staticmethod
    def _checked_root(folder):
        from hybrid_rag import HybridRAG
        raw = str(folder).strip()
        if not raw or places.elsewhere(raw) or places.odd(raw):
            raise ValueError("Choose an ordinary local document folder.")
        root = Path(raw)
        if not root.is_absolute() or root == root.parent:
            raise ValueError("Choose a specific absolute document folder, not a whole drive.")
        home, app = Path.home().resolve(), Path(__file__).resolve().parent
        old_apps = [home / "hey-jarvis", home / "TinTin-Desktop-Companion", app]
        if (root == home or any(root.is_relative_to(p) or p.is_relative_to(root) for p in old_apps)
                or places.secret(str(root)) or places.SETTINGS.search(root.as_posix())):
            raise ValueError("Choose a document folder outside the app, account or system folders.")
        if (root.resolve(strict=True) != root or
                not all(HybridRAG._ordinary(p, directory=True) for p in (root, *root.parents))):
            raise ValueError("Choose an ordinary local folder without links or junctions.")
        return root

    def _make_rag(self, root, permitted):
        from hybrid_rag import HybridRAG, SQLiteVecBackend
        try:
            from direct_onnx import DirectOnnxEmbedder
            backend = SQLiteVecBackend()
            embedder = DirectOnnxEmbedder()
        except Exception as exc:
            self.log(f"RAG semantic unavailable, using local keyword search: {type(exc).__name__}")
            backend, embedder = None, None
        return HybridRAG(None, root, semantic=embedder is not None, embedder=embedder,
                         vector_backend=backend, max_context_chars=memory.BLOCK, permit=permitted)

    def _permitted(self, generation):
        with self._lock:
            return self._generation == generation and self._root is not None

    def approve_and_index(self, folder, *, model="", owner_confirmed=False):
        """Explicit authenticated dashboard action only; no automatic refresh."""
        if owner_confirmed is not True:
            raise PermissionError("The owner must explicitly approve this folder.")
        if not isinstance(model, str) or len(model) > 160 or any(ord(c) < 32 for c in model):
            raise ValueError("Choose a valid model.")
        root = self._checked_root(folder)
        self.disable()
        with self._lock:
            self._generation += 1
            generation = self._generation
            self._root, self._model = root, model
            self._state, self._processed, self._mode = "indexing", 0, ""
        worker = threading.Thread(target=self._index, args=(generation, root), daemon=True)
        worker.start()
        return worker

    def _index(self, generation, root):
        rag = None
        try:
            if not self._permitted(generation):
                return
            rag = self._factory(root, lambda: self._permitted(generation))
            rag.log = self.log
            if not self._permitted(generation):
                return
            processed = rag.index()
            # index() returns zero for empty, changed or failure. Verify actual committed
            # scope and count; do not call an absent schema ready.
            if not rag.has_index():
                raise RuntimeError("local index not committed")
            with self._lock:
                if self._permitted(generation):
                    self._rag = rag
                    self._processed = processed
                    self._mode = "hybrid" if rag.last_vector_state == "ready" else "keyword"
                    self._state = "ready"
                    rag = None
        except Exception as exc:
            self.log(f"RAG index unavailable: {type(exc).__name__}")
            with self._lock:
                if self._permitted(generation):
                    self._state = "error"
        finally:
            if rag is not None:
                rag.close()

    def status(self):
        with self._lock:
            return {"enabled": self._root is not None, "root": str(self._root or ""),
                    "shared_model": self._model, "state": self._state,
                    "processed": self._processed, "mode": self._mode}

    def disable(self):
        """Revoke immediately; any in-flight results must be discarded."""
        with self._lock:
            self._generation += 1
            rag, self._rag = self._rag, None
            self._root, self._model = None, ""
            self._state, self._processed, self._mode = "disabled", 0, ""
        if rag is not None:
            rag.close()

    def context(self, query, *, model, private_mode=False):
        if private_mode or not model:
            return ""
        with self._lock:
            generation, rag = self._generation, self._rag
            if self._model != model or self._state != "ready" or rag is None:
                return ""
        try:
            result = rag.context(query, most=4)
        except Exception:
            return ""
        with self._lock:
            if (self._generation == generation and self._rag is rag and
                    self._model == model and self._state == "ready"):
                return result[:memory.BLOCK]
        return ""


def recall_context(rag, diary, query, *, current_model, private_now, diary_search=lambda: False, on_document_attempt=lambda: None):
    """Actual Jarvis conversation callback, bound to the currently approved route."""
    model = current_model()
    if not model or private_now():
        return ""
    notes = ""
    grant = rag.status()
    if grant["state"] == "ready" and grant["shared_model"] == model:
        # Even a failed document lookup may involve a sensitive spoken query.
        on_document_attempt()
        notes = rag.context(query, model=model)
    if not notes and diary_search():
        notes = diary.context(query, diary_only=True)
    return notes if not private_now() and current_model() == model else ""

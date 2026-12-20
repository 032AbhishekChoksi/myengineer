"""TokenCounter interface with tiktoken implementation and fallback."""

from __future__ import annotations

from typing import Protocol

import tiktoken


class TokenCounter(Protocol):
    """Interface for counting tokens per model."""

    def count(self, text: str, model: str = "gpt-4o") -> int:
        """Return estimated token count for text."""
        ...


class TiktokenCounter:
    """Tiktoken-backed token counter with cached encodings and safety margin."""

    def __init__(self, *, safety_multiplier: float = 1.05) -> None:
        self._safety = safety_multiplier
        self._encoders: dict[str, tiktoken.Encoding] = {}

    def _get_encoding(self, model: str) -> tiktoken.Encoding:
        bare = model.split("/", 1)[-1]
        if bare not in self._encoders:
            try:
                self._encoders[bare] = tiktoken.encoding_for_model(bare)
            except KeyError:
                self._encoders[bare] = tiktoken.get_encoding("cl100k_base")
        return self._encoders[bare]

    def count(self, text: str, model: str = "gpt-4o") -> int:
        if not text:
            return 0
        enc = self._get_encoding(model)
        return max(1, int(len(enc.encode(text, disallowed_special=())) * self._safety))

"""Short lists of models that look at pictures. Only a hint: any other model can be downloaded by name."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Recommended:
    name: str
    size_gb: float
    # Memory of the computer or graphics card it runs well with
    memory_gb: int


# From small to big. The best small ones describe frames directly and do not spend time on thinking aloud.
USUAL = [
    Recommended("qwen3-vl:4b-instruct", 3.3, 8),
    Recommended("qwen3-vl:8b-instruct", 6.2, 12),
    Recommended("gemma4:12b", 8.0, 16),
    Recommended("qwen3.8:27b", 17.7, 32),
    Recommended("qwen3-vl:30b-a3b-instruct", 19.6, 32),
]
# The same families, changed by their authors to refuse less
UNCENSORED = [
    Recommended("huihui_ai/qwen3-vl-abliterated:4b-instruct", 3.3, 8),
    Recommended("huihui_ai/qwen3-vl-abliterated:8b-instruct", 6.1, 12),
    Recommended("huihui_ai/gemma-4-abliterated:12b", 7.6, 16),
    Recommended("huihui_ai/Qwen3.8-abliterated:27b", 17.7, 32),
    Recommended("huihui_ai/qwen3-vl-abliterated:30b-a3b-instruct", 19.6, 32),
]

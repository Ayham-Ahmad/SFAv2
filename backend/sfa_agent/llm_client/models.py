from dataclasses import dataclass, field


@dataclass
class ModelTier:
    primary: str
    fallbacks: list[str] = field(default_factory=list)

    @property
    def chain(self) -> list[str]:
        return [self.primary, *self.fallbacks]


REASONING_TIER_A = ModelTier(
    primary="openai/gpt-oss-120b",
    fallbacks=["qwen/qwen3.6-27b", "openai/gpt-oss-20b"],
)

CLASSIFICATION_TIER_B = ModelTier(
    primary="openai/gpt-oss-20b",
    fallbacks=["openai/gpt-oss-120b"],
)

GUARD_TIER_C = ModelTier(
    primary="meta-llama/llama-prompt-guard-2-86m",
)

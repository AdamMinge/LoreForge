"""Provider-agnostic gateway (04-ai): one structured-text call. Adapters here are the
probe's only ones: a scripted mock for tests and an always-unavailable default. A real
provider adapter is added once the provider decision is recorded (ADR-0009)."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from loreforge_api.ai.prompting import Prompt
from loreforge_api.config import Settings


class ProviderUnavailable(Exception):
    """No provider is configured or reachable. Play continues without AI."""


class ProviderFailed(Exception):
    """The provider answered with an error. Carries no provider detail to the user."""


@dataclass(frozen=True)
class ProviderResult:
    text: str
    model: str
    usage: dict[str, int]


class AiProvider(Protocol):
    name: str

    def complete(self, prompt: Prompt) -> ProviderResult: ...


class NoProvider:
    name = "none"

    def complete(self, prompt: Prompt) -> ProviderResult:
        raise ProviderUnavailable


@dataclass
class MockProvider:
    """Deterministic test double: replays scripted outputs in order and records prompts.
    A script item may be a callable that derives the output from the prompt."""

    script: list[str | Callable[[Prompt], str]]
    prompts: list[Prompt] = field(default_factory=list)
    name: str = "mock"

    def complete(self, prompt: Prompt) -> ProviderResult:
        self.prompts.append(prompt)  # recorded even when unexpected, so tests can see it
        if len(self.prompts) > len(self.script):
            raise RuntimeError("unexpected extra provider call")
        item = self.script[len(self.prompts) - 1]
        text = item(prompt) if callable(item) else item
        return ProviderResult(
            text, "mock-1", {"input_chars": len(prompt.user), "output_chars": len(text)}
        )


class AbstainingProvider:
    """``ai_provider=mock`` outside tests: always a valid abstention, never invented content."""

    name = "mock"

    def complete(self, prompt: Prompt) -> ProviderResult:
        text = (
            '{"abstained": true, "abstain_reason": "Mock provider: no model is configured.", '
            '"candidates": []}'
        )
        return ProviderResult(text, "mock-abstain", {"input_chars": len(prompt.user)})


def provider_for(settings: Settings) -> AiProvider:
    """The configured provider, shared by the API (to refuse early) and the worker."""
    return AbstainingProvider() if settings.ai_provider == "mock" else NoProvider()

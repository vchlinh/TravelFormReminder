"""Interface for the structured booking extraction calls."""

from typing import Protocol, TypeVar

from pydantic import BaseModel


Output = TypeVar("Output", bound=BaseModel)


class ModelError(RuntimeError):
    """An inference, configuration, or response validation failure."""


class ModelClient(Protocol):
    def extract(self, system_prompt: str, email_content: str, schema: type[Output]) -> Output: ...

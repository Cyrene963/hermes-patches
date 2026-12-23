"""Shared limits and model identifiers for this release's native profile."""

import re
from dataclasses import dataclass

SOL = "gpt-6.2-sol"
ASTRA = "gpt-6.3-astra"

# Include the header, record identifiers and separators in the byte limit.
MAX_HITS = 3
MAX_BYTES = 640
DEEP_HITS = 4
DEEP_BYTES = 1536

# The quoted sources array has a separate limit from the current message.
REVIEW_HITS = 5
REVIEW_BYTES = 1650


@dataclass(frozen=True)
class LocalChat:
    """One explicitly configured, text-only loopback model. No URL wildcards."""

    model: str
    port: int

    def __post_init__(self):
        if (
            not isinstance(self.model, str)
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/+-]{0,127}", self.model)
            or "://" in self.model
            or ".." in self.model
            or self.model.casefold() in (SOL, ASTRA)
            or type(self.port) is not int
            or not 1 <= self.port <= 65535
        ):
            raise ValueError("Expected a local model ID and a port from 1 to 65535")

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/v1"

    @classmethod
    def parse(cls, setting):
        if setting is None:
            return None
        if not isinstance(setting, dict) or set(setting) != {"model", "port"}:
            raise ValueError("Expected local_chat.model and local_chat.port")
        return cls(**setting)

    def accepts(self, request, model, provider, api_mode, base_url):
        """Validate again at the request boundary, where the endpoint is known."""
        if (
            provider != "custom"
            or api_mode != "chat_completions"
            or base_url != self.url
            or model != self.model
            or "input" in request
            or request.get("extra_body")
        ):
            return False
        messages = request.get("messages")
        return (
            isinstance(messages, list)
            and bool(messages)
            and isinstance(messages[-1], dict)
            and messages[-1].get("role") == "user"
            and isinstance(messages[-1].get("content"), str)
            and bool(messages[-1]["content"].strip())
        )

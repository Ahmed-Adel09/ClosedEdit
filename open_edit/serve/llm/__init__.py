"""Optional SDK and CLI chat providers for the review UI. Editing tools are exposed over MCP."""
from .cli import _stream_cli
from .connection import redact_secrets, test_provider_connection
from .dispatcher import _message_plain_text, _serialize_cli_conversation, stream_chat
from .events import StreamEvent, _coerce_event
from .keys import _api_key, _base_url, _max_tokens, _model, _provider, effective_provider
from .sdk_anthropic import _stream_anthropic
from .sdk_openai import _stream_openai, _stream_openai_compatible

__all__ = [
    "StreamEvent",
    "_api_key",
    "_base_url",
    "_coerce_event",
    "_max_tokens",
    "_message_plain_text",
    "_model",
    "_provider",
    "_serialize_cli_conversation",
    "_stream_anthropic",
    "_stream_cli",
    "_stream_openai",
    "_stream_openai_compatible",
    "effective_provider",
    "redact_secrets",
    "stream_chat",
    "test_provider_connection",
]

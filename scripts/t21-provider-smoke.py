"""Run with the app interpreter and LLM_* environment, or pipe to Compose API."""

from app.model_clients.contracts import Message, StrictModel, Tool
from app.model_clients.generation import OpenAITextGenerator
from app.model_clients.settings import LLMSettings


class Lookup(StrictModel):
    name: str


class Result(StrictModel):
    station: str


client = OpenAITextGenerator(LLMSettings.from_env())
messages = [
    Message(
        role="user",
        content="Call lookup_station with name 'Aster' to retrieve the synthetic station code.",
    )
]
result = client.chat(
    messages, [Tool("lookup_station", "Read a synthetic station code", Lookup)]
)
assert [(call.name, call.arguments) for call in result.tool_calls] == [
    ("lookup_station", {"name": "Aster"})
]
messages.extend(
    [
        result.as_message(),
        Message(role="tool", content="ASTER-71", tool_call_id=result.tool_calls[0].id),
    ]
)
assert "ASTER-71" in (client.chat(messages).content or "")
print("PASS: native tool call and tool result round-trip")
assert (
    client.json(
        [Message(role="user", content='Return this JSON object: {"station":"Aster"}')],
        Result,
    ).station
    == "Aster"
)
print("PASS: native JSON mode")

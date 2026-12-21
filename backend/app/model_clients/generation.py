import json
import re
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .contracts import Generation, Message, ModelClientError, ToolCall
from .http import HTTPTransport


class WireModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")


class WireFunction(WireModel):
    name: str
    arguments: str


class WireCall(WireModel):
    id: str = Field(min_length=1)
    type: Literal["function"]
    function: WireFunction


class WireMessage(WireModel):
    role: Literal["assistant"]
    content: str | None = None
    tool_calls: list[WireCall] | None = None


class WireChoice(WireModel):
    message: WireMessage
    finish_reason: Literal["stop", "tool_calls"]


class WireResponse(WireModel):
    choices: list[WireChoice] = Field(min_length=1, max_length=1)


DSML_BLOCK = re.compile(
    r"<\uff5cDSML\uff5ctool_calls>(.*?)(?:</\uff5cDSML\uff5ctool_calls>|$)", re.S
)
DSML_INVOKE = re.compile(
    r"<\uff5cDSML\uff5cinvoke\s+name=\"([^\"]+)\">(.*?)</\uff5cDSML\uff5cinvoke>", re.S
)
DSML_PARAM = re.compile(
    r"<\uff5cDSML\uff5cparameter\s+name=\"([^\"]+)\"(?:\s+string=\"(true|false)\")?>"
    r"(.*?)</\uff5cDSML\uff5cparameter>",
    re.S,
)


def parse_dsml_calls(content):
    """Recover tool calls that a provider returned as DSML text inside content.

    Returns a list of (name, arguments-json) or None when the content has no
    complete DSML block; a partial/garbled block is never executed.
    """
    if not isinstance(content, str) or "DSML" not in content:
        return None
    block = DSML_BLOCK.search(content)
    if not block:
        return None
    result = []
    for name, body in DSML_INVOKE.findall(block[1]):
        args = {}
        for key, is_string, value in DSML_PARAM.findall(body):
            if is_string == "false":
                try:
                    args[key] = json.loads(value)
                except ValueError:
                    return None
            else:
                args[key] = value
        result.append((name, json.dumps(args, ensure_ascii=False)))
    return result or None


def wire(message: Message):
    result = {"role": message.role, "content": message.content}
    if message.tool_call_id:
        result["tool_call_id"] = message.tool_call_id
    if message.tool_calls:
        result["tool_calls"] = [
            {
                "id": c.id,
                "type": "function",
                "function": {
                    "name": c.name,
                    "arguments": json.dumps(c.arguments, ensure_ascii=False),
                },
            }
            for c in message.tool_calls
        ]
    return result


class OpenAITextGenerator:
    def __init__(self, settings, transport=None, *, validate_tool_arguments=True):
        self.settings, self.transport = settings, transport or HTTPTransport()
        self.validate_tool_arguments = validate_tool_arguments

    def _generate(self, messages, tools=(), json_mode=False):
        payload = {
            "model": self.settings.model,
            "messages": [wire(m) for m in messages],
            "stream": False,
            "max_tokens": self.settings.max_tokens,
            **self.settings.options,
        }
        by_name = {t.name: t for t in tools}
        if len(by_name) != len(tools):
            raise ValueError("Duplicate tool names")
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.arguments.model_json_schema(),
                    },
                }
                for t in tools
            ]
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        raw = self.transport.request(self.settings, "/chat/completions", payload)
        try:
            choice = WireResponse.model_validate(raw).choices[0]
            msg = choice.message
            calls = []
            ids = set()
            wire_calls = msg.tool_calls or []
            recovered = False
            if not wire_calls:
                parsed = parse_dsml_calls(msg.content)
                if parsed:
                    wire_calls = [
                        WireCall(
                            id="dsml_" + uuid4().hex,
                            type="function",
                            function=WireFunction(name=name, arguments=arguments),
                        )
                        for name, arguments in parsed
                    ]
                    recovered = True
            for call in wire_calls:
                function = call.function
                if call.type != "function" or function.name not in by_name or call.id in ids:
                    raise ValueError()
                if self.validate_tool_arguments:
                    args = (
                        by_name[function.name]
                        .arguments.model_validate_json(function.arguments, strict=True)
                        .model_dump(mode="json")
                    )
                else:
                    # Application validates the decoded object and can return a tool error.
                    args = json.loads(function.arguments)
                calls.append(ToolCall(id=call.id, name=function.name, arguments=args))
                ids.add(call.id)
            content = msg.content
            finish_reason = "tool_calls" if recovered else choice.finish_reason
            if not calls and (not isinstance(content, str) or not content.strip()):
                raise ValueError()
            if bool(calls) != (finish_reason == "tool_calls"):
                raise ValueError()
            if not calls and "DSML" in content:
                # Unparseable tool-call markup is never a user-facing answer.
                raise ValueError()
            return Generation(content=content, tool_calls=calls, finish_reason=finish_reason)
        except (KeyError, TypeError, ValueError, ValidationError):
            raise ModelClientError("invalid_generation") from None

    def chat(self, messages, tools=()):
        return self._generate(messages, tools)

    def json(self, messages, schema):
        result = self._generate(messages, json_mode=True)
        try:
            return schema.model_validate_json(result.content, strict=True)
        except (ValidationError, ValueError, TypeError):
            raise ModelClientError("invalid_structured_result") from None

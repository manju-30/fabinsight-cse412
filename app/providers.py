"""LLM adapters. Each one exposes the same three calls so the agent loop does not
care which model is behind it:

    start(history, question) -> conversation object (provider-native)
    complete(convo)          -> Reply(text, calls)
    add_results(convo, calls, results)
"""
import time
from dataclasses import dataclass, field
from . import config
from .tools import TOOL_SPECS, to_json


def _with_retry(fn, tries=4):
    """Free API tiers often answer 503 'high demand' for a few seconds. Wait and try again."""
    delay = 2
    for i in range(tries):
        try:
            return fn()
        except Exception as e:
            msg = str(e).lower()
            transient = any(k in msg for k in ("503", "unavailable", "overloaded", "high demand", "502", "504", "529"))
            if not transient or i == tries - 1:
                raise
            time.sleep(delay)
            delay *= 2


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class Reply:
    text: str = ""
    calls: list = field(default_factory=list)


class ClaudeProvider:
    label = "Claude"

    def __init__(self, api_key: str, model: str = None, system: str = ""):
        import anthropic
        self.client = anthropic.Anthropic(api_key=api_key)
        self.model = model or config.DEFAULT_MODELS["Claude"]
        self.system = system
        self.tools = [{"name": s["name"], "description": s["description"], "input_schema": s["parameters"]}
                      for s in TOOL_SPECS]

    def start(self, history, question):
        msgs = [{"role": h["role"], "content": h["content"]} for h in history if h.get("content")]
        msgs.append({"role": "user", "content": question})
        return msgs

    def complete(self, convo):
        resp = _with_retry(lambda: self.client.messages.create(
            model=self.model, max_tokens=2048, system=self.system, tools=self.tools, messages=convo))
        convo.append({"role": "assistant", "content": resp.content})
        text = "".join(b.text for b in resp.content if b.type == "text")
        calls = [ToolCall(b.id, b.name, dict(b.input or {})) for b in resp.content if b.type == "tool_use"]
        return Reply(text, calls)

    def add_results(self, convo, calls, results):
        convo.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": c.id, "content": to_json(r),
             **({"is_error": True} if isinstance(r, dict) and "error" in r else {})}
            for c, r in zip(calls, results)]})


class GeminiProvider:
    label = "Gemini"

    def __init__(self, api_key: str, model: str = None, system: str = ""):
        from google import genai
        from google.genai import types
        self.types = types
        self.client = genai.Client(api_key=api_key)
        self.model = model or config.DEFAULT_MODELS["Gemini"]
        decls = [types.FunctionDeclaration(name=s["name"], description=s["description"],
                                           parameters_json_schema=s["parameters"]) for s in TOOL_SPECS]
        self.config = types.GenerateContentConfig(
            system_instruction=system, tools=[types.Tool(function_declarations=decls)],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=0.2)

    def start(self, history, question):
        t = self.types
        contents = []
        for h in history:
            if h.get("content"):
                contents.append(t.Content(role="user" if h["role"] == "user" else "model",
                                          parts=[t.Part.from_text(text=h["content"])]))
        contents.append(t.Content(role="user", parts=[t.Part.from_text(text=question)]))
        return contents

    def complete(self, convo):
        resp = _with_retry(lambda: self.client.models.generate_content(
            model=self.model, contents=convo, config=self.config))
        if not resp.candidates or not resp.candidates[0].content:
            return Reply("The model returned an empty response. Try rephrasing the question.", [])
        content = resp.candidates[0].content
        convo.append(content)
        text, calls = "", []
        for i, p in enumerate(content.parts or []):
            if getattr(p, "function_call", None):
                fc = p.function_call
                calls.append(ToolCall(fc.id or f"call_{i}", fc.name, dict(fc.args or {})))
            elif getattr(p, "text", None) and not getattr(p, "thought", False):
                text += p.text
        return Reply(text, calls)

    def add_results(self, convo, calls, results):
        t = self.types
        convo.append(t.Content(role="user", parts=[
            t.Part.from_function_response(name=c.name, response={"result": r}) for c, r in zip(calls, results)]))


def make_provider(kind: str, api_key: str = "", model: str = None, system: str = ""):
    if kind == "Claude":
        return ClaudeProvider(api_key, model, system)
    if kind == "Gemini":
        return GeminiProvider(api_key, model, system)
    from .offline import OfflineProvider
    return OfflineProvider()

"""Free local AI brain via Ollama (https://ollama.com).

Ollama runs an open model (e.g. Qwen 2.5) on your own PC - no account, no
fees, works offline. Nova only ever talks to it on this computer
(127.0.0.1); a remote address is refused, so your requests and files can't
be sent off to some server by a tampered setting.
"""
from __future__ import annotations
import json
import re
import uuid
from dataclasses import dataclass, field
from urllib.parse import urlparse

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


class LLMError(Exception):
    pass


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class LLMReply:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class OllamaLLM:
    def __init__(self, url: str = "http://127.0.0.1:11434", model: str = "qwen2.5:7b", timeout: float = 180.0,
                 client=None):
        host = urlparse(url).hostname or ""
        if host not in LOCAL_HOSTS or urlparse(url).scheme != "http":
            raise LLMError("For privacy, the AI must run on this PC (http://127.0.0.1:11434).")
        self.url, self.model, self.timeout = url.rstrip("/"), model, timeout
        self._client = client

    @property
    def client(self):
        if self._client is None:
            import httpx
            # trust_env=False: never send local AI traffic through a proxy.
            self._client = httpx.Client(timeout=self.timeout, trust_env=False)
        return self._client

    def status(self) -> tuple[bool, str]:
        """(ready, message) - checks Ollama is running and the model is downloaded."""
        try:
            r = self.client.get(f"{self.url}/api/tags", timeout=3)
            r.raise_for_status()
            names = [m.get("name", "") for m in r.json().get("models", [])]
        except Exception:
            return False, "Ollama isn't running. Install it from ollama.com, then open it."
        if self.model not in names and not (":" not in self.model and f"{self.model}:latest" in names):
            return False, f"The model '{self.model}' isn't downloaded yet. Run:  ollama pull {self.model}"
        return True, f"AI ready ({self.model}, running on this PC)."

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMReply:
        body = {
            "model": self.model, "stream": False,
            "messages": [{k: v for k, v in m.items() if not k.startswith("_")} for m in messages],
            "tools": [{"type": "function", "function": t} for t in tools],
            "options": {"temperature": 0.2, "num_ctx": 16384},
        }
        try:
            r = self.client.post(f"{self.url}/api/chat", json=body)
        except Exception as e:
            raise LLMError("I couldn't reach the AI (is Ollama running?).") from e
        if r.status_code == 404:
            raise LLMError(f"The model '{self.model}' isn't installed. Run:  ollama pull {self.model}")
        if r.status_code >= 400:
            raise LLMError(f"The AI returned an error ({r.status_code}).")
        try:
            msg = r.json().get("message", {})
        except ValueError:
            raise LLMError("The AI sent back something I couldn't read.")
        return parse_message(msg)


def parse_message(msg: dict) -> LLMReply:
    reply = LLMReply(text=(msg.get("content") or "").strip())
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function", {})
        args = fn.get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        if isinstance(fn.get("name"), str) and isinstance(args, dict):
            reply.tool_calls.append(ToolCall(tc.get("id") or uuid.uuid4().hex[:8], fn["name"], args))
    if not reply.tool_calls and reply.text:
        # Some small models write the tool call as JSON text instead of using the API field.
        reply.tool_calls = _tool_calls_from_text(reply.text)
        if reply.tool_calls:
            reply.text = ""
    return reply


def _tool_calls_from_text(text: str) -> list[ToolCall]:
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    t = re.sub(r"^<tool_call>\s*|\s*</tool_call>$", "", t)
    if not t.startswith("{"):
        return []
    try:
        obj = json.loads(t)
    except ValueError:
        return []
    name = obj.get("name") or obj.get("function")
    args = obj.get("arguments") or obj.get("parameters") or {}
    if isinstance(name, str) and isinstance(args, dict):
        return [ToolCall(uuid.uuid4().hex[:8], name, args)]
    return []

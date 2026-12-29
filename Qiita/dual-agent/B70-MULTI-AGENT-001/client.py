"""Streaming client for a user-supplied loopback Chat Completions endpoint."""

import asyncio
import codecs
import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

BASE = Path(__file__).resolve().parent
REFERENCE = json.loads((BASE / "reference/models.json").read_text(encoding="utf-8"))


def append(path, obj):
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
        f.flush()
        os.fsync(f.fileno())


def prepare(directory, required, *, demo=False, config=None):
    if demo:
        servers = {key: {"model": "fixture-" + key} for key in required}
    else:
        config_path = Path(config or BASE / "servers.json")
        if not config_path.is_file():
            raise SystemExit("Create servers.json from servers.example.json first, or use --demo.")
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
        servers = {key: cfg[key] for key in required}
        for entry in servers.values():
            url = urlsplit(entry["base_url"])
            if (
                url.scheme != "http"
                or url.hostname not in ("localhost", "127.0.0.1", "::1")
                or url.username is not None
                or url.password is not None
                or url.query
                or url.fragment
            ):
                raise ValueError("use a loopback http://.../v1 URL without credentials")
            if set(entry) - {"base_url", "model", "key_env"}:
                raise ValueError("Only base_url, model, key_env are supported")
    directory.mkdir(parents=True, exist_ok=True)
    # Store no endpoint, credential, absolute path, or system identifier in a run stamp.
    stamp = {
        "demo": demo,
        "settings_sha256": hashlib.sha256(json.dumps(servers, sort_keys=True).encode()).hexdigest(),
        "release": hashlib.sha256((BASE / "SHA256SUMS").read_bytes()).hexdigest(),
    }
    path = directory / "run.json"
    if path.exists():
        if json.loads(path.read_text()) != stamp:
            raise ValueError("Different run configuration. Choose a new output directory.")
    elif any(directory.iterdir()):
        raise ValueError("Unrecognized output directory")
    else:
        path.write_text(json.dumps(stamp) + "\n")
    return servers


def unique(pairs):
    d = dict(pairs)
    if len(d) != len(pairs):
        raise ValueError("duplicate field")
    return d


def obj(raw, limit=32000):
    if not isinstance(raw, str) or len(raw.encode()) > limit:
        raise ValueError("size")
    d = json.loads(raw, object_pairs_hook=unique)
    if type(d) is not dict:
        raise ValueError("object")
    return d


async def sse(chunks):
    decoder = codecs.getincrementaldecoder("utf-8")()
    buf = ""
    data = []
    size = 0
    async for chunk in chunks:
        buf += decoder.decode(chunk)
        if len(buf) > 2**20:
            raise ValueError("SSE line")
        while "\n" in buf:
            line, buf = buf.split("\n", 1)
            line = line.removesuffix("\r")
            if not line:
                if data:
                    yield "\n".join(data)
                data = []
                size = 0
            elif line.startswith("data:"):
                size += len(line)
                if size > 2**20:
                    raise ValueError("SSE event")
                data.append(line[5:].removeprefix(" "))
    if not buf.strip() and data == ["[DONE]"]:
        yield "[DONE]"
        return
    if decoder.decode(b"", final=True) or buf.strip() or data:
        raise EOFError("partial SSE")


@dataclass
class Reply:
    text: str = ""
    finish: str = ""
    name: str = ""
    arguments: str = field(default="", repr=False)
    stats: dict = field(default_factory=dict)
    usage: dict = field(default_factory=dict)


async def decode(chunks, delta, emit):
    r = Reply()
    got = False
    started = False
    tool_id = ""
    async for raw in sse(chunks):
        if raw == "[DONE]":
            if r.finish not in ("stop", "length", "tool_calls") or bool(r.name) != (
                r.finish == "tool_calls"
            ):
                raise ValueError("finish")
            if r.name and r.text.strip():
                raise ValueError("mixed response")
            if r.finish != "length" and not r.name and not r.text.strip():
                raise ValueError("empty response")
            return r
        packet = obj(raw, 2**20)
        if "error" in packet or type(packet.get("choices")) is not list:
            raise ValueError("SSE packet")
        if not got:
            emit("http.sse")
            got = True
        if packet.get("usage"):
            r.usage = {
                k: v
                for k, v in packet["usage"].items()
                if k in ("prompt_tokens", "completion_tokens") and type(v) is int
            }
        if not packet["choices"]:
            continue
        if len(packet["choices"]) != 1:
            raise ValueError("choices")
        c = packet["choices"][0]
        d = c.get("delta") or {}
        if d.get("function_call"):
            raise ValueError("unsupported")
        for tc in d.get("tool_calls") or []:
            if (
                tc.get("index", 0) != 0
                or tc.get("type", "function") != "function"
                or (tc.get("id") and tool_id)
            ):
                raise ValueError("multiple calls")
            tool_id = tc.get("id") or tool_id
            fn = tc.get("function", {})
            r.name += fn.get("name") or ""
            r.arguments += fn.get("arguments") or ""
            if len(r.arguments) > 4096 or len(r.name) > 64:
                raise ValueError("tool size")
        reasoning = d.get("reasoning_content") or d.get("reasoning")
        if isinstance(reasoning, str) and reasoning:
            emit("reasoning.size", chars=len(reasoning))
        value = d.get("content")
        if value:
            if not isinstance(value, str) or len(r.text) + len(value) > 64000:
                raise ValueError("body")
            if not started and value.strip():
                started = True
                emit("http.body")
            emit("http.content", chars=len(value))
            r.text += value
            if delta:
                await delta(value)
        if c.get("finish_reason"):
            r.finish = c["finish_reason"]
    raise EOFError("missing DONE")


class ServerError(RuntimeError):
    """Transport/setup failures are not scored as incorrect answers."""


class Client:
    def __init__(self, key, entry, demo=False):
        self.model = entry["model"]
        self.key = key
        self.demo = demo
        self.family = "M" if key == "M" else "Q"
        self.context = REFERENCE[self.family]["context"]
        self.params = REFERENCE[self.family]["params"]
        if demo:
            return
        try:
            import httpx
        except ImportError:
            raise SystemExit("Install requirements.txt in your active Python environment.") from None
        url = entry["base_url"].rstrip("/")
        headers = {}
        secret = os.environ.get(entry.get("key_env", ""))
        if secret:
            headers["Authorization"] = "Bearer " + secret
        self.http = httpx.AsyncClient(
            base_url=url + "/",
            headers=headers,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(360, connect=5),
        )
        self.metrics_url = url.rsplit("/", 1)[0] + "/metrics"

    async def close(self):
        if not self.demo:
            await self.http.aclose()

    async def request(self, payload, notify):
        if self.demo:
            raise RuntimeError("use the benchmark's offline fixture")
        import httpx

        try:
            async with self.http.stream("POST", "chat/completions", json=payload) as r:
                if r.status_code != 200:
                    raise ServerError(f"{self.key}: HTTP {r.status_code}, check server and parameters")
                return await decode(r.aiter_bytes(), None, notify)
        except httpx.HTTPError as error:
            raise ServerError(f"{self.key}: {type(error).__name__}") from None

    async def idle(self):
        """When no compatible server counters exist, cancellation is unobserved."""
        if self.demo:
            return False
        import re

        import httpx

        try:
            while True:
                r = await self.http.get(self.metrics_url, timeout=5)
                if r.status_code != 200:
                    return False
                counts = re.findall(
                    r"^(?:vllm|xenithium):(num_requests_running|num_requests_waiting)(?:\{[^}]*\})?\s+([0-9.eE+-]+)",
                    r.text,
                    re.M,
                )
                if len({k for k, _ in counts}) != 2:
                    return False
                if all(float(v) == 0 for _, v in counts):
                    return True
                await asyncio.sleep(0.1)
        except (httpx.HTTPError, ValueError):
            return False

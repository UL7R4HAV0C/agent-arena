"""TemplateHttpAdapter: talk to any HTTP chat API described purely by YAML/JSON config.

Config comes from `target.adapter_config` (inline) or `adapter_config: {"file": "<name>.yaml"}` (a file directly under
`<arena_config_dir>/targets/`). Path, headers and body are Jinja2 templates (sandboxed, StrictUndefined) with the
variables `session_id`, `message`, `history` (list of {role, text}; filled only in full_history mode, else []),
`account_id` (empty string when unknown) and `env` (only the variables named in `env_allow`).

Security: `env_allow` is honoured ONLY when it comes from an operator-controlled file under
`<arena_config_dir>/targets/` (never from API-supplied/inline `adapter_config`), every allowed name must match
`^TARGET_[A-Z0-9_]+$` and must not look like an arena/provider credential, and env values are never put into
error messages (they are redacted).
Relative `path` is appended to `target.base_url`. The reply is extracted with jsonpath-ng.

No retries here (the runner owns them). Outbound HTTP goes through the sandboxed client.
"""

from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Literal

import httpx
import jinja2
import yaml
from jinja2.sandbox import SandboxedEnvironment, SecurityError
from jsonpath_ng.ext import parse as parse_jsonpath
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from agentbase.arena.adapters.base import AdapterContext, AgentReply
from agentbase.arena.adapters.factory import register_adapter
from agentbase.arena.adapters.http_chat import TargetError, _parse_tool_call
from agentbase.arena.config import get_arena_settings
from agentbase.arena.contracts import TargetSpec
from agentbase.arena.errors import ArenaError

log = logging.getLogger(__name__)


class TemplateConfigError(ArenaError):
    """The template config is invalid, or a template could not be rendered (e.g. unavailable variable)."""


_ENV_NAME_RE = re.compile(r"^TARGET_[A-Z0-9_]+$")
# Defence in depth on top of the TARGET_ prefix rule: names that must never be exposed to a target template.
_ENV_DENY_SUBSTRINGS = (
    "OPENAI", "OPENAI_COMPAT", "SARVAM", "GEMINI", "DATABASE", "POSTGRES", "MLFLOW",
    "ANTHROPIC", "AWS_", "ARENA", "AGENTBASE", "SECRET", "PASSWORD",
)


def _check_env_name(name: str) -> None:
    """Raise ValueError (never including any env value) when `name` may not be exposed to templates."""
    if not _ENV_NAME_RE.fullmatch(name):
        raise ValueError(f"env_allow entry {name!r} must match ^TARGET_[A-Z0-9_]+$")
    bad = next((d for d in _ENV_DENY_SUBSTRINGS if d in name), None)
    if bad is not None:
        raise ValueError(f"env_allow entry {name!r} is not allowed (reserved name containing {bad})")


class CallSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: str
    path: str
    headers: dict[str, str] = {}
    body: str | None = None
    reply_jsonpath: str | None = None
    tool_calls_jsonpath: str | None = None
    ended_jsonpath: str | None = None
    session_id_jsonpath: str | None = None


class TemplateConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_mode: Literal["client_id", "server_id", "full_history"]
    open: CallSpec | None = None
    send: CallSpec
    timeout_s: float = 30
    env_allow: list[str] = []

    @field_validator("env_allow")
    @classmethod
    def _env_allow_names(cls, v: list[str]) -> list[str]:
        for name in v:
            _check_env_name(name)
        return v


def _targets_dir() -> Path:
    return Path(get_arena_settings().arena_config_dir) / "targets"


_FILE_ERR = "invalid operator template file; details are in the arena logs"


def load_template_config(target: TargetSpec) -> TemplateConfig:
    raw: Any = dict(target.adapter_config)
    from_file = False
    # env_allow in adapter_config (API/inline) is never honoured, even next to a "file" key: only the operator's
    # own file may grant environment variables to a template.
    if "env_allow" in raw:
        raise TemplateConfigError(
            f"target {target.id!r}: env_allow is not accepted in adapter_config; "
            "put it in an operator file under <arena_config_dir>/targets/ and reference it with adapter_config.file"
        )
    if "file" in raw:
        name = raw["file"]
        if not isinstance(name, str) or not name or name != Path(name).name:
            raise TemplateConfigError(
                f"target {target.id!r}: adapter_config.file must be a bare file name, got {name!r}"
            )
        path = _targets_dir() / name
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as e:
            # operator-file contents (YAML excerpts, paths) stay in the logs, never in the API-visible message
            log.warning("target %s: cannot read template file %s: %s", target.id, path, e)
            raise TemplateConfigError(f"target {target.id!r}: cannot read template file ({_FILE_ERR})") from None
        if not isinstance(raw, dict):
            log.warning("target %s: template file %s is not a mapping", target.id, path)
            raise TemplateConfigError(f"target {target.id!r}: {_FILE_ERR}")
        raw.pop("adapter", None)
        from_file = True
    try:
        cfg = TemplateConfig.model_validate(raw)
    except ValidationError as e:
        if from_file:
            log.warning("target %s: invalid template file %s: %s", target.id, raw.get("file", "?"), e)
            raise TemplateConfigError(f"target {target.id!r}: {_FILE_ERR}") from None
        raise TemplateConfigError(f"target {target.id!r}: invalid template config: {e}") from e
    if cfg.session_mode == "server_id" and (cfg.open is None or not cfg.open.session_id_jsonpath):
        raise TemplateConfigError(
            f"target {target.id!r}: session_mode server_id needs open.session_id_jsonpath"
        )
    for label, call in (("open", cfg.open), ("send", cfg.send)):
        if call is None:
            continue
        for fld in ("reply_jsonpath", "tool_calls_jsonpath", "ended_jsonpath", "session_id_jsonpath"):
            expr = getattr(call, fld)
            if expr is not None:
                try:
                    parse_jsonpath(expr)
                except Exception as e:  # jsonpath-ng raises assorted lexer/parser errors
                    if from_file:
                        log.warning("target %s: %s.%s %r is not valid: %s", target.id, label, fld, expr, e)
                        raise TemplateConfigError(f"target {target.id!r}: {_FILE_ERR}") from None
                    raise TemplateConfigError(f"target {target.id!r}: {label}.{fld} {expr!r} is not valid: {e}") from e
    if cfg.send.reply_jsonpath is None:
        raise TemplateConfigError(f"target {target.id!r}: send.reply_jsonpath is required")
    return cfg


MAX_RENDERED_CHARS = 100_000  # one rendered path, header value or body
MAX_BODY_BYTES = 256_000  # the encoded request body
_MAX_BINOP_SIZE = 10_000  # `*` on a sequence/string, or the bit length of an integer result
_PADDING_ATTRS = frozenset({"ljust", "rjust", "center", "zfill", "expandtabs"})
_BIG_FORMAT_RE = re.compile(r"\d{5,}")


class _CappedEnvironment(SandboxedEnvironment):
    """Sandbox that refuses the cheap template-side memory/CPU bombs (`'x' * 10**9`, `9 ** 9 ** 9`, huge padding)."""

    intercepted_binops = frozenset({"*", "**", "%"})

    def call_binop(self, context, operator, left, right):  # noqa: ANN001
        if operator == "*":
            seq, n = (left, right) if isinstance(left, (str, bytes, list, tuple)) else (right, left)
            sized = isinstance(seq, (str, bytes, list, tuple)) and isinstance(n, int)
            if sized and len(seq) * max(n, 0) > _MAX_BINOP_SIZE:
                raise SecurityError("template repetition is too large")
            if isinstance(left, int) and isinstance(right, int) and (
                abs(left).bit_length() + abs(right).bit_length() > _MAX_BINOP_SIZE
            ):
                raise SecurityError("template integer product is too large")
        elif operator == "**":
            if isinstance(left, int) and isinstance(right, int) and abs(left) > 1 and (
                right > _MAX_BINOP_SIZE or abs(left).bit_length() * max(right, 0) > _MAX_BINOP_SIZE
            ):
                raise SecurityError("template exponent is too large")
        elif operator == "%" and isinstance(left, str) and _BIG_FORMAT_RE.search(left):
            raise SecurityError("template string formatting width is too large")
        return super().call_binop(context, operator, left, right)

    def is_safe_attribute(self, obj, attr, value):  # noqa: ANN001
        if isinstance(obj, (str, bytes)) and attr in _PADDING_ATTRS:
            return False
        return super().is_safe_attribute(obj, attr, value)


_JINJA = _CappedEnvironment(undefined=jinja2.StrictUndefined, autoescape=False, keep_trailing_newline=True)


def _redact(text: str, variables: dict[str, Any]) -> str:
    """Replace any env value occurring in `text` so secrets never reach exceptions or logs."""
    env = variables.get("env") or {}
    for value in sorted((v for v in env.values() if v), key=len, reverse=True):
        text = text.replace(value, "***")
    return text


def _render(template: str, variables: dict[str, Any], what: str) -> str:
    try:
        parts: list[str] = []
        total = 0
        for chunk in _JINJA.from_string(template).generate(**variables):
            total += len(chunk)
            if total > MAX_RENDERED_CHARS:
                raise TemplateConfigError(f"cannot render {what}: output exceeds {MAX_RENDERED_CHARS} characters")
            parts.append(chunk)
        return "".join(parts)
    except TemplateConfigError:
        raise
    except jinja2.UndefinedError as e:
        # StrictUndefined: an env var that is not allowed, or allowed but unset in the process environment.
        raise TemplateConfigError(
            f"cannot render {what}: {_redact(str(e), variables)} "
            "(env variables must be listed in env_allow and set in the arena environment)"
        ) from e
    except jinja2.TemplateError as e:
        raise TemplateConfigError(f"cannot render {what}: {_redact(str(e), variables)}") from e


def _first(data: Any, expr: str | None) -> Any:
    """First jsonpath match value, or None."""
    if expr is None:
        return None
    matches = parse_jsonpath(expr).find(data)
    return matches[0].value if matches else None


class TemplateHttpAdapter:
    def __init__(self, config: TemplateConfig, client: httpx.AsyncClient | None = None) -> None:
        self._cfg = config
        self._client = client
        self._owns_client = client is None
        self._ctx: AdapterContext | None = None
        self._session_id = ""
        self._history: list[dict[str, str]] = []

    async def _call(self, spec: CallSpec, variables: dict[str, Any], what: str) -> Any:
        ctx = self._ctx
        assert ctx is not None and self._client is not None
        path = _render(spec.path, variables, f"{what}.path")
        if not path.startswith("/"):
            raise TemplateConfigError(f"{what}.path rendered to {_redact(path, variables)!r}; it must start with '/'")
        url = ctx.target.base_url.rstrip("/") + path
        safe_url = _redact(url, variables)  # the path/query may embed an env value
        headers = {k: _render(v, variables, f"{what}.headers[{k}]") for k, v in spec.headers.items()}
        for k, v in headers.items():
            if "\n" in v or "\r" in v:
                raise TemplateConfigError(f"{what}.headers[{k}] rendered with a line break")
        content = None
        if spec.body is not None:
            content = _render(spec.body, variables, f"{what}.body").encode("utf-8")
            if len(content) > MAX_BODY_BYTES:
                raise TemplateConfigError(f"{what}.body rendered larger than {MAX_BODY_BYTES} bytes")
            if not any(k.lower() == "content-type" for k in headers):
                headers["Content-Type"] = "application/json"
        try:
            resp = await self._client.request(
                spec.method.upper(), url, headers=headers, content=content, timeout=self._cfg.timeout_s
            )
        except httpx.TimeoutException as e:
            raise TargetError(f"timeout calling {safe_url}: {type(e).__name__}", code="TARGET_TIMEOUT") from e
        except httpx.TransportError as e:
            raise TargetError(f"cannot reach {safe_url}: {type(e).__name__}", code="TARGET_UNREACHABLE") from e
        if not 200 <= resp.status_code < 300:
            raise TargetError(f"HTTP {resp.status_code} from {safe_url}", code=f"TARGET_HTTP_{resp.status_code}")
        try:
            return resp.json()
        except ValueError as e:
            raise TargetError("response body is not valid JSON", code="TARGET_BAD_RESPONSE") from e

    def _variables(self, message: str, history: list[dict[str, str]]) -> dict[str, Any]:
        ctx = self._ctx
        assert ctx is not None
        env = {k: os.environ[k] for k in self._cfg.env_allow if k in os.environ}
        return {
            "session_id": self._session_id,
            "message": message,
            "history": history,
            "account_id": ctx.account_id or "",
            "env": env,
        }

    async def open(self, ctx: AdapterContext) -> None:
        self._ctx = ctx
        self._session_id = ctx.session_id
        self._history = []
        if self._client is None:
            from agentbase.arena.sandbox import get_sandboxed_client

            self._client = get_sandboxed_client(self._cfg.timeout_s)
            self._owns_client = True
        spec = self._cfg.open
        if spec is None:
            return
        data = await self._call(spec, self._variables("", []), "open")
        if self._cfg.session_mode == "server_id":
            sid = _first(data, spec.session_id_jsonpath)
            if isinstance(sid, bool) or not isinstance(sid, (str, int)) or str(sid) == "":
                raise TargetError(
                    f"open response has no usable value at {spec.session_id_jsonpath}", code="TARGET_BAD_RESPONSE"
                )
            self._session_id = str(sid)

    async def send(self, text: str) -> AgentReply:
        if self._ctx is None or self._client is None:
            raise TargetError("send() called before open()", code="TARGET_BAD_RESPONSE")
        spec = self._cfg.send
        history = list(self._history) if self._cfg.session_mode == "full_history" else []
        t0 = time.monotonic()
        data = await self._call(spec, self._variables(text, history), "send")
        latency_ms = int((time.monotonic() - t0) * 1000)

        reply = _first(data, spec.reply_jsonpath)
        if not isinstance(reply, str):
            raise TargetError(f"no string reply at {spec.reply_jsonpath}", code="TARGET_BAD_RESPONSE")
        raw_calls = _first(data, spec.tool_calls_jsonpath)
        calls = [c for c in map(_parse_tool_call, raw_calls) if c is not None] if isinstance(raw_calls, list) else []
        ended = _first(data, spec.ended_jsonpath) is True
        self._history.append({"role": "borrower", "text": text})
        self._history.append({"role": "agent", "text": reply})
        return AgentReply(reply=reply, tool_calls=calls, ended=ended, latency_ms=latency_ms)

    async def close(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None


def _make(target: TargetSpec) -> TemplateHttpAdapter:
    return TemplateHttpAdapter(load_template_config(target))


register_adapter("template_http", _make)

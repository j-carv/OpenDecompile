"""Async LLM client supporting OpenAI-compatible HTTP APIs and authenticated Codex CLI."""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from src.config import LLMBackend, PipelineConfig

T = TypeVar("T", bound=BaseModel)

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


class LLMClientError(RuntimeError):
    """Raised when an LLM call fails or returns invalid structured JSON."""


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract and parse the first valid JSON object from an LLM response."""
    text = raw_text.strip()
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    match = _JSON_BLOCK_RE.search(text)
    if match:
        try:
            parsed = json.loads(match.group(1))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            raise LLMClientError(f"Malformed JSON object in LLM response: {exc}") from exc

    raise LLMClientError("No JSON object found in LLM response.")


_RATE_LIMIT_MARKERS = (
    "rate limit",
    "rate_limit",
    "too many requests",
    "429",
    "usage limit",
    "quota",
    "try again in",
)


def is_rate_limit_error(text: str) -> bool:
    """Return True if stderr/message indicates a temporary provider rate or usage limit."""
    lower = text.lower()
    return any(marker in lower for marker in _RATE_LIMIT_MARKERS)


def build_strict_json_schema(response_model: type[BaseModel]) -> dict[str, Any]:
    """Generate a strict JSON Schema compatible with `codex exec --output-schema`."""
    schema = response_model.model_json_schema()
    schema["additionalProperties"] = False
    if "properties" in schema and isinstance(schema["properties"], dict):
        schema["required"] = list(schema["properties"].keys())
    return schema


def extract_opencode_json_text(raw_stdout: str) -> str:
    """Extract concatenated assistant text from `opencode run --format json` NDJSON output."""
    chunks: list[str] = []
    for line in raw_stdout.splitlines():
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        part = event.get("part")
        if (
            event.get("type") == "text"
            and isinstance(part, dict)
            and isinstance(part.get("text"), str)
        ):
            chunks.append(part["text"])
        elif isinstance(event.get("text"), str):
            chunks.append(event["text"])
        elif isinstance(event.get("content"), str) and event.get("role") == "assistant":
            chunks.append(event["content"])
    return "".join(chunks).strip() if chunks else raw_stdout.strip()


class AsyncLLMClient:
    """Provider-agnostic async client supporting HTTP APIs and `codex exec` CLI."""

    def __init__(self, config: PipelineConfig | None = None) -> None:
        self.config = config or PipelineConfig()
        self._client: httpx.AsyncClient | None = None

    def _resolve_http_endpoint(self) -> tuple[str, str, dict[str, str]]:
        """Resolve base URL, API key, and extra headers for HTTP backends (OpenAI or OpenRouter)."""
        headers = {"Content-Type": "application/json"}
        if self.config.llm_backend == LLMBackend.OPENROUTER:
            api_key = (
                self.config.openrouter_api_key
                or os.environ.get("OPENROUTER_API_KEY", "")
                or self.config.llm_api_key
            )
            base_url = self.config.openrouter_base_url.rstrip("/")
            if self.config.openrouter_site_url:
                headers["HTTP-Referer"] = self.config.openrouter_site_url
            if self.config.openrouter_app_name:
                headers["X-Title"] = self.config.openrouter_app_name
        elif self.config.llm_backend == LLMBackend.OPENCODE_ZEN:
            api_key = (
                self.config.opencode_api_key
                or os.environ.get("OPENCODE_API_KEY", "")
                or self.config.llm_api_key
            )
            base_url = self.config.opencode_zen_base_url.rstrip("/")
        else:
            api_key = self.config.llm_api_key
            base_url = self.config.llm_base_url.rstrip("/")

        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return base_url, api_key, headers

    async def __aenter__(self) -> AsyncLLMClient:
        if self.config.llm_backend in (
            LLMBackend.OPENAI_API,
            LLMBackend.OPENROUTER,
            LLMBackend.OPENCODE_ZEN,
        ):
            base_url, _, headers = self._resolve_http_endpoint()
            self._client = httpx.AsyncClient(
                base_url=base_url,
                headers=headers,
                timeout=httpx.Timeout(self.config.llm_timeout_seconds),
            )
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def complete_json(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        temperature: float = 0.2,
        max_tokens: int = 8192,
        reasoning_effort: str | None = None,
    ) -> T:
        """Execute a structured JSON completion via the configured backend."""
        if self.config.llm_backend == LLMBackend.CODEX_CLI:
            return await self._complete_via_codex_cli(
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_model=response_model,
                reasoning_effort=reasoning_effort,
            )
        if self.config.llm_backend == LLMBackend.OPENCODE_CLI:
            return await self._complete_via_opencode_cli(
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_model=response_model,
            )
        return await self._complete_via_http(
            model=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=response_model,
            temperature=temperature,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
        )

    async def _complete_via_opencode_cli(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
    ) -> T:
        opencode_bin = shutil.which(self.config.opencode_cli_bin) or self.config.opencode_cli_bin
        if shutil.which(opencode_bin) is None and not Path(opencode_bin).is_file():
            raise LLMClientError(
                f"OpenCode CLI binary '{self.config.opencode_cli_bin}' not found in PATH. "
                "Install it with `npm install -g opencode-ai` (or `curl -fsSL https://opencode.ai/install | bash`)."
            )

        schema_json = json.dumps(build_strict_json_schema(response_model), indent=2)
        combined_prompt = (
            f"SYSTEM INSTRUCTIONS:\n{system_prompt}\n\n"
            f"USER TASK:\n{user_prompt}\n\n"
            f"REQUIRED JSON SCHEMA:\n```json\n{schema_json}\n```\n\n"
            "IMPORTANT: Do NOT call any tools, run shell commands, or read/write files. "
            "Respond ONLY with a single raw JSON object matching the required schema."
        )
        env = os.environ.copy()
        api_key = self.config.opencode_api_key or os.environ.get("OPENCODE_API_KEY", "")
        if api_key:
            env["OPENCODE_API_KEY"] = api_key

        last_error: Exception | None = None
        normal_attempt = 0
        rate_limit_waits = 0

        while normal_attempt < self.config.llm_max_retries:
            cmd = [opencode_bin, "run", "--model", model, "--format", "json"]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=env,
                )
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(combined_prompt.encode("utf-8")),
                    timeout=self.config.llm_timeout_seconds,
                )
                stdout_text = stdout_b.decode("utf-8", errors="replace")
                stderr_text = stderr_b.decode("utf-8", errors="replace")

                if proc.returncode != 0:
                    combined_err = f"{stderr_text}\n{stdout_text}"
                    if (
                        is_rate_limit_error(combined_err)
                        and rate_limit_waits < self.config.codex_max_rate_limit_waits
                    ):
                        rate_limit_waits += 1
                        base_wait = self.config.codex_rate_limit_cooldown_seconds * rate_limit_waits
                        cooldown = min(base_wait + random.uniform(0.0, 10.0), 600.0)
                        await asyncio.sleep(cooldown)
                        continue
                    err_detail = (stderr_text.strip() or stdout_text.strip())[-500:]
                    raise LLMClientError(
                        f"opencode run failed (exit {proc.returncode}): {err_detail}"
                    )

                raw_content = extract_opencode_json_text(stdout_text)
                parsed_dict = extract_json_object(raw_content)
                return response_model.model_validate(parsed_dict)
            except (TimeoutError, OSError, LLMClientError, ValidationError) as exc:
                last_error = (
                    LLMClientError(
                        f"opencode run timed out after {self.config.llm_timeout_seconds}s"
                    )
                    if isinstance(exc, TimeoutError)
                    else exc
                )
                normal_attempt += 1
                if normal_attempt < self.config.llm_max_retries:
                    await asyncio.sleep(min(2.0 ** (normal_attempt - 1), 16.0))

        err_msg = str(last_error) or type(last_error).__name__
        raise LLMClientError(
            f"OpenCode CLI call failed after {self.config.llm_max_retries} attempts: {err_msg}"
        ) from last_error

    async def _complete_via_codex_cli(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        reasoning_effort: str | None = None,
    ) -> T:
        codex_bin = shutil.which(self.config.codex_cli_bin) or self.config.codex_cli_bin
        if shutil.which(codex_bin) is None and not Path(codex_bin).is_file():
            raise LLMClientError(
                f"Codex CLI binary '{self.config.codex_cli_bin}' not found in PATH. "
                "Install it with `npm install -g @openai/codex` and sign in with `codex login`."
            )

        combined_prompt = (
            f"SYSTEM INSTRUCTIONS:\n{system_prompt}\n\n"
            f"USER TASK:\n{user_prompt}\n\n"
            "IMPORTANT: Do not run shell commands or modify files. "
            "Respond ONLY with the JSON object matching the required output schema."
        )
        schema_dict = build_strict_json_schema(response_model)
        last_error: Exception | None = None
        normal_attempt = 0
        rate_limit_waits = 0

        while normal_attempt < self.config.llm_max_retries:
            with tempfile.TemporaryDirectory(prefix="codex_req_") as tmp_str:
                tmp_dir = Path(tmp_str)
                schema_path = tmp_dir / "schema.json"
                output_path = tmp_dir / "last_message.json"
                schema_path.write_text(json.dumps(schema_dict, indent=2), encoding="utf-8")

                cmd = [
                    codex_bin,
                    "exec",
                    "--model",
                    model,
                ]
                if reasoning_effort:
                    cmd.extend(["-c", f'model_reasoning_effort="{reasoning_effort}"'])
                cmd.extend(
                    [
                        "--output-schema",
                        str(schema_path),
                        "--output-last-message",
                        str(output_path),
                        "--skip-git-repo-check",
                        "--sandbox",
                        "read-only",
                        "-",
                    ]
                )
                try:
                    proc = await asyncio.create_subprocess_exec(
                        *cmd,
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    stdout_b, stderr_b = await asyncio.wait_for(
                        proc.communicate(combined_prompt.encode("utf-8")),
                        timeout=self.config.llm_timeout_seconds,
                    )
                    stdout_text = stdout_b.decode("utf-8", errors="replace")
                    stderr_text = stderr_b.decode("utf-8", errors="replace")

                    if proc.returncode != 0:
                        combined_err = f"{stderr_text}\n{stdout_text}"
                        if (
                            is_rate_limit_error(combined_err)
                            and rate_limit_waits < self.config.codex_max_rate_limit_waits
                        ):
                            rate_limit_waits += 1
                            cooldown = min(
                                self.config.codex_rate_limit_cooldown_seconds * rate_limit_waits,
                                600.0,
                            )
                            await asyncio.sleep(cooldown)
                            continue
                        raise LLMClientError(
                            f"codex exec failed (exit {proc.returncode}): {stderr_text[-500:]}"
                        )

                    raw_content = (
                        output_path.read_text(encoding="utf-8")
                        if output_path.is_file() and output_path.stat().st_size > 0
                        else stdout_text
                    )
                    parsed_dict = extract_json_object(raw_content)
                    return response_model.model_validate(parsed_dict)
                except (
                    TimeoutError,
                    OSError,
                    LLMClientError,
                    ValidationError,
                ) as exc:
                    last_error = exc
                    normal_attempt += 1
                    if normal_attempt < self.config.llm_max_retries:
                        await asyncio.sleep(min(2.0 ** (normal_attempt - 1), 16.0))

        raise LLMClientError(
            f"Codex CLI call failed after {self.config.llm_max_retries} attempts: {last_error}"
        ) from last_error

    async def _complete_via_http(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        temperature: float,
        max_tokens: int,
        reasoning_effort: str | None = None,
    ) -> T:
        _, api_key, _ = self._resolve_http_endpoint()
        if not api_key:
            if self.config.llm_backend == LLMBackend.OPENROUTER:
                env_hint = "OPENROUTER_API_KEY / GHIDRA_RE_OPENROUTER_API_KEY"
            elif self.config.llm_backend == LLMBackend.OPENCODE_ZEN:
                env_hint = "OPENCODE_API_KEY / GHIDRA_RE_OPENCODE_API_KEY"
            else:
                env_hint = "GHIDRA_RE_LLM_API_KEY"
            raise LLMClientError(
                f"{env_hint} is not set. Configure an API key or use --backend opencode_cli / codex_cli."
            )

        owns_client = self._client is None
        if owns_client:
            await self.__aenter__()
        assert self._client is not None

        payload: dict[str, Any] = {
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if (
            self.config.llm_backend == LLMBackend.OPENROUTER
            and reasoning_effort
            and reasoning_effort != "none"
        ):
            payload["reasoning"] = {"effort": reasoning_effort}

        last_error: Exception | None = None
        try:
            for attempt in range(1, self.config.llm_max_retries + 1):
                retry_after: float | None = None
                try:
                    resp = await self._client.post("/chat/completions", json=payload)
                    if resp.status_code in (429, 500, 502, 503, 504):
                        raw_ra = resp.headers.get("Retry-After")
                        if raw_ra:
                            try:
                                retry_after = max(0.0, min(float(raw_ra), 60.0))
                            except ValueError:
                                retry_after = None
                        raise LLMClientError(
                            f"Transient HTTP {resp.status_code}: {resp.text[:300]}"
                        )
                    resp.raise_for_status()
                    data = resp.json()
                    content = data["choices"][0]["message"]["content"]
                    if not isinstance(content, str) or not content.strip():
                        raise LLMClientError("Empty message content returned by LLM.")
                    parsed_dict = extract_json_object(content)
                    return response_model.model_validate(parsed_dict)
                except (
                    httpx.HTTPError,
                    KeyError,
                    IndexError,
                    LLMClientError,
                    ValidationError,
                ) as exc:
                    last_error = exc
                    if attempt < self.config.llm_max_retries:
                        base_backoff = (
                            retry_after
                            if retry_after is not None
                            else min(2.0 ** (attempt - 1), 16.0)
                        )
                        await asyncio.sleep(base_backoff + random.uniform(0.0, 0.5))
            raise LLMClientError(
                f"LLM call failed after {self.config.llm_max_retries} attempts: {last_error}"
            ) from last_error
        finally:
            if owns_client:
                await self.__aexit__()

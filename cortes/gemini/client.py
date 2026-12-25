from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

DEFAULT_TEXT_MODEL = "gemini-3-flash-preview"
DEFAULT_TEXT_FALLBACK_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-flash-latest",
)


@dataclass(slots=True)
class GeminiResult:
    ok: bool
    model: str = ""
    data: Any = None
    text: str = ""
    attempts: list[dict[str, Any]] = field(default_factory=list)
    error: str = ""


class GeminiApiError(RuntimeError):
    """Erro da Gemini API com histórico de tentativas (sem expor a chave)."""

    def __init__(self, message: str, attempts: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.attempts = attempts or []


def resolve_api_key() -> str:
    """Lê GEMINI_API_KEY do ambiente ou, no Windows, das variáveis do usuário."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key:
        return key
    if os.name == "nt":
        try:
            import winreg  # type: ignore

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as reg_key:
                value, _ = winreg.QueryValueEx(reg_key, "GEMINI_API_KEY")
                if isinstance(value, str) and value.strip():
                    return value.strip()
        except Exception:
            pass
    raise RuntimeError("GEMINI_API_KEY não configurada no ambiente.")


def _split_models(raw: str | None) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for part in re.split(r"[,;\s]+", str(raw)):
        name = part.strip()
        if name:
            out.append(name)
    return out


def _dedupe(models: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for m in models:
        name = (m or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def resolve_text_models(primary: str | None = None, fallbacks: list[str] | str | None = None) -> list[str]:
    chosen = (
        primary
        or os.environ.get("GEMINI_TEXT_MODEL")
        or os.environ.get("GEMINI_MODEL")
        or DEFAULT_TEXT_MODEL
    )
    env_fallbacks = (
        os.environ.get("GEMINI_TEXT_FALLBACK_MODELS")
        or os.environ.get("GEMINI_FALLBACK_MODELS")
        or ""
    )
    extra = _split_models(env_fallbacks)
    if isinstance(fallbacks, str):
        extra = _split_models(fallbacks) + extra
    elif fallbacks:
        extra = list(fallbacks) + extra
    return _dedupe([str(chosen)] + extra + list(DEFAULT_TEXT_FALLBACK_MODELS))


def _redact(text: str, api_key: str) -> str:
    out = str(text or "")
    if api_key:
        out = out.replace(api_key, "***")
    # Defensive: hide anything that looks like a Google API key.
    out = re.sub(r"AIza[0-9A-Za-z_-]{20,}", "***", out)
    return out


def _short_error_body(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return ""
    try:
        payload = json.loads(text)
        err = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(err, dict):
            msg = str(err.get("message") or "")
            status = str(err.get("status") or "")
            if msg:
                return f"{status}: {msg}" if status else msg
    except Exception:
        pass
    return text


def _retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        sec = float(raw)
        if sec >= 0:
            return min(sec, 60.0)
    except Exception:
        pass
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(raw)
        if dt is not None:
            import datetime as _dt
            now = _dt.datetime.now(dt.tzinfo) if dt.tzinfo else _dt.datetime.utcnow()
            sec = (dt - now).total_seconds()
            if sec >= 0:
                return min(sec, 60.0)
    except Exception:
        pass
    return None


def _post_generate_content(
    *,
    model: str,
    api_key: str,
    body: dict[str, Any],
    timeout: int = 90,
) -> dict[str, Any]:
    import time as _time

    url = f"{API_BASE}/{model}:generateContent"
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    last_err: Exception | None = None
    max_attempts = 4
    for attempt in range(1, max_attempts + 1):
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            try:
                return json.loads(raw)
            except Exception as e:
                raise RuntimeError("Gemini API retornou resposta que não é JSON válido.") from e
        except urllib.error.HTTPError as e:
            try:
                detail_raw = e.read()
            except Exception:
                detail_raw = b""
            detail = _short_error_body(detail_raw)[:700]
            msg = f"HTTP {e.code}: {detail}".strip()
            last_err = RuntimeError(msg)
            retryable = int(getattr(e, "code", 0) or 0) == 429 or int(getattr(e, "code", 0) or 0) >= 500
            if retryable and attempt < max_attempts:
                retry_after = _retry_after_seconds(e.headers.get("Retry-After") if getattr(e, "headers", None) else None)
                delay = retry_after if retry_after is not None else min(2 ** (attempt - 1), 8)
                print(f"[gemini] {_redact(msg, api_key)}; retry {attempt}/{max_attempts - 1} em {delay:.1f}s", file=sys.stderr)
                _time.sleep(delay)
                continue
            raise last_err from e
        except Exception as e:
            msg = _redact(str(e), api_key)
            last_err = RuntimeError(f"Falha ao chamar Gemini API: {msg}")
            # timeout/erro transitório de rede
            if attempt < max_attempts:
                delay = min(2 ** (attempt - 1), 8)
                print(f"[gemini] erro transitório ({msg[:200]}); retry {attempt}/{max_attempts - 1} em {delay:.1f}s", file=sys.stderr)
                _time.sleep(delay)
                continue
            raise last_err from e
    if last_err:
        raise last_err
    raise RuntimeError("Falha ao chamar Gemini API.")


def _extract_text(payload: dict[str, Any]) -> str:
    candidates = payload.get("candidates") or []
    if not candidates:
        feedback = payload.get("promptFeedback") or {}
        reason = str(feedback.get("blockReason") or "").strip()
        if reason:
            raise RuntimeError(f"Gemini bloqueou o prompt ({reason}).")
        raise RuntimeError("Gemini API não retornou candidatos.")
    first = candidates[0] or {}
    finish = str(first.get("finishReason") or "")
    parts = (((first.get("content") or {}).get("parts")) or [])
    text = ""
    for part in parts:
        if isinstance(part, dict) and part.get("text"):
            text += str(part["text"])
    if not text.strip():
        if finish and finish not in {"STOP", "MAX_TOKENS"}:
            raise RuntimeError(f"Gemini API retornou resposta vazia (finishReason={finish}).")
        raise RuntimeError("Gemini API retornou resposta vazia.")
    return text


def _parse_json_payload(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\s*```$", "", raw)
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", raw)
    if not m:
        raise RuntimeError("Gemini API não retornou JSON válido.")
    try:
        data = json.loads(m.group(0))
    except Exception as e:
        raise RuntimeError(f"Gemini API não retornou JSON válido: {e}") from e
    if not isinstance(data, dict):
        raise RuntimeError("Gemini API não retornou um objeto JSON.")
    return data


def generate_json(
    prompt: str,
    *,
    models: list[str] | None = None,
    primary_model: str | None = None,
    fallbacks: list[str] | str | None = None,
    temperature: float = 0.75,
    max_output_tokens: int = 4096,
    timeout: int = 90,
) -> GeminiResult:
    api_key = resolve_api_key()
    chain = _dedupe(list(models or [])) or resolve_text_models(primary_model, fallbacks)
    attempts: list[dict[str, Any]] = []
    last_error = ""
    for model in chain:
        attempt: dict[str, Any] = {"model": model, "ok": False, "error": ""}
        try:
            body = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": temperature,
                    "responseMimeType": "application/json",
                    "maxOutputTokens": max_output_tokens,
                },
            }
            payload = _post_generate_content(model=model, api_key=api_key, body=body, timeout=timeout)
            text = _extract_text(payload)
            data = _parse_json_payload(text)
            attempt["ok"] = True
            attempts.append(attempt)
            return GeminiResult(ok=True, model=model, data=data, text=text, attempts=attempts)
        except Exception as e:
            msg = _redact(str(e), api_key)[:500]
            attempt["error"] = msg
            attempts.append(attempt)
            last_error = f"{model}: {msg}"
    raise GeminiApiError(f"Todos os modelos Gemini falharam para texto. Último erro: {last_error}", attempts)

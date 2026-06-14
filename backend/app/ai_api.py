"""AI settings + secrets API (slice 1A.9).

Lets the operator enter / rotate the Anthropic API key (stored in the encrypted
`secrets` table), pick the model, and toggle "auto-classify with AI at import".
The key value is never returned — only whether one is set and a last-4 hint.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import (
    DEFAULT_CLAUDE_MODEL,
    SECRET_ANTHROPIC_API_KEY,
    SETTING_CLAUDE_AUTO_CLASSIFY,
    SETTING_CLAUDE_MODEL,
    Secret,
    Setting,
)

router = APIRouter(prefix="/api/ai", tags=["ai"])

# Models the operator can pick in the Settings dropdown (friendly → id).
SELECTABLE_MODELS = [
    {"id": "claude-sonnet-4-6", "label": "Sonnet 4.6 (recommended — balanced)"},
    {"id": "claude-haiku-4-5", "label": "Haiku 4.5 (cheapest, fastest)"},
    {"id": "claude-opus-4-8", "label": "Opus 4.8 (most capable, priciest)"},
]


class AiSettingsOut(BaseModel):
    key_set: bool
    key_hint: Optional[str] = None  # last 4 chars, e.g. "…AB12"
    model: str
    auto_classify: bool
    default_model: str = DEFAULT_CLAUDE_MODEL
    models: list[dict] = Field(default_factory=lambda: SELECTABLE_MODELS)


class KeyBody(BaseModel):
    api_key: str = Field(min_length=8, max_length=400)


class SettingsPatch(BaseModel):
    model: Optional[str] = None
    auto_classify: Optional[bool] = None


def _read(s: Session) -> AiSettingsOut:
    key = s.get(Secret, SECRET_ANTHROPIC_API_KEY)
    model = s.get(Setting, SETTING_CLAUDE_MODEL)
    auto = s.get(Setting, SETTING_CLAUDE_AUTO_CLASSIFY)
    key_val = key.value.strip() if key else ""
    return AiSettingsOut(
        key_set=bool(key_val),
        key_hint=("…" + key_val[-4:]) if key_val else None,
        model=model.value if model and model.value else DEFAULT_CLAUDE_MODEL,
        auto_classify=bool(auto and auto.value == "true"),
    )


@router.get("/settings", response_model=AiSettingsOut)
def get_ai_settings(s: Session = Depends(get_session)) -> AiSettingsOut:
    return _read(s)


@router.put("/key", response_model=AiSettingsOut)
def set_key(body: KeyBody, s: Session = Depends(get_session)) -> AiSettingsOut:
    val = body.api_key.strip()
    if not val:
        raise HTTPException(status_code=400, detail="API key cannot be blank")
    row = s.get(Secret, SECRET_ANTHROPIC_API_KEY)
    if row is None:
        s.add(Secret(key=SECRET_ANTHROPIC_API_KEY, value=val))
    else:
        row.value = val
    s.flush()
    return _read(s)


@router.delete("/key", response_model=AiSettingsOut)
def clear_key(s: Session = Depends(get_session)) -> AiSettingsOut:
    row = s.get(Secret, SECRET_ANTHROPIC_API_KEY)
    if row is not None:
        s.delete(row)
    s.flush()
    return _read(s)


@router.put("/settings", response_model=AiSettingsOut)
def patch_ai_settings(body: SettingsPatch, s: Session = Depends(get_session)) -> AiSettingsOut:
    if body.model is not None:
        if body.model not in {m["id"] for m in SELECTABLE_MODELS}:
            raise HTTPException(status_code=400, detail=f"Unknown model: {body.model}")
        _upsert(s, SETTING_CLAUDE_MODEL, body.model)
    if body.auto_classify is not None:
        _upsert(s, SETTING_CLAUDE_AUTO_CLASSIFY, "true" if body.auto_classify else "false")
    s.flush()
    return _read(s)


def _upsert(s: Session, key: str, value: str) -> None:
    row = s.get(Setting, key)
    if row is None:
        s.add(Setting(key=key, value=value))
    else:
        row.value = value

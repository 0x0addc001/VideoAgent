"""Shot IR / Visual Program DSL for P2.

The DSL is intentionally small: entities, actions, camera motion, and layer
ordering.  It compiles to a deterministic prompt fragment and a control-preview
description.  Video rendering is a later pass.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

ActionKind = Literal["rotate", "translate", "scale", "fade"]
CameraMovement = Literal["static", "pan", "zoom", "orbit"]


class VisualEntity(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["subject", "product", "logo", "text", "background"] = "subject"
    description: str = Field(default="", max_length=1000)


class VisualAction(BaseModel):
    target: str = Field(min_length=1, max_length=80)
    kind: ActionKind
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    params: dict[str, float | str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_time(self) -> VisualAction:
        if self.end <= self.start:
            raise ValueError("action end must be greater than start")
        return self


class VisualCamera(BaseModel):
    movement: CameraMovement = "static"
    start: float = Field(default=0, ge=0)
    end: float = Field(default=0, ge=0)
    params: dict[str, float | str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_time(self) -> VisualCamera:
        if self.end < self.start:
            raise ValueError("camera end must not be before start")
        return self


class VisualLayers(BaseModel):
    order: list[str] = Field(default_factory=list)


class VisualProgram(BaseModel):
    version: Literal[1] = 1
    duration_seconds: float = Field(gt=0, le=30)
    entities: list[VisualEntity] = Field(default_factory=list)
    actions: list[VisualAction] = Field(default_factory=list)
    camera: VisualCamera = Field(default_factory=VisualCamera)
    layers: VisualLayers = Field(default_factory=VisualLayers)

    @model_validator(mode="after")
    def validate_references(self) -> VisualProgram:
        entity_ids = [entity.id for entity in self.entities]
        if len(entity_ids) != len(set(entity_ids)):
            raise ValueError("entity IDs must be unique")
        known = set(entity_ids)
        for action in self.actions:
            if action.target not in known:
                raise ValueError(f"unknown action target: {action.target}")
            if action.end > self.duration_seconds:
                raise ValueError(f"action exceeds duration: {action.target}")
        if self.camera.end > self.duration_seconds:
            raise ValueError("camera exceeds duration")
        for layer in self.layers.order:
            if layer not in known:
                raise ValueError(f"unknown layer entity: {layer}")
        return self


class ProviderCapabilities(BaseModel):
    supports_text: bool = True
    supports_image_reference: bool = False
    supports_first_last_frame: bool = False
    supports_control_video: bool = False
    supports_audio: bool = False
    max_duration_seconds: int = 5


def lower_visual_program(program: VisualProgram, base_prompt: str) -> str:
    """Compile the visual program into a deterministic provider prompt."""
    parts = [base_prompt.strip()]
    if program.entities:
        entities = ", ".join(
            f"{entity.name} ({entity.kind})" for entity in program.entities
        )
        parts.append(f"entities: {entities}")
    if program.actions:
        actions = "; ".join(
            f"{action.target} {action.kind} from {action.start:.1f}s to {action.end:.1f}s"
            for action in program.actions
        )
        parts.append(f"actions: {actions}")
    if program.camera.movement != "static":
        parts.append(
            f"camera: {program.camera.movement} from "
            f"{program.camera.start:.1f}s to {program.camera.end:.1f}s"
        )
    if program.layers.order:
        parts.append(f"layer order: {', '.join(program.layers.order)}")
    return ". ".join(part for part in parts if part)


def control_video_policy(capabilities: ProviderCapabilities) -> str:
    if capabilities.supports_control_video:
        return "control-video"
    return "control preview only; provider falls back to prompt/reference"

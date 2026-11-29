from __future__ import annotations

from dataclasses import dataclass, asdict
from enum import Enum
from typing import Any, Dict, List, Optional


class DependencyMode(str, Enum):
    STRICT = "strict"
    FALLBACK = "fallback"
    INSTALL = "install"


@dataclass
class DependencyDecision:
    mode: DependencyMode
    missing_modules: List[str]
    should_stop: bool
    should_rewrite: bool
    should_install: bool
    reason: str
    dependencies_ready: bool = True

    def to_dict(self) -> Dict[str, object]:
        data = asdict(self)
        data["mode"] = self.mode.value
        return data


def _coerce_dependency_mode(mode: Any) -> Optional[DependencyMode]:
    if isinstance(mode, DependencyMode):
        return mode
    if isinstance(mode, str):
        cleaned = mode.strip().lower()
        for item in DependencyMode:
            if item.value == cleaned:
                return item
    return None


def _normalize_missing_modules(missing_modules: Any) -> List[str]:
    if not missing_modules:
        return []
    if isinstance(missing_modules, (str, bytes)):
        items = [missing_modules]
    else:
        try:
            items = list(missing_modules)
        except TypeError:
            items = [str(missing_modules)]
    return sorted({str(mod).strip() for mod in items if str(mod).strip()})


def decide_dependency_action(
    missing_modules: List[str],
    mode: DependencyMode = DependencyMode.STRICT,
    *,
    allow_install: bool = False,
) -> DependencyDecision:
    """
    Decide what the pipeline should do when dependencies are missing.

    - STRICT   -> stop and report; never rewrite or install
    - FALLBACK -> allow an explicit rewrite step (execution remains not ready)
    - INSTALL  -> permit controlled installation ONLY when allow_install=True;
                  otherwise fail closed and stop
    - Unknown/invalid mode -> fail closed under STRICT policy
    """
    normalized_missing = _normalize_missing_modules(missing_modules)
    resolved_mode = _coerce_dependency_mode(mode)

    if resolved_mode is None:
        return DependencyDecision(
            mode=DependencyMode.STRICT,
            missing_modules=normalized_missing,
            should_stop=True,
            should_rewrite=False,
            should_install=False,
            dependencies_ready=False,
            reason=f"Invalid or unknown dependency policy '{mode}'. Blocking execution under strict fail-closed policy.",
        )

    if not normalized_missing:
        return DependencyDecision(
            mode=resolved_mode,
            missing_modules=[],
            should_stop=False,
            should_rewrite=False,
            should_install=False,
            dependencies_ready=True,
            reason="No missing dependencies detected.",
        )

    if resolved_mode == DependencyMode.STRICT:
        return DependencyDecision(
            mode=resolved_mode,
            missing_modules=normalized_missing,
            should_stop=True,
            should_rewrite=False,
            should_install=False,
            dependencies_ready=False,
            reason="Missing dependencies detected. Strict mode requires stopping and reporting.",
        )

    if resolved_mode == DependencyMode.FALLBACK:
        return DependencyDecision(
            mode=resolved_mode,
            missing_modules=normalized_missing,
            should_stop=False,
            should_rewrite=True,
            should_install=False,
            dependencies_ready=False,
            reason="Missing dependencies detected. Fallback mode allows an explicit rewrite step before execution.",
        )

    if not allow_install:
        return DependencyDecision(
            mode=resolved_mode,
            missing_modules=normalized_missing,
            should_stop=True,
            should_rewrite=False,
            should_install=False,
            dependencies_ready=False,
            reason="Missing dependencies detected, and package installation is disabled by policy.",
        )

    return DependencyDecision(
        mode=resolved_mode,
        missing_modules=normalized_missing,
        should_stop=False,
        should_rewrite=False,
        should_install=True,
        dependencies_ready=False,
        reason="Missing dependencies detected. Install mode allows controlled installation.",
    )
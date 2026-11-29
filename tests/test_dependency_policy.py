from __future__ import annotations

import pytest

from utils.dependency_policy import (
    DependencyDecision,
    DependencyMode,
    decide_dependency_action,
)


class TestDependencyPolicy:
    @pytest.mark.parametrize(
        "mode",
        [DependencyMode.STRICT, DependencyMode.FALLBACK, DependencyMode.INSTALL],
    )
    def test_no_missing_dependencies_and_empty_list_always_ready(
        self, mode: DependencyMode
    ) -> None:
        for empty_arg in ([], ["", "   "]):
            decision = decide_dependency_action(empty_arg, mode=mode)
            assert isinstance(decision, DependencyDecision)
            assert decision.mode == mode
            assert decision.missing_modules == []
            assert decision.should_stop is False
            assert decision.should_rewrite is False
            assert decision.should_install is False
            assert decision.dependencies_ready is True

    def test_strict_mode_blocks_on_missing_dependencies(self) -> None:
        decision = decide_dependency_action(["requests", "yaml"], mode=DependencyMode.STRICT)
        assert decision.mode == DependencyMode.STRICT
        assert decision.missing_modules == ["requests", "yaml"]
        assert decision.should_stop is True
        assert decision.should_rewrite is False
        assert decision.should_install is False
        assert decision.dependencies_ready is False
        assert "strict" in decision.reason.lower()

    def test_fallback_mode_requests_rewrite_and_marks_not_ready(self) -> None:
        decision = decide_dependency_action(["cv2"], mode=DependencyMode.FALLBACK)
        assert decision.mode == DependencyMode.FALLBACK
        assert decision.missing_modules == ["cv2"]
        assert decision.should_stop is False
        assert decision.should_rewrite is True
        assert decision.should_install is False
        assert decision.dependencies_ready is False
        assert decision.to_dict()["mode"] == "fallback"

    def test_install_mode_with_installation_disabled_fails_closed(self) -> None:
        decision = decide_dependency_action(["numpy"], mode=DependencyMode.INSTALL)
        assert decision.mode == DependencyMode.INSTALL
        assert decision.should_install is False
        assert decision.should_stop is True
        assert decision.should_rewrite is False
        assert decision.dependencies_ready is False
        assert "disabled" in decision.reason.lower()

    def test_install_mode_when_explicitly_permitted(self) -> None:
        decision = decide_dependency_action(
            ["numpy", "numpy", " pandas "],
            mode=DependencyMode.INSTALL,
            allow_install=True,
        )
        assert decision.mode == DependencyMode.INSTALL
        assert decision.missing_modules == ["numpy", "pandas"]
        assert decision.should_install is True
        assert decision.should_stop is False
        assert decision.should_rewrite is False
        assert decision.dependencies_ready is False

    @pytest.mark.parametrize(
        "invalid_mode",
        ["unknown", "auto", "bypass", "", None, 123],
    )
    def test_invalid_or_unknown_policy_fails_closed(self, invalid_mode: object) -> None:
        decision = decide_dependency_action(["requests"], mode=invalid_mode)  # type: ignore[arg-type]
        assert decision.mode == DependencyMode.STRICT
        assert decision.should_stop is True
        assert decision.should_install is False
        assert decision.should_rewrite is False
        assert decision.dependencies_ready is False
        assert "invalid" in decision.reason.lower()

        empty_invalid = decide_dependency_action([], mode=invalid_mode)  # type: ignore[arg-type]
        assert empty_invalid.should_stop is True
        assert empty_invalid.should_install is False
        assert empty_invalid.dependencies_ready is False

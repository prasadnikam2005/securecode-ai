from __future__ import annotations

from streamlit.testing.v1 import AppTest


class TestStreamlitAppSmoke:
    def test_app_boots_cleanly_with_no_initial_report_or_errors(self) -> None:
        at = AppTest.from_file("app.py").run()
        assert not at.exception
        assert not at.error
        assert not at.success
        assert "last_report" not in at.session_state
        assert len(at.sidebar.radio) == 1
        assert len(at.sidebar.selectbox) == 1
        assert len(at.button) == 1

    def test_empty_submissions_across_modes_do_not_crash(self) -> None:
        at = AppTest.from_file("app.py").run()

        # Text Prompt empty submit
        at.button[0].click().run()
        assert not at.exception
        assert any("please enter a prompt" in w.value.lower() for w in at.warning)

        # Paste Code empty submit
        at.sidebar.radio[0].set_value("Paste Code").run()
        at.button[0].click().run()
        assert not at.exception
        assert any("please paste some code" in w.value.lower() for w in at.warning)

        # Image Upload empty submit
        at.sidebar.radio[0].set_value("Image Upload").run()
        at.button[0].click().run()
        assert not at.exception
        assert any("please upload an image" in w.value.lower() for w in at.warning)

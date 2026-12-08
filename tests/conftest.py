import importlib.util
import pytest


@pytest.fixture(autouse=True)
def isolated_runtime_home(tmp_path, monkeypatch):
    """No regression test may create state in the signed-in user's installation."""
    monkeypatch.setenv("ZRA_HOME", str(tmp_path / "runtime-home"))


def pytest_collection_modifyitems(items):
    if importlib.util.find_spec("gradio") is None:
        legacy = {
            "test_workspace_routes_and_interrupted_turn_recover_without_model",
            "test_ui_has_no_path_selection_and_keeps_readable_style",
        }
        for item in items:
            if item.name in legacy:
                item.add_marker(
                    pytest.mark.skip(
                        reason="旧 Gradio 调试页面；插件发行环境明确不安装 Gradio，新接口另有测试"
                    )
                )

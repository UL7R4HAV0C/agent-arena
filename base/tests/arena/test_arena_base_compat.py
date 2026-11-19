import subprocess
import sys

import pytest

from agentbase.arena import _base_compat


def test_symbols_resolve_to_the_real_base_objects():
    from agentbase.config import settings
    from agentbase.db.models import Base
    from agentbase.llm.factory import get_llm
    from agentbase.tools.registry import register_tool

    assert _base_compat.Base is Base
    assert _base_compat.settings is settings
    assert _base_compat.get_llm is get_llm
    assert _base_compat.register_tool is register_tool


def test_unknown_attribute_raises():
    with pytest.raises(AttributeError):
        _base_compat.does_not_exist  # noqa: B018


def test_import_is_lazy_and_does_not_load_llm_stack():
    code = (
        "import sys; import agentbase.arena._base_compat; "
        "assert 'langchain_google_genai' not in sys.modules; assert 'mlflow' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True)

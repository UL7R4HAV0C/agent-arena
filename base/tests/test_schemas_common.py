import pytest
from pydantic import ValidationError

from agentbase.schemas.common import DisclaimerMixin


class ExampleField(DisclaimerMixin):
    value: str


def test_disclaimer_mixin_accepts_valid_confidence():
    field = ExampleField(value="36-50", confidence="medium", confidence_note="Inferred from vocabulary only.")

    assert field.confidence == "medium"


def test_disclaimer_mixin_rejects_invalid_confidence():
    with pytest.raises(ValidationError):
        ExampleField(value="36-50", confidence="super-sure", confidence_note="...")


def test_disclaimer_mixin_requires_note():
    with pytest.raises(ValidationError):
        ExampleField(value="36-50", confidence="high")

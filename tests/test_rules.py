import pytest
from router.rules import evaluate


def test_rejects_unknown_disruption_type():
    with pytest.raises(ValueError):
        evaluate({"disruption_type": "banana", "cause": "weather"})


def test_rejects_unknown_cause():
    with pytest.raises(ValueError):
        evaluate({"disruption_type": "delay", "cause": "banana"})


def test_valid_input_returns_expected_shape():
    result = evaluate({"disruption_type": "delay", "cause": "weather"})
    assert result["eligible"] is False
    assert result["entitlements"] == []
    assert result["exemptions_applied"] == []
    assert result["warnings"] == []
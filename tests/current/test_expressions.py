import numpy as np
import pandas as pd
import pytest
from app.analysis.expressions import evaluate_formula, FormulaError


def test_restricted_formula_calculates_column_expression():
    frame = pd.DataFrame({"Amount": [10, 20], "Profit": [2, 5]})
    result = evaluate_formula("Profit / Amount * 100", frame)
    assert np.allclose(result.to_numpy(), [20, 25])


def test_restricted_formula_rejects_attribute_access():
    frame = pd.DataFrame({"Amount": [10]})
    with pytest.raises(FormulaError):
        evaluate_formula("Amount.__class__", frame)


def test_restricted_formula_rejects_unknown_column():
    with pytest.raises(FormulaError):
        evaluate_formula("Unknown + 1", pd.DataFrame({"Amount": [1]}))


def test_restricted_formula_rejects_unsafe_function():
    with pytest.raises(FormulaError):
        evaluate_formula("__import__('os')", pd.DataFrame({"Amount": [1]}))


def test_formula_rejects_unbounded_exponentiation():
    with pytest.raises(FormulaError, match="Exponentiation"):
        evaluate_formula("Amount ** 1000", pd.DataFrame({"Amount": [2]}))


def test_formula_rejects_oversized_expression():
    with pytest.raises(FormulaError, match="too long"):
        evaluate_formula("Amount + 1" * 60, pd.DataFrame({"Amount": [2]}))

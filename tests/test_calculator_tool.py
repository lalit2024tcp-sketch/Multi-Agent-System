import pytest

from app.schemas.calculator import CalculatorInput
from app.schemas.tool_response import ToolResponseStatus
from app.services.calculator import CalculatorInputError, calculate
from app.tools.calculator import calculator


@pytest.mark.parametrize("expression,expected", [
    ("1+2*3", "7"), ("(1+2)*3", "9"), ("-4 + +2", "-2"),
    ("1.25 + 0.75", "2"), ("1/3", "1/3"), ("2**3", "8"),
    ("-2**2", "-4"), ("5%2", "1"), ("2**-2", "1/4"),
])
def test_calculate_exact_basic_arithmetic(expression, expected):
    assert calculate(expression) == expected


@pytest.mark.parametrize("expression", [
    "", " ", "1/0", "1%0", "2**11", "2**-11", "2**2.5", "0**-1",
    "x+1", "a=1", "abs(-1)", "__import__('os')", "(1).__class__",
    "[1,2]", "{1:2}", "1<2", "True", "1&2", "1//2", "'text'",
])
def test_invalid_or_unsupported_expressions_are_rejected(expression):
    with pytest.raises(CalculatorInputError):
        calculate(expression)


def test_input_boundaries_and_ast_node_limit():
    assert CalculatorInput(expression="1" * 256)
    with pytest.raises(ValueError):
        CalculatorInput(expression="1" * 257)
    with pytest.raises(CalculatorInputError, match="complex"):
        calculate("+".join(["1"] * 26))


def test_structured_success_and_validation_errors():
    success = calculator("0.1 + 0.2")
    assert success.status is ToolResponseStatus.SUCCESS
    assert success.data["result"] == "3/10"
    for expression in ("1/0", "!!!", "__import__('os')"):
        response = calculator(expression)
        assert response.status is ToolResponseStatus.VALIDATION_ERROR
        assert response.error.code == "validation_error"


def test_non_finite_literals_and_result_are_rejected():
    for expression in ("1e999", "1e999 + 1"):
        with pytest.raises(CalculatorInputError):
            calculate(expression)


def test_tool_accepts_no_caller_identity_attributes():
    with pytest.raises(TypeError):
        calculator("1+1", role="SYSTEM_ADMIN")

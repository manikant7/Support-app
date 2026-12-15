"""Field types shared by request schemas."""

from typing import Annotated

from pydantic import AfterValidator, StringConstraints


def _no_null_characters(value: str) -> str:
    if "\x00" in value:
        raise ValueError("must not contain null characters")  # PostgreSQL cannot store them.
    return value


Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_no_null_characters),
]
SearchText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=200),
    AfterValidator(_no_null_characters),
]
ShortText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=200),
    AfterValidator(_no_null_characters),
]
LongText = Annotated[str, StringConstraints(max_length=50_000), AfterValidator(_no_null_characters)]
RequiredLongText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=50_000),
    AfterValidator(_no_null_characters),
]

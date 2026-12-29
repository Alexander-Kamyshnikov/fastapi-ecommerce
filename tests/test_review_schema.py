"""Проверяем данные нового отзыва без HTTP-запросов и базы данных."""

import pytest
from pydantic import ValidationError

from app.schemas import ReviewCreate


@pytest.mark.parametrize("grade", [1, 2, 3, 4, 5])
def test_review_accepts_valid_grade(grade: int) -> None:
    # Создаём отзыв с очередной допустимой оценкой.
    review = ReviewCreate(product_id=1, grade=grade)

    # Схема должна сохранить оценку без изменений.
    assert review.grade == grade


@pytest.mark.parametrize(
    ("grade", "error_type"),
    [(0, "greater_than_equal"), (6, "less_than_equal")],
)
def test_review_rejects_invalid_grade(grade: int, error_type: str) -> None:
    # Если модель примет оценку, pytest сообщит, что исключения не было.
    with pytest.raises(ValidationError) as exc_info:
        ReviewCreate(product_id=1, grade=grade)

    # Проверяем поле и причину ошибки, чтобы тест не прошёл из-за другой ошибки.
    errors = exc_info.value.errors()
    assert len(errors) == 1
    assert errors[0]["loc"] == ("grade",)
    assert errors[0]["type"] == error_type


def test_review_allows_missing_comment() -> None:
    review = ReviewCreate(product_id=1, grade=5)
    assert review.comment is None


def test_review_accepts_500_character_comment() -> None:
    comment = "я" * 500
    review = ReviewCreate(product_id=1, grade=5, comment=comment)
    assert review.comment == comment


def test_review_rejects_501_character_comment() -> None:
    with pytest.raises(ValidationError) as exc_info:
        ReviewCreate(product_id=1, grade=5, comment="я" * 501)

    errors = exc_info.value.errors()
    assert len(errors) == 1
    assert errors[0]["loc"] == ("comment",)
    assert errors[0]["type"] == "string_too_long"

"""Отзывы и рейтинг товаров. Фикстуры db и client берём из tests/conftest.py."""

from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.main import app
from app.models.categories import Category
from app.models.products import Product
from app.models.reviews import Review
from app.models.users import User

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def shop(db: AsyncSession) -> dict[str, User]:
    # Все записи, включая администратора, живут только в тестовой БД.
    users = {
        key: User(id=i, email=f"{key}@example.com", role=role, hashed_password="test")
        for i, (key, role) in enumerate(
            [("seller", "seller"), ("author", "buyer"), ("other", "buyer"), ("admin", "admin")], 1
        )
    }
    db.add_all([*users.values(), Category(id=1, name="Книги")])
    await db.flush()
    for pk in (1, 2, 3):
        db.add(
            Product(
                id=pk,
                name=f"Книга {pk}",
                price=Decimal("100.00"),
                stock=1,
                seller_id=users["seller"].id,
                category_id=1,
                is_active=pk != 3,
            )
        )
    await db.commit()
    return users


def as_user(monkeypatch: pytest.MonkeyPatch, user: User) -> None:
    # Подменяем текущего пользователя, сохраняя проверку прав в приложении.
    async def current_user() -> User:
        return user

    monkeypatch.setitem(app.dependency_overrides, get_current_user, current_user)


async def rating(db: AsyncSession, pk: int = 1) -> float:
    # Читаем значение из таблицы товаров после выполнения запроса.
    value = await db.scalar(select(Product.rating).where(Product.id == pk))
    assert value is not None
    return float(value)


@pytest_asyncio.fixture
async def reviews(db: AsyncSession, shop: dict[str, User]) -> None:
    # У первого товара оценка 4 и скрытая 1. У второго товара оценка 2.
    db.add_all(
        [
            Review(id=1, product_id=1, user_id=shop["author"].id, grade=4, comment="Хорошо"),
            Review(id=2, product_id=1, user_id=shop["other"].id, grade=1, is_active=False),
            Review(id=3, product_id=2, user_id=shop["author"].id, grade=2),
        ]
    )
    for pk, score in [(1, 4.0), (2, 2.0)]:
        product = await db.get(Product, pk)
        assert product is not None
        product.rating = score
    await db.commit()


# ЧТЕНИЕ
async def test_empty_reviews(client: AsyncClient) -> None:
    response = await client.get("/reviews")
    assert response.status_code == 200, response.text
    assert response.json() == []


@pytest.mark.usefixtures("reviews")
@pytest.mark.parametrize(
    "path,ids", [("/reviews", [1, 3]), ("/products/1/reviews", [1]), ("/products/2/reviews", [3])]
)
async def test_only_active_reviews(client: AsyncClient, path: str, ids: list[int]) -> None:
    response = await client.get(path)
    assert response.status_code == 200, response.text
    assert sorted(row["id"] for row in response.json()) == ids
    assert all(row["is_active"] for row in response.json())


@pytest.mark.usefixtures("shop")
async def test_product_without_reviews(client: AsyncClient) -> None:
    response = await client.get("/products/1/reviews")
    assert response.status_code == 200, response.text
    assert response.json() == []


@pytest.mark.parametrize("pk", [3, 999], ids=["inactive", "missing"])
@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_unavailable_product(
    client: AsyncClient,
    db: AsyncSession,
    shop: dict[str, User],
    monkeypatch: pytest.MonkeyPatch,
    pk: int,
    method: str,
) -> None:
    if method == "POST":
        as_user(monkeypatch, shop["author"])
        response = await client.post("/reviews", json={"product_id": pk, "grade": 5})
    else:
        response = await client.get(f"/products/{pk}/reviews")
    assert response.status_code == 404, response.text
    assert await db.scalar(select(Review.id)) is None


# СОЗДАНИЕ И ПЕРЕСЧЁТ РЕЙТИНГА
async def test_first_review(
    client: AsyncClient, db: AsyncSession, shop: dict[str, User], monkeypatch: pytest.MonkeyPatch
) -> None:
    as_user(monkeypatch, shop["author"])
    response = await client.post(
        "/reviews", json={"product_id": 1, "grade": 5, "comment": "Отлично"}
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["user_id"] == shop["author"].id
    assert data["product_id"] == 1
    assert data["grade"] == 5
    assert data["comment"] == "Отлично"
    assert data["is_active"] is True
    saved = await db.get(Review, data["id"], populate_existing=True)
    assert saved is not None
    assert saved.user_id == shop["author"].id
    assert saved.grade == 5
    assert await rating(db) == 5.0


@pytest.mark.usefixtures("reviews")
async def test_rating_after_add_and_delete(
    client: AsyncClient, db: AsyncSession, shop: dict[str, User], monkeypatch: pytest.MonkeyPatch
) -> None:
    as_user(monkeypatch, shop["other"])
    response = await client.post("/reviews", json={"product_id": 1, "grade": 5})
    assert response.status_code == 201, response.text
    # Среднее двух активных оценок (4 + 5) / 2. Скрытая единица не участвует.
    assert await rating(db) == pytest.approx(4.5)
    assert await rating(db, 2) == 2.0
    detail = await client.get("/products/1")
    assert detail.status_code == 200, detail.text
    assert detail.json()["rating"] == pytest.approx(4.5)
    deleted = await client.delete(f"/reviews/{response.json()['id']}")
    assert deleted.status_code == 204, deleted.text
    assert await rating(db) == 4.0
    assert await rating(db, 2) == 2.0


@pytest.mark.parametrize(
    "field,value",
    [("grade", 0), ("grade", 6), ("comment", "я" * 501)],
    ids=["low", "high", "long_comment"],
)
async def test_invalid_review(
    client: AsyncClient,
    db: AsyncSession,
    shop: dict[str, User],
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    value: int | str,
) -> None:
    as_user(monkeypatch, shop["author"])
    payload = {"product_id": 1, "grade": 5, field: value}
    response = await client.post("/reviews", json=payload)
    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == ["body", field]
    assert await db.scalar(select(Review.id)) is None
    assert await rating(db) == 0.0


@pytest.mark.parametrize("actor,status", [(None, 401), ("seller", 403), ("admin", 403)])
async def test_create_denied(
    client: AsyncClient,
    db: AsyncSession,
    shop: dict[str, User],
    monkeypatch: pytest.MonkeyPatch,
    actor: str | None,
    status: int,
) -> None:
    if actor:
        as_user(monkeypatch, shop[actor])
    response = await client.post("/reviews", json={"product_id": 1, "grade": 5})
    assert response.status_code == status, response.text
    assert await db.scalar(select(Review.id)) is None
    assert await rating(db) == 0.0


# УДАЛЕНИЕ И ПРАВА ДОСТУПА
@pytest.mark.usefixtures("reviews")
@pytest.mark.parametrize("actor", ["author", "admin"])
async def test_delete_last_active_review(
    client: AsyncClient,
    db: AsyncSession,
    shop: dict[str, User],
    monkeypatch: pytest.MonkeyPatch,
    actor: str,
) -> None:
    as_user(monkeypatch, shop[actor])
    response = await client.delete("/reviews/1")
    assert response.status_code == 204, response.text
    assert response.content == b""
    assert await db.scalar(select(Review.is_active).where(Review.id == 1)) is False
    assert await rating(db) == 0.0
    assert await rating(db, 2) == 2.0
    listing = await client.get("/products/1/reviews")
    assert listing.status_code == 200, listing.text
    assert listing.json() == []
    assert (await client.delete("/reviews/1")).status_code == 404


@pytest.mark.usefixtures("reviews")
@pytest.mark.parametrize("actor,status", [(None, 401), ("other", 403), ("seller", 403)])
async def test_delete_denied(
    client: AsyncClient,
    db: AsyncSession,
    shop: dict[str, User],
    monkeypatch: pytest.MonkeyPatch,
    actor: str | None,
    status: int,
) -> None:
    if actor:
        as_user(monkeypatch, shop[actor])
    response = await client.delete("/reviews/1")
    assert response.status_code == status, response.text
    assert await db.scalar(select(Review.is_active).where(Review.id == 1)) is True
    assert await rating(db) == 4.0


@pytest.mark.usefixtures("reviews")
@pytest.mark.parametrize("pk", [2, 999], ids=["inactive", "missing"])
async def test_review_not_found(
    client: AsyncClient,
    db: AsyncSession,
    shop: dict[str, User],
    monkeypatch: pytest.MonkeyPatch,
    pk: int,
) -> None:
    as_user(monkeypatch, shop["admin"])
    response = await client.delete(f"/reviews/{pk}")
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Review not found"
    assert await rating(db) == 4.0

"""Тесты каталога товаров. Фикстуры client и db находятся в tests/conftest.py."""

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
from app.models.users import User

pytestmark = pytest.mark.asyncio
URL = "/products/"
DATA = {"name": "Учебник", "price": "249.99", "stock": 0, "category_id": 1}


def as_user(monkeypatch: pytest.MonkeyPatch, user: User) -> None:
    # Подменяем только личность. Роль и права на товар проверяет приложение.
    async def current_user() -> User:
        return user

    monkeypatch.setitem(app.dependency_overrides, get_current_user, current_user)


@pytest_asyncio.fixture
async def catalog(db: AsyncSession) -> User:
    """Два активных товара из разных категорий и один скрытый."""
    seller = User(id=7, email="seller@example.com", role="seller", hashed_password="test")
    db.add_all(
        [
            seller,
            Category(id=1, name="Книги"),
            Category(id=2, name="Игры"),
            Category(id=3, name="Архив", is_active=False),
        ]
    )
    await db.flush()
    for pk, name, category, active in [
        (1, "Роман", 1, True),
        (2, "Шахматы", 2, True),
        (3, "Атлас", 1, False),
    ]:
        db.add(
            Product(
                id=pk,
                name=name,
                category_id=category,
                seller_id=seller.id,
                price=Decimal("100.00"),
                stock=5,
                is_active=active,
            )
        )
    await db.commit()
    return seller


@pytest.fixture
def owner(client: AsyncClient, catalog: User, monkeypatch: pytest.MonkeyPatch) -> AsyncClient:
    as_user(monkeypatch, catalog)
    return client


# ЧТЕНИЕ БЕЗ АВТОРИЗАЦИИ
async def test_empty_products(client: AsyncClient) -> None:
    response = await client.get(URL)
    assert response.status_code == 200, response.text
    assert response.json() == []


@pytest.mark.usefixtures("catalog")
@pytest.mark.parametrize("suffix, ids", [("", [1, 2]), ("category/1", [1]), ("category/2", [2])])
async def test_product_list(client: AsyncClient, suffix: str, ids: list[int]) -> None:
    response = await client.get(URL + suffix)
    assert response.status_code == 200, response.text
    assert sorted(item["id"] for item in response.json()) == ids


async def test_product_details(client: AsyncClient, catalog: User) -> None:
    response = await client.get(URL + "1")
    assert response.status_code == 200, response.text
    item = response.json()
    assert item["id"] == 1
    assert item["name"] == "Роман"
    assert item["seller_id"] == catalog.id
    assert item["category_id"] == 1
    assert Decimal(str(item["price"])) == Decimal("100.00")


# СОЗДАНИЕ, ИЗМЕНЕНИЕ И УДАЛЕНИЕ
async def test_create_product(owner: AsyncClient, db: AsyncSession, catalog: User) -> None:
    response = await owner.post(URL, json=DATA)
    assert response.status_code == 201, response.text
    item = response.json()
    assert item["seller_id"] == catalog.id
    assert item["is_active"] is True
    assert item["rating"] == 0
    saved = await db.get(Product, item["id"], populate_existing=True)
    assert saved is not None
    assert saved.name == "Учебник"
    assert saved.seller_id == catalog.id
    assert saved.price == Decimal("249.99")
    assert saved.stock == 0
    assert saved.category_id == 1


async def test_update_product(owner: AsyncClient, db: AsyncSession, catalog: User) -> None:
    response = await owner.put(URL + "1", json={**DATA, "category_id": 2})
    assert response.status_code == 200, response.text
    assert response.json()["id"] == 1
    saved = await db.get(Product, 1, populate_existing=True)
    assert saved is not None
    assert (saved.name, saved.price, saved.stock) == ("Учебник", Decimal("249.99"), 0)
    assert saved.category_id == 2
    assert saved.seller_id == catalog.id


async def test_soft_delete(owner: AsyncClient, db: AsyncSession) -> None:
    response = await owner.delete(URL + "1")
    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is False
    # При физическом удалении здесь было бы None.
    assert await db.scalar(select(Product.is_active).where(Product.id == 1)) is False
    assert (await owner.get(URL + "1")).status_code == 404
    listing = await owner.get(URL)
    assert listing.status_code == 200, listing.text
    assert [item["id"] for item in listing.json()] == [2]


# ОШИБКИ ВХОДНЫХ ДАННЫХ
@pytest.mark.parametrize(
    "field,value",
    [
        ("name", "АБ"),
        ("name", "А" * 101),
        ("price", "0"),
        ("price", "-1"),
        ("price", "1.234"),
        ("stock", -1),
        ("description", "А" * 501),
        ("image_url", "x" * 201),
    ],
    ids=[
        "short_name",
        "long_name",
        "zero_price",
        "negative_price",
        "precision",
        "stock",
        "description",
        "image_url",
    ],
)
async def test_invalid_product(owner: AsyncClient, field: str, value: str | int) -> None:
    response = await owner.post(URL, json={**DATA, field: value})
    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == ["body", field]


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
@pytest.mark.parametrize("pk", [3, 999], ids=["inactive", "missing"])
async def test_product_not_found(owner: AsyncClient, method: str, pk: int) -> None:
    response = await owner.request(method, f"{URL}{pk}", json=DATA if method == "PUT" else None)
    assert response.status_code == 404, response.text


@pytest.mark.parametrize("method", ["GET", "POST", "PUT"])
@pytest.mark.parametrize("pk", [3, 999], ids=["inactive", "missing"])
async def test_invalid_category(owner: AsyncClient, method: str, pk: int) -> None:
    if method == "GET":
        response = await owner.get(f"{URL}category/{pk}")
    else:
        path = URL if method == "POST" else URL + "1"
        response = await owner.request(method, path, json={**DATA, "category_id": pk})
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Category not found or inactive"


# ПРАВА ДОСТУПА
@pytest.mark.usefixtures("catalog")
@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
@pytest.mark.parametrize("role,expected", [(None, 401), ("buyer", 403)])
async def test_write_access(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    role: str | None,
    expected: int,
) -> None:
    if role:
        as_user(
            monkeypatch, User(id=8, email="buyer@example.com", role=role, hashed_password="test")
        )
    path = URL if method == "POST" else URL + "1"
    response = await client.request(method, path, json=None if method == "DELETE" else DATA)
    assert response.status_code == expected, response.text


@pytest.mark.usefixtures("catalog")
@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_other_seller_cannot_change_product(
    client: AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    other = User(id=9, email="other@example.com", role="seller", hashed_password="test")
    db.add(other)
    await db.commit()
    as_user(monkeypatch, other)
    response = await client.request(method, URL + "1", json=DATA if method == "PUT" else None)
    assert response.status_code == 403, response.text
    saved = await db.get(Product, 1, populate_existing=True)
    assert saved is not None
    assert saved.is_active is True
    assert saved.name == "Роман"
    assert saved.seller_id == 7
    assert saved.price == Decimal("100.00")
    assert saved.stock == 5

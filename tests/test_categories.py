"""Интеграционные тесты категорий. Фикстуры client и db берём из conftest.py."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.main import app
from app.models.categories import Category
from app.models.users import User

pytestmark = pytest.mark.asyncio
URL = "/categories/"


def set_user(monkeypatch: pytest.MonkeyPatch, role: str) -> None:
    # Подменяем пользователя на один тест. Проверка роли is_admin остаётся настоящей.
    async def current_user() -> User:
        return User(id=1, email="user@example.com", hashed_password="test", role=role)

    monkeypatch.setitem(app.dependency_overrides, get_current_user, current_user)


@pytest.fixture
def admin_client(client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> AsyncClient:
    set_user(monkeypatch, "admin")
    return client


# ЧТЕНИЕ
async def test_empty_categories(client: AsyncClient) -> None:
    response = await client.get(URL)
    assert response.status_code == 200, response.text
    assert response.json() == []


async def test_only_active_categories(client: AsyncClient, db: AsyncSession) -> None:
    db.add_all([Category(id=1, name="Книги"), Category(id=2, name="Архив", is_active=False)])
    await db.commit()

    response = await client.get(URL)
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()] == [1]


# СОЗДАНИЕ И ВАЛИДАЦИЯ
@pytest.mark.parametrize("name", ["Дом", "Я" * 50], ids=["min_length", "max_length"])
async def test_create_category(admin_client: AsyncClient, db: AsyncSession, name: str) -> None:
    response = await admin_client.post(URL, json={"name": name})
    assert response.status_code == 201, response.text
    data = response.json()
    assert isinstance(data["id"], int)
    assert data == {"id": data["id"], "name": name, "parent_id": None, "is_active": True}

    # Проверяем сохранённое значение отдельным запросом к таблице.
    assert await db.scalar(select(Category.name).where(Category.id == data["id"])) == name


@pytest.mark.parametrize(
    "payload", [{}, {"name": "АБ"}, {"name": "А" * 51}], ids=["missing", "too_short", "too_long"]
)
async def test_invalid_name(
    admin_client: AsyncClient, db: AsyncSession, payload: dict[str, str]
) -> None:
    response = await admin_client.post(URL, json=payload)
    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == ["body", "name"]
    assert await db.scalar(select(Category.id)) is None


async def test_create_child_category(admin_client: AsyncClient, db: AsyncSession) -> None:
    db.add(Category(id=1, name="Книги"))
    await db.commit()

    response = await admin_client.post(URL, json={"name": "Фантастика", "parent_id": 1})
    assert response.status_code == 201, response.text
    assert response.json()["parent_id"] == 1
    assert await db.scalar(select(Category.parent_id).where(Category.name == "Фантастика")) == 1


@pytest.mark.parametrize("method", ["POST", "PUT"])
@pytest.mark.parametrize("parent_id", [2, 999], ids=["inactive", "missing"])
async def test_invalid_parent(
    admin_client: AsyncClient, db: AsyncSession, method: str, parent_id: int
) -> None:
    db.add_all([Category(id=1, name="Книги"), Category(id=2, name="Архив", is_active=False)])
    await db.commit()

    path = URL if method == "POST" else f"{URL}1"
    response = await admin_client.request(
        method, path, json={"name": "Романы", "parent_id": parent_id}
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Parent category not found"
    # Ошибка не должна изменить исходную категорию или добавить новую.
    rows = await db.execute(select(Category.name, Category.parent_id).order_by(Category.id))
    assert rows.all() == [("Книги", None), ("Архив", None)]


# ОБНОВЛЕНИЕ И ЛОГИЧЕСКОЕ УДАЛЕНИЕ
async def test_update_category(admin_client: AsyncClient, db: AsyncSession) -> None:
    db.add(Category(id=1, name="Книги"))
    await db.commit()

    response = await admin_client.put(f"{URL}1", json={"name": "Учебники"})
    assert response.status_code == 200, response.text
    assert response.json()["id"] == 1
    assert response.json()["name"] == "Учебники"
    assert await db.scalar(select(Category.name).where(Category.id == 1)) == "Учебники"


async def test_soft_delete_category(admin_client: AsyncClient, db: AsyncSession) -> None:
    db.add(Category(id=1, name="Книги"))
    await db.commit()

    response = await admin_client.delete(f"{URL}1")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "success"
    # При физическом удалении запрос вернул бы None.
    assert await db.scalar(select(Category.is_active).where(Category.id == 1)) is False

    listing = await admin_client.get(URL)
    assert listing.status_code == 200, listing.text
    assert listing.json() == []


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
@pytest.mark.parametrize("category_id", [1, 999], ids=["inactive", "missing"])
async def test_category_not_found(
    admin_client: AsyncClient, db: AsyncSession, method: str, category_id: int
) -> None:
    db.add(Category(id=1, name="Архив", is_active=False))
    await db.commit()

    payload = {"name": "Книги"} if method == "PUT" else None
    response = await admin_client.request(method, f"{URL}{category_id}", json=payload)
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Category not found"


# ПРАВА ДОСТУПА
@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
@pytest.mark.parametrize("role, expected", [(None, 401), ("buyer", 403), ("seller", 403)])
async def test_category_write_access(
    client: AsyncClient,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    role: str | None,
    expected: int,
) -> None:
    db.add(Category(id=1, name="Книги"))
    await db.commit()
    if role is not None:
        set_user(monkeypatch, role)

    path = URL if method == "POST" else f"{URL}1"
    payload = {"name": "Учебники"} if method != "DELETE" else None
    response = await client.request(method, path, json=payload)
    assert response.status_code == expected, response.text

    # После отказа в доступе содержимое таблицы должно остаться прежним.
    rows = await db.execute(select(Category.name, Category.is_active))
    assert rows.all() == [("Книги", True)]


# ============================================================
# ОБНОВЛЕНИЕ КАТЕГОРИИ С НАЗНАЧЕНИЕМ АКТИВНОГО РОДИТЕЛЯ
# ============================================================


async def test_update_category_with_valid_parent(
    admin_client: AsyncClient,
    db: AsyncSession,
) -> None:

    # Создаём две независимые категории
    db.add_all(
        [
            Category(id=1, name="Электроника"),
            Category(id=2, name="Смартфоны"),
        ]
    )

    await db.commit()

    # Назначаем категорию "Электроника" родительской
    response = await admin_client.put(
        "/categories/2",
        json={
            "name": "Смартфоны",
            "parent_id": 1,
        },
    )

    # Проверяем HTTP-ответ
    assert response.status_code == 200, response.text

    # Проверяем возвращённые данные
    assert response.json()["id"] == 2
    assert response.json()["name"] == "Смартфоны"
    assert response.json()["parent_id"] == 1

    # Проверяем фактические изменения в БД
    parent_id = await db.scalar(select(Category.parent_id).where(Category.id == 2))

    assert parent_id == 1

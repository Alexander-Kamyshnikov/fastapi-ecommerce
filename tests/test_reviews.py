from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.database import Base
from app.db_depends import get_async_db
from app.models import Category, Product, Review, User
from app.routers.reviews import review_router


# ============================================================
# ФИКСТУРА СОЗДАНИЯ ТЕСТОВОЙ БАЗЫ ДАННЫХ
# ============================================================

@pytest_asyncio.fixture
async def db() -> AsyncIterator[AsyncSession]:

    # Создаём временную базу SQLite в оперативной памяти
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    try:
        # Создаём все таблицы на основании ORM-моделей
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        # Создаём асинхронную сессию
        async with AsyncSession(engine) as session:

            # Передаём сессию тестовой функции
            yield session

    finally:
        # Освобождаем ресурсы после завершения теста
        await engine.dispose()


# ============================================================
# ФИКСТУРА СОЗДАНИЯ ТЕСТОВОГО HTTP-КЛИЕНТА
# ============================================================

@pytest_asyncio.fixture
async def client(db: AsyncSession) -> AsyncIterator[AsyncClient]:

    # Создаём отдельное тестовое приложение FastAPI
    app = FastAPI()

    # Подключаем настоящий роутер отзывов
    app.include_router(review_router)

    # Создаём функцию для получения тестовой сессии
    async def override_db() -> AsyncSession:
        return db

    # Подменяем подключение к рабочей БД тестовой сессией
    app.dependency_overrides[get_async_db] = override_db

    # Создаём асинхронный HTTP-клиент
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test"
    ) as ac:

        # Передаём клиент тестовой функции
        yield ac


# ============================================================
# ТЕСТ №1. ПОЛУЧЕНИЕ ОТЗЫВОВ ИЗ ПУСТОЙ БАЗЫ ДАННЫХ
# ============================================================

@pytest.mark.asyncio
async def test_empty_reviews(client: AsyncClient) -> None:

    # Отправляем GET-запрос
    response = await client.get("/reviews")

    # Проверяем HTTP-статус ответа
    assert response.status_code == 200, response.text

    # Проверяем, что вернулся пустой список
    assert response.json() == []


# ============================================================
# ТЕСТ №2. ПОЛУЧЕНИЕ ТОЛЬКО АКТИВНЫХ ОТЗЫВОВ
# ============================================================

@pytest.mark.asyncio
async def test_only_active_reviews(
    client: AsyncClient,
    db: AsyncSession
) -> None:

    # Создаём тестового продавца
    seller = User(
        id=1,
        email="seller@example.com",
        hashed_password="test",
        role="seller"
    )

    # Создаём тестового покупателя
    buyer = User(
        id=2,
        email="buyer@example.com",
        hashed_password="test",
        role="buyer"
    )

    # Создаём категорию товаров
    category = Category(
        id=1,
        name="Книги"
    )

    # Создаём товар
    product = Product(
        id=1,
        name="Python",
        price=Decimal("500"),
        stock=1,
        seller=seller,
        category=category
    )

    # Создаём два отзыва
    db.add_all([
        Review(
            id=1,
            user=buyer,
            product=product,
            grade=5,
            comment="Отлично",
            is_active=True
        ),
        Review(
            id=2,
            user=buyer,
            product=product,
            grade=3,
            comment="Скрыт",
            is_active=False
        ),
    ])

    # Сохраняем изменения в тестовой БД
    await db.commit()

    # Отправляем GET-запрос
    response = await client.get("/reviews")

    # Проверяем HTTP-статус
    assert response.status_code == 200, response.text

    # Проверяем, что вернулся только активный отзыв
    assert [r["id"] for r in response.json()] == [1]
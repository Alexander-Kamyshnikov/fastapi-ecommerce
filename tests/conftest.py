from collections.abc import AsyncIterator

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    create_async_engine,
)

from app.database import Base
from app.db_depends import get_async_db
from app.main import app

# ============================================================
# ФИКСТУРА СОЗДАНИЯ ТЕСТОВОЙ БАЗЫ ДАННЫХ
# ============================================================


@pytest_asyncio.fixture
async def db() -> AsyncIterator[AsyncSession]:

    # Создаём временную SQLite БД в оперативной памяти
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    try:
        # Создаём таблицы на основании ORM-моделей
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        # Создаём асинхронную сессию
        async with AsyncSession(engine, expire_on_commit=False) as session:
            # Передаём сессию тесту
            yield session

    finally:
        # Освобождаем ресурсы
        await engine.dispose()


# ============================================================
# ФИКСТУРА СОЗДАНИЯ ТЕСТОВОГО HTTP-КЛИЕНТА
# ============================================================


@pytest_asyncio.fixture
async def client(db: AsyncSession) -> AsyncIterator[AsyncClient]:

    # Подменяем зависимость подключения к БД
    async def override_db() -> AsyncSession:
        return db

    # Сохраняем существующие подмены зависимостей
    original_overrides = app.dependency_overrides.copy()

    app.dependency_overrides[get_async_db] = override_db

    try:
        # Создаём асинхронный HTTP-клиент
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # Передаём клиент тесту
            yield ac

    finally:
        # Восстанавливаем зависимости приложения
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)

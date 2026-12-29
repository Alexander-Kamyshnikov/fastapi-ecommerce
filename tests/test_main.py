import pytest
from httpx import AsyncClient

# ============================================================
# ТЕСТ №1. ПРОВЕРКА КОРНЕВОГО ЭНДПОИНТА
# ============================================================


@pytest.mark.asyncio
async def test_root(client: AsyncClient) -> None:

    response = await client.get("/")

    assert response.status_code == 200, response.text

    assert response.json() == {"message": "Добро пожаловать в API интернет-магазина!"}


# ============================================================
# ТЕСТ №2. НЕСУЩЕСТВУЮЩИЙ ЭНДПОИНТ
# ============================================================


@pytest.mark.asyncio
async def test_nonexistent_endpoint(client: AsyncClient) -> None:

    response = await client.get("/nonexistent_endpoint")

    assert response.status_code == 404, response.text


# ============================================================
# ТЕСТ №3. НЕДОПУСТИМЫЙ HTTP-МЕТОД
# ============================================================


@pytest.mark.asyncio
async def test_root_method_not_allowed(client: AsyncClient) -> None:

    response = await client.post("/")

    assert response.status_code == 405, response.text

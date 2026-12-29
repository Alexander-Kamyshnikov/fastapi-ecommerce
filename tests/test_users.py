"""Регистрация, вход, JWT и доступ к защищённому маршруту. Используем tests/conftest.py."""

import jwt
import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import verify_password
from app.config import ALGORITHM, SECRET_KEY
from app.models.users import User

pytestmark = pytest.mark.asyncio

EMAIL = "reader@example.com"
PASSWORD = "ExamplePass123"
ACCOUNT = {"email": EMAIL, "password": PASSWORD}
FORM = {"username": EMAIL, "password": PASSWORD}


# РЕГИСТРАЦИЯ
@pytest.mark.parametrize("role", [None, "buyer", "seller"], ids=["default", "buyer", "seller"])
async def test_register(client: AsyncClient, db: AsyncSession, role: str | None) -> None:
    payload = ACCOUNT.copy()
    if role is not None:
        payload["role"] = role

    response = await client.post("/users/", json=payload)
    assert response.status_code == 201, response.text
    user = await db.scalar(select(User).where(User.email == EMAIL))
    assert user is not None
    assert user.role == (role or "buyer")
    assert user.is_active is True
    assert user.hashed_password != PASSWORD
    assert verify_password(PASSWORD, user.hashed_password)
    # В ответе нет пароля или его хеша.
    assert response.json() == {"id": user.id, "email": EMAIL, "role": user.role, "is_active": True}


@pytest.mark.parametrize(
    "field, value",
    [("email", "wrong"), ("password", "1234567"), ("role", "manager")],
    ids=["email", "short_password", "unknown_role"],
)
async def test_invalid_registration(
    client: AsyncClient, db: AsyncSession, field: str, value: str
) -> None:
    response = await client.post("/users/", json={**ACCOUNT, field: value})
    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == ["body", field]
    assert await db.scalar(select(User.id)) is None


async def test_public_registration_rejects_admin(client: AsyncClient, db: AsyncSession) -> None:
    # По описанию регистрации доступны только buyer и seller.
    response = await client.post("/users/", json={**ACCOUNT, "role": "admin"})
    assert response.status_code in {403, 422}, response.text
    assert await db.scalar(select(User.id)) is None


@pytest_asyncio.fixture
async def buyer(client: AsyncClient, db: AsyncSession) -> User:
    response = await client.post("/users/", json=ACCOUNT)
    assert response.status_code == 201, response.text
    user = await db.get(User, response.json()["id"])
    assert user is not None
    return user


async def test_duplicate_email(client: AsyncClient, db: AsyncSession, buyer: User) -> None:
    response = await client.post("/users/", json={**ACCOUNT, "email": buyer.email})
    assert response.status_code == 409, response.text
    assert await db.scalar(select(func.count()).select_from(User)) == 1


# ВХОД. OAuth2PasswordRequestForm принимает поля формы через data.
@pytest_asyncio.fixture
async def tokens(client: AsyncClient, buyer: User) -> dict[str, str]:
    response = await client.post("/users/token", data={**FORM, "username": buyer.email})
    assert response.status_code == 200, response.text
    result: dict[str, str] = response.json()
    return result


def check_token(token: str, kind: str, user: User) -> None:
    # Проверяем подпись, срок действия и принадлежность токена пользователю.
    claims = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM], options={"require": ["exp"]})
    assert claims["token_type"] == kind
    assert claims["sub"] == user.email
    assert claims["role"] == user.role
    assert claims["id"] == user.id


async def test_login(tokens: dict[str, str], buyer: User) -> None:
    assert tokens["token_type"] == "bearer"
    check_token(tokens["access_token"], "access", buyer)
    check_token(tokens["refresh_token"], "refresh", buyer)


@pytest.mark.parametrize("case", ["wrong_password", "unknown_email", "inactive"])
async def test_denied_login(client: AsyncClient, db: AsyncSession, buyer: User, case: str) -> None:
    form = FORM.copy()
    if case == "wrong_password":
        form["password"] = "Incorrect123"
    elif case == "unknown_email":
        form["username"] = "other@example.com"
    else:
        buyer.is_active = False
        await db.commit()

    response = await client.post("/users/token", data=form)
    assert response.status_code == 401, response.text
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["detail"] == "Incorrect email or password"


# ОБНОВЛЕНИЕ. Оба маршрута получают refresh_token в JSON.
@pytest.mark.parametrize("kind", ["access", "refresh"])
async def test_renew_token(
    client: AsyncClient, tokens: dict[str, str], buyer: User, kind: str
) -> None:
    response = await client.post(
        f"/users/{kind}-token", json={"refresh_token": tokens["refresh_token"]}
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["token_type"] == "bearer"
    check_token(result[f"{kind}_token"], kind, buyer)


@pytest.mark.parametrize("kind", ["access", "refresh"])
@pytest.mark.parametrize("case", ["wrong_type", "malformed", "inactive"])
async def test_denied_renewal(
    client: AsyncClient, db: AsyncSession, buyer: User, tokens: dict[str, str], kind: str, case: str
) -> None:
    if case == "wrong_type":
        token = tokens["access_token"]
    elif case == "malformed":
        token = "invalid"
    else:
        buyer.is_active = False
        await db.commit()
        token = tokens["refresh_token"]

    response = await client.post(f"/users/{kind}-token", json={"refresh_token": token})
    assert response.status_code == 401, response.text
    assert response.headers["www-authenticate"] == "Bearer"


# ПРОВЕРКА ПРАВ. Используем токены, полученные при входе, без подмены get_current_user.
@pytest.mark.parametrize("key, expected", [("access_token", 403), ("refresh_token", 401)])
async def test_buyer_cannot_create_category(
    client: AsyncClient, tokens: dict[str, str], key: str, expected: int
) -> None:
    response = await client.post(
        "/categories/", json={"name": "Книги"}, headers={"Authorization": f"Bearer {tokens[key]}"}
    )
    assert response.status_code == expected, response.text

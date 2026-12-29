"""Ошибки авторизации и освобождение сессий БД. Используем общий tests/conftest.py."""

from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, Mock

import jwt
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import db_depends
from app.config import ALGORITHM, SECRET_KEY
from app.models.users import User

EMAIL = "reader@example.com"


def make_token(kind: str, *, expired: bool) -> str:
    # Задаём срок действия явно, чтобы тестам не приходилось ждать.
    expires = datetime.now(UTC) + timedelta(minutes=-5 if expired else 5)
    claims = {"sub": EMAIL, "id": 1, "role": "buyer", "token_type": kind, "exp": expires}
    return jwt.encode(claims, SECRET_KEY, algorithm=ALGORITHM)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["malformed", "expired", "missing_user", "inactive_user"])
async def test_rejected_access_token(client: AsyncClient, db: AsyncSession, case: str) -> None:
    # Для просроченного токена пользователь активен, чтобы проверить именно срок действия.
    if case != "missing_user":
        db.add(
            User(
                id=1,
                email=EMAIL,
                hashed_password="test",
                role="buyer",
                is_active=case != "inactive_user",
            )
        )
        await db.commit()

    token = "invalid" if case == "malformed" else make_token("access", expired=case == "expired")
    response = await client.post(
        "/categories/", json={"name": "Книги"}, headers={"Authorization": f"Bearer {token}"}
    )
    # Авторизация прерывается до проверки роли администратора.
    assert response.status_code == 401, response.text
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["detail"] == "Could not validate credentials"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["access", "refresh"])
async def test_expired_refresh_token(client: AsyncClient, db: AsyncSession, kind: str) -> None:
    db.add(User(id=1, email=EMAIL, hashed_password="test", role="buyer", is_active=True))
    await db.commit()
    token = make_token("refresh", expired=True)
    response = await client.post(f"/users/{kind}-token", json={"refresh_token": token})
    assert response.status_code == 401, response.text
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["detail"] == f"Could not validate {kind} token"


# Вызываем зависимости напрямую. Подменяем только фабрики сессий.
@pytest.mark.parametrize("failure", [False, True], ids=["normal", "exception"])
def test_sync_session_cleanup(monkeypatch: pytest.MonkeyPatch, failure: bool) -> None:
    session = Mock(spec=Session)
    factory = Mock(return_value=session)
    monkeypatch.setattr(db_depends, "SessionLocal", factory)
    session_scope = contextmanager(db_depends.get_db)

    if failure:
        with pytest.raises(RuntimeError, match="test failure"), session_scope() as current:
            assert current is session
            raise RuntimeError("test failure")
    else:
        with session_scope() as current:
            assert current is session
            session.close.assert_not_called()

    factory.assert_called_once_with()
    session.close.assert_called_once_with()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [False, True], ids=["normal", "exception"])
async def test_async_session_cleanup(monkeypatch: pytest.MonkeyPatch, failure: bool) -> None:
    session = MagicMock(spec=AsyncSession)
    session.__aenter__.return_value = session
    session.__aexit__.return_value = False
    factory = Mock(return_value=session)
    monkeypatch.setattr(db_depends, "async_session_maker", factory)
    session_scope = asynccontextmanager(db_depends.get_async_db)

    if failure:
        with pytest.raises(RuntimeError, match="test failure"):
            async with session_scope() as current:
                assert current is session
                raise RuntimeError("test failure")
    else:
        async with session_scope() as current:
            assert current is session
            session.__aexit__.assert_not_awaited()

    factory.assert_called_once_with()
    session.__aenter__.assert_awaited_once_with()
    session.__aexit__.assert_awaited_once()
    assert session.__aexit__.await_args.args[0] is (RuntimeError if failure else None)

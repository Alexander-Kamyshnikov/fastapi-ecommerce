
import jwt
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import (
    create_access_token,
    create_refresh_token,
    hash_password,
    verify_password,
)
from app.config import ALGORITHM, SECRET_KEY
from app.db_depends import get_async_db
from app.models.users import User as UserModel
from app.schemas import RefreshTokenRequest, UserCreate
from app.schemas import User as UserSchema

users_router = APIRouter(prefix="/users", tags=["users"])


@users_router.post("/", response_model=UserSchema, status_code=status.HTTP_201_CREATED)
async def create_user(user: UserCreate, db: AsyncSession = Depends(get_async_db)) -> UserModel:
    """
    Регистрирует нового пользователя с ролью 'buyer' или 'seller'.
    """
    # Проверка уникальности email
    result = await db.scalars(select(UserModel).where(UserModel.email == user.email))
    if result.first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    # Создание объекта пользователя с хешированным паролем
    db_user = UserModel(
        email=user.email, hashed_password=hash_password(user.password), role=user.role
    )

    # Добавление в сессию и сохранение в базе
    db.add(db_user)
    await db.commit()
    return db_user


@users_router.post("/token", response_model=dict[str, str])  # New
async def login(
    form_data: OAuth2PasswordRequestForm = Depends(), db: AsyncSession = Depends(get_async_db)
) -> dict[str, str]:
    """
    Аутентифицирует пользователя и возвращает access_token и refresh_token.
    """
    result = await db.scalars(
        select(UserModel).where(
            UserModel.email == form_data.username, UserModel.is_active.is_(True)
        )
    )
    user = result.first()
    if not user or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    access_token = create_access_token(data={"sub": user.email, "role": user.role, "id": user.id})
    refresh_token = create_refresh_token(data={"sub": user.email, "role": user.role, "id": user.id})
    return {"access_token": access_token, "refresh_token": refresh_token, "token_type": "bearer"}


@users_router.post("/refresh-token", response_model=dict[str, str])
async def refresh_token(
    body: RefreshTokenRequest,
    db: AsyncSession = Depends(get_async_db),
) -> dict[str, str]:
    """
    Обновляет refresh-токен, принимая старый refresh-токен в теле запроса.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate refresh token",
        headers={"WWW-Authenticate": "Bearer"},
    )

    old_refresh_token = body.refresh_token

    try:
        payload = jwt.decode(old_refresh_token, SECRET_KEY, algorithms=[ALGORITHM])
        email: str | None = payload.get("sub")
        token_type: str | None = payload.get("token_type")

        # Проверяем, что токен действительно refresh
        if email is None or token_type != "refresh":
            raise credentials_exception

    except jwt.ExpiredSignatureError as exc:
        # refresh-токен истёк
        raise credentials_exception from exc
    except jwt.PyJWTError as exc:
        # подпись неверна или токен повреждён
        raise credentials_exception from exc

    # Проверяем, что пользователь существует и активен
    result = await db.scalars(
        select(UserModel).where(UserModel.email == email, UserModel.is_active.is_(True))
    )
    user = result.first()
    if user is None:
        raise credentials_exception

    # Генерируем новый refresh-токен
    new_refresh_token = create_refresh_token(
        data={"sub": user.email, "role": user.role, "id": user.id}
    )

    return {
        "refresh_token": new_refresh_token,
        "token_type": "bearer",
    }


@users_router.post("/access-token", response_model=dict[str, str])
async def access_token(
    body: RefreshTokenRequest,
    db: AsyncSession = Depends(get_async_db),
) -> dict[str, str]:
    """
    Обновляет access-токен, принимая refresh-токен в теле запроса.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate access token",
        headers={"WWW-Authenticate": "Bearer"},
    )

    current_refresh_token = body.refresh_token

    try:
        payload = jwt.decode(current_refresh_token, SECRET_KEY, algorithms=[ALGORITHM])
        email: str | None = payload.get("sub")
        token_type: str | None = payload.get("token_type")

        # Проверяем, что токен действительно access
        if email is None or token_type != "refresh":
            raise credentials_exception

    except jwt.ExpiredSignatureError as exc:
        # refresh-токен истёк
        raise credentials_exception from exc
    except jwt.PyJWTError as exc:
        # подпись неверна или токен повреждён
        raise credentials_exception from exc

    # Проверяем, что пользователь существует и активен
    result = await db.scalars(
        select(UserModel).where(UserModel.email == email, UserModel.is_active.is_(True))
    )
    user = result.first()
    if user is None:
        raise credentials_exception

    # Генерируем новый access-токен
    new_access_token = create_access_token(
        data={"sub": user.email, "role": user.role, "id": user.id}
    )

    return {
        "access_token": new_access_token,
        "token_type": "bearer",
    }

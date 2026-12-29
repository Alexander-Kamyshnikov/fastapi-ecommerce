# FastAPI E-Commerce

[![Python CI](https://github.com/Alexander-Kamyshnikov/fastapi-ecommerce/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Alexander-Kamyshnikov/fastapi-ecommerce/actions/workflows/ci.yml)
![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB)
![FastAPI](https://img.shields.io/badge/FastAPI-009688)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1)

Асинхронный REST API учебного интернет-магазина. Продавцы управляют своими товарами, покупатели оставляют отзывы, администраторы ведут каталог категорий. Читать каталог и отзывы можно без регистрации.

[Быстрый старт](#быстрый-старт) · [Пример запроса](#пример-запроса) · [Методы API](#методы-api) · [Тесты и CI](#тесты-и-ci) · [Структура проекта](#структура-проекта)

## Как устроен магазин

- **Каталог.** Категории поддерживают вложенность через `parent_id`. Для создания товара нужна активная категория. API определяет продавца по токену и проверяет владельца при изменении и удалении товара.
- **Отзывы.** Покупатель ставит оценку от 1 до 5 и может добавить комментарий до 500 символов. Удалить отзыв может его автор или администратор.
- **Рейтинг.** Добавление или удаление отзыва и пересчёт среднего выполняются в одной транзакции. Например, оценки 4 и 5 дают рейтинг 4,5. После удаления пятёрки останется 4, а после удаления последнего отзыва — 0.
- **Мягкое удаление.** Категории, товары и отзывы остаются в БД с флагом `is_active=False`. Скрытые отзывы не участвуют в расчёте рейтинга.

| Уровень | Технологии |
| --- | --- |
| HTTP и валидация | FastAPI, Pydantic, Uvicorn |
| Хранение данных | PostgreSQL, SQLAlchemy AsyncSession, asyncpg, Alembic |
| Аутентификация | OAuth2 Password Flow, JWT, PyJWT, pwdlib с Argon2 |
| Тесты | pytest, pytest-asyncio, HTTPX, SQLite, aiosqlite, pytest-cov |
| Контроль качества | Ruff, mypy, GitHub Actions |

## Быстрый старт

Команды рассчитаны на Windows PowerShell, Git и Python 3.11. Для запуска API понадобится PostgreSQL. Чтобы запустить только тесты, выполни первый шаг и перейди к разделу [Тесты и CI](#тесты-и-ci).

### 1. Установить зависимости

```powershell
git clone https://github.com/Alexander-Kamyshnikov/fastapi-ecommerce.git
Set-Location fastapi-ecommerce
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Дальше выполняй команды из корня проекта с активным виртуальным окружением.

### 2. Подготовить PostgreSQL и настройки

Создай отдельную пустую базу `fastapi_ecommerce` в pgAdmin или через утилиту PostgreSQL, если она доступна в PATH. В примере используется локальный пользователь `postgres`.

```powershell
createdb -U postgres fastapi_ecommerce
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"
```

Вставь сгенерированный ключ в `SECRET_KEY`, замени данные подключения на свои и сохрани `.env`. Если файл уже есть, отредактируй его без повторного копирования. Храни рабочие значения вне Git.

```dotenv
SECRET_KEY=REPLACE_WITH_GENERATED_KEY
ALGORITHM=HS256
DATABASE_URL=postgresql+asyncpg://postgres:YOUR_PASSWORD@localhost:5432/fastapi_ecommerce
ACCESS_TOKEN_EXPIRE_MINUTES=30
REFRESH_TOKEN_EXPIRE_DAYS=7
```

Если пароль содержит специальные символы URL, закодируй их в строке подключения. Например, вместо `@` в пароле укажи `%40`.

### 3. Применить миграции и запустить API

> [!WARNING]
> Для первого запуска используй **пустую учебную базу**. Миграция [55ff94417288](app/migrations/versions/55ff94417288_add_user_model.py) выполняет `DELETE FROM products` перед добавлением продавца. Перед запуском проверь, куда указывает `DATABASE_URL`, включая переменные текущего терминала.

```powershell
python -m alembic upgrade head
python -m uvicorn app.main:app --reload
```

Открой [корневой маршрут](http://127.0.0.1:8000/), [Swagger UI](http://127.0.0.1:8000/docs) или [ReDoc](http://127.0.0.1:8000/redoc). Схема доступна в [OpenAPI JSON](http://127.0.0.1:8000/openapi.json).

## Пример запроса

В новом окне PowerShell зарегистрируй покупателя и получи пару токенов. Каждый запуск создаёт в локальной базе пользователя со случайным паролем и уникальным email.

```powershell
$api = "http://127.0.0.1:8000"
$email = "reader-$([guid]::NewGuid().ToString('N'))@example.com"
$password = [guid]::NewGuid().ToString("N")
$body = @{ email = $email; password = $password; role = "buyer" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "$api/users/" -ContentType "application/json" -Body $body

$form = @{ username = $email; password = $password }
$tokens = Invoke-RestMethod -Method Post -Uri "$api/users/token" -ContentType "application/x-www-form-urlencoded" -Body $form
$headers = @{ Authorization = "Bearer $($tokens.access_token)" }
```

Теперь попробуй создать категорию от имени покупателя. В этом примере ожидается **403 Forbidden**. Это подтверждает, что сервер распознал пользователя и проверил его роль.

```powershell
try {
    Invoke-RestMethod -Method Post -Uri "$api/categories/" -Headers $headers -ContentType "application/json" -Body '{"name":"Books"}' -ErrorAction Stop
    throw "Unexpected success"
} catch {
    if (-not $_.Exception.Response -or [int]$_.Exception.Response.StatusCode -ne 403) { throw }
    Write-Output "403 Forbidden (expected)"
}
```

### Роли и токены

- Регистрация принимает JSON с полями `email`, `password` (от 8 символов) и `role`. Допустимы `buyer` по умолчанию и `seller`. Роль `admin` назначается вне публичного API. В новой базе администратора нет.
- Для входа передай email в поле формы `username`. В Swagger UI для этого служит кнопка **Authorize**.
- Для защищённых запросов используй заголовок `Authorization: Bearer <access_token>`. Оба маршрута обновления принимают JSON `{"refresh_token":"<refresh_token>"}`. Каждый возвращает токен своего типа.
- Код `401` означает, что сервер не смог подтвердить личность. Код `403` означает, что у пользователя недостаточно прав на операцию.

## Методы API

| Метод | Путь | Действие | Доступ |
| --- | --- | --- | --- |
| GET | `/` | Приветствие API | Все |
| POST | `/users/` | Зарегистрироваться | Все |
| POST | `/users/token` | Получить пару токенов | Email и пароль |
| POST | `/users/access-token` | Получить access-токен | Refresh-токен |
| POST | `/users/refresh-token` | Получить refresh-токен | Refresh-токен |
| GET | `/categories/` | Список активных категорий | Все |
| POST | `/categories/` | Создать категорию | Администратор |
| PUT | `/categories/{category_id}` | Обновить категорию | Администратор |
| DELETE | `/categories/{category_id}` | Скрыть категорию | Администратор |
| GET | `/products/` | Список активных товаров | Все |
| GET | `/products/category/{category_id}` | Товары категории | Все |
| GET | `/products/{product_id}` | Карточка товара | Все |
| POST | `/products/` | Создать товар | Продавец |
| PUT | `/products/{product_id}` | Обновить товар | Продавец-владелец |
| DELETE | `/products/{product_id}` | Скрыть товар | Продавец-владелец |
| GET | `/reviews` | Список активных отзывов | Все |
| GET | `/products/{product_id}/reviews` | Отзывы о товаре | Все |
| POST | `/reviews` | Оставить отзыв | Покупатель |
| DELETE | `/reviews/{review_id}` | Скрыть отзыв | Автор или администратор |

## Тесты и CI

Для запуска без PostgreSQL открой отдельный терминал в корне проекта и активируй виртуальное окружение. Переменные ниже действуют в текущем сеансе PowerShell. После тестов закрой его, чтобы настройки SQLite не переопределили `.env` при запуске API или миграций.

```powershell
.\.venv\Scripts\Activate.ps1
$env:DATABASE_URL = "sqlite+aiosqlite:///:memory:"
$env:ALGORITHM = "HS256"
$env:SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
python -m pytest --cov=app --cov-branch --cov-report=term-missing --cov-report=html
Start-Process .\htmlcov\index.html
```

HTTPX отправляет запросы прямо в ASGI-приложение. [Фикстуры](tests/conftest.py) подменяют `get_async_db` и создают отдельную SQLite в памяти для каждого теста, которому нужна БД. Uvicorn запускать не требуется. Этот набор не проверяет применение миграций PostgreSQL.

**Локальный прогон для [42f57d1](https://github.com/Alexander-Kamyshnikov/fastapi-ecommerce/commit/42f57d140b67beb4ccaf5a6b0363ee51bb53433b)**

| Тесты | Инструкции | Переходы ветвлений |
| --- | --- | --- |
| 133 прошли | 473 из 473 (100%) | 54 из 54 (100%) |

Это результат конкретного прогона. Актуальный статус автоматических проверок показывает значок Python CI в начале страницы.

### Проверки перед коммитом

```powershell
python -m ruff check app tests
python -m ruff format --check app tests
python -m mypy app tests
```

[GitHub Actions](.github/workflows/ci.yml) запускает Ruff, mypy и pytest с измерением покрытия на Ubuntu и Python 3.11 при каждом push, при pull request в `main` и вручную через [Actions](https://github.com/Alexander-Kamyshnikov/fastapi-ecommerce/actions/workflows/ci.yml). Порог покрытия в CI не задан.

## Структура проекта

| Путь | Назначение |
| --- | --- |
| [app/main.py](app/main.py) | Инициализация FastAPI и подключение маршрутов |
| [app/routers/](app/routers/) | Пользователи, категории, товары и отзывы |
| [app/auth.py](app/auth.py) | Хеширование паролей, проверка JWT и ролей |
| [app/schemas.py](app/schemas.py) | Валидация запросов и схемы ответов |
| [app/models/](app/models/) | ORM-модели и связи между таблицами |
| [app/database.py](app/database.py) и [app/db_depends.py](app/db_depends.py) | Подключения и управление сессиями |
| [app/migrations/](app/migrations/) | Миграции Alembic |
| [tests/](tests/) | Модульные и интеграционные тесты |
| [pyproject.toml](pyproject.toml) | Настройки pytest, coverage, Ruff и mypy |

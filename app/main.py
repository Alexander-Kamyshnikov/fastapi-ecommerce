from fastapi import FastAPI

from app.routers import categories, products, reviews, users

# Создаём приложение FastAPI
app = FastAPI(
    title="FastAPI Интернет-магазин",
    version="0.1.0",
)

# Подключаем маршруты категорий и товаров
app.include_router(categories.categories_router)
app.include_router(products.products_router)
app.include_router(users.users_router)
app.include_router(reviews.review_router)  # Подключаем маршруты отзывов


# Корневой эндпоинт для проверки
@app.get("/", response_model=dict[str, str])
async def root() -> dict[str, str]:
    """
    Корневой маршрут, подтверждающий, что API работает.
    """
    return {"message": "Добро пожаловать в API интернет-магазина!"}

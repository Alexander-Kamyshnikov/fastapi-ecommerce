from collections.abc import Sequence

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user, is_buyer
from app.db_depends import get_async_db
from app.models.products import Product as ProductModel
from app.models.reviews import Review as ReviewModel
from app.models.users import User as UserModel
from app.routers.products import get_active_product
from app.schemas import ReviewCreate, ReviewSchema

review_router = APIRouter(tags=["reviews"])


async def recalculate_product_rating(product_id: int, db: AsyncSession) -> None:

    await db.flush()

    stmt = select(func.coalesce(func.avg(ReviewModel.grade), 0.0)).where(
        ReviewModel.product_id == product_id, ReviewModel.is_active.is_(True)
    )

    average_rating = await db.scalar(stmt)

    await db.execute(
        update(ProductModel).where(ProductModel.id == product_id).values(rating=average_rating)
    )


@review_router.get("/reviews", response_model=list[ReviewSchema], status_code=status.HTTP_200_OK)
async def get_reviews(db: AsyncSession = Depends(get_async_db)) -> Sequence[ReviewModel]:
    """
    Возвращает список всех активных отзывов.
    """

    reviews = await db.scalars(select(ReviewModel).where(ReviewModel.is_active.is_(True)))
    return reviews.all()


@review_router.get(
    "/products/{product_id}/reviews",
    response_model=list[ReviewSchema],
    status_code=status.HTTP_200_OK,
)
async def get_reviews_by_product(
    product_id: int, db: AsyncSession = Depends(get_async_db)
) -> Sequence[ReviewModel]:
    """
    Возвращает список всех активных отзывов для конкретного продукта.
    """
    await get_active_product(product_id, db)  # Проверяем, что продукт существует и активен
    db_reviews = await db.scalars(
        select(ReviewModel).where(
            ReviewModel.product_id == product_id, ReviewModel.is_active.is_(True)
        )
    )
    return db_reviews.all()


@review_router.post(
    "/reviews",
    response_model=ReviewSchema,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(is_buyer)],
)
async def create_review(
    review: ReviewCreate,
    db: AsyncSession = Depends(get_async_db),
    current_user: UserModel = Depends(get_current_user),
) -> ReviewModel:
    """
    Создаёт новый отзыв. Только аутентифицированные пользователи
    с ролью "buyer" могут создавать отзывы.
    После добавления отзыва пересчитывает средний рейтинг товара
    """
    # Проверяем, что продукт существует и активен
    await get_active_product(review.product_id, db)

    # Создаём новый отзыв
    db_review = ReviewModel(**review.model_dump(), user_id=current_user.id)
    db.add(db_review)
    await recalculate_product_rating(db_review.product_id, db)
    await db.commit()
    await db.refresh(db_review)

    return db_review


@review_router.delete("/reviews/{review_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_review(
    review_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: UserModel = Depends(get_current_user),
) -> None:
    """
    Удаляет отзыв по его ID.
    Только автор отзыва или администратор могут удалить отзыв.
    """

    # Получаем активный отзыв
    stmt = select(ReviewModel).where(ReviewModel.id == review_id, ReviewModel.is_active.is_(True))

    db_review = await db.scalar(stmt)

    if db_review is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review not found")

    # Проверяем права пользователя
    if db_review.user_id != current_user.id and current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to delete this review"
        )

    # Логическое удаление отзыва
    db_review.is_active = False

    await recalculate_product_rating(db_review.product_id, db)

    # Фиксируем обе операции одной транзакцией
    await db.commit()

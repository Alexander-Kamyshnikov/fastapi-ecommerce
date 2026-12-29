from collections.abc import Sequence

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_seller
from app.db_depends import get_async_db
from app.models.categories import Category as CategoryModel
from app.models.products import Product as ProductModel
from app.models.users import User as UserModel
from app.schemas import Product as ProductSchema
from app.schemas import ProductCreate

# Создаём маршрутизатор для товаров
products_router = APIRouter(
    prefix="/products",
    tags=["products"],
)


async def get_active_category(
    category_id: int, db: AsyncSession = Depends(get_async_db)
) -> CategoryModel:
    """ "
    Проверяет, существует ли категория с указанным ID и активна ли она.
    """
    stmt = select(CategoryModel).where(
        CategoryModel.id == category_id, CategoryModel.is_active.is_(True)
    )
    category_result = await db.scalars(stmt)
    db_category = category_result.first()
    if db_category is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Category not found or inactive"
        )
    return db_category


async def get_active_product(
    product_id: int, db: AsyncSession = Depends(get_async_db)
) -> ProductModel:
    """
    Проверяет, существует ли товар с указанным ID и активен ли он.
    """
    stmt = select(ProductModel).where(
        ProductModel.id == product_id, ProductModel.is_active.is_(True)
    )
    product_result = await db.scalars(stmt)
    db_product = product_result.first()
    if db_product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Product not found or inactive"
        )
    return db_product


@products_router.get("/", response_model=list[ProductSchema], status_code=status.HTTP_200_OK)
async def get_all_products(db: AsyncSession = Depends(get_async_db)) -> Sequence[ProductModel]:
    """
    Возвращает список всех активных товаров.
    """
    stmt = select(ProductModel).where(ProductModel.is_active.is_(True))
    products_result = await db.scalars(stmt)
    return products_result.all()


@products_router.post("/", response_model=ProductSchema, status_code=status.HTTP_201_CREATED)
async def create_product(
    product: ProductCreate,
    db: AsyncSession = Depends(get_async_db),
    current_user: UserModel = Depends(get_current_seller),
) -> ProductModel:
    """
    Создаёт новый товар, привязанный к текущему продавцу (только для 'seller').
    """
    category_result = await db.scalars(
        select(CategoryModel).where(
            CategoryModel.id == product.category_id, CategoryModel.is_active.is_(True)
        )
    )
    if not category_result.first():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Category not found or inactive"
        )
    db_product = ProductModel(**product.model_dump(), seller_id=current_user.id)
    db.add(db_product)
    await db.commit()
    await db.refresh(db_product)  # Для получения id и is_active из базы
    return db_product


@products_router.get(
    "/category/{category_id}", response_model=list[ProductSchema], status_code=status.HTTP_200_OK
)
async def get_products_by_category(
    category_id: int, db: AsyncSession = Depends(get_async_db)
) -> Sequence[ProductModel]:
    """
    Возвращает список товаров в указанной категории по её ID.
    """
    await get_active_category(category_id, db)
    stmt = select(ProductModel).where(
        ProductModel.category_id == category_id, ProductModel.is_active.is_(True)
    )
    products_result = await db.scalars(stmt)
    return products_result.all()


@products_router.get("/{product_id}", response_model=ProductSchema, status_code=status.HTTP_200_OK)
async def get_product(product_id: int, db: AsyncSession = Depends(get_async_db)) -> ProductModel:
    """
    Возвращает детальную информацию о товаре по его ID.
    """
    product = await get_active_product(product_id, db)
    await get_active_category(product.category_id, db)
    return product


@products_router.put("/{product_id}", response_model=ProductSchema)
async def update_product(
    product_id: int,
    product: ProductCreate,
    db: AsyncSession = Depends(get_async_db),
    current_user: UserModel = Depends(get_current_seller),
) -> ProductModel:
    """
    Обновляет товар, если он принадлежит текущему продавцу (только для 'seller').
    """
    result = await db.scalars(
        select(ProductModel).where(ProductModel.id == product_id, ProductModel.is_active.is_(True))
    )
    db_product = result.first()
    if not db_product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    if db_product.seller_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="You can only update your own products"
        )
    category_result = await db.scalars(
        select(CategoryModel).where(
            CategoryModel.id == product.category_id, CategoryModel.is_active.is_(True)
        )
    )
    if not category_result.first():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Category not found or inactive"
        )
    await db.execute(
        update(ProductModel).where(ProductModel.id == product_id).values(**product.model_dump())
    )
    await db.commit()
    await db.refresh(db_product)  # Для консистентности данных
    return db_product


@products_router.delete("/{product_id}", response_model=ProductSchema)
async def delete_product(
    product_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: UserModel = Depends(get_current_seller),
) -> ProductModel:
    """
    Выполняет мягкое удаление товара, если он принадлежит текущему продавцу (только для 'seller').
    """
    result = await db.scalars(
        select(ProductModel).where(ProductModel.id == product_id, ProductModel.is_active.is_(True))
    )
    product = result.first()
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Product not found or inactive"
        )
    if product.seller_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="You can only delete your own products"
        )
    await db.execute(
        update(ProductModel).where(ProductModel.id == product_id).values(is_active=False)
    )
    await db.commit()
    await db.refresh(product)
    return product

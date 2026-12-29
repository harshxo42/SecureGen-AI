import uuid
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.metrics import record_auth_failure
from app.db.models import Product, User
from app.db.session import get_db
from app.schemas.api import ProductCreateRequest, ProductResponse

router = APIRouter(prefix="/products", tags=["Products"])


@router.post("", response_model=ProductResponse, status_code=status.HTTP_201_CREATED)
def create_product(
    payload: ProductCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProductResponse:
    """Create a synthetic product brief owned by the authenticated user."""
    product = Product(
        owner_id=current_user.id,
        title=payload.title.strip(),
        category=payload.category.strip(),
        target_audience=payload.target_audience.strip(),
        description=payload.description.strip(),
        asset_filename=payload.asset_filename.strip() if payload.asset_filename else None,
    )
    db.add(product)
    db.commit()
    db.refresh(product)
    return ProductResponse.model_validate(product)


@router.get("", response_model=list[ProductResponse])
def list_products(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ProductResponse]:
    """List synthetic products belonging to the authenticated user."""
    stmt = select(Product).order_by(Product.created_at.desc())
    if current_user.role != "admin":
        stmt = stmt.where(Product.owner_id == current_user.id)
    products = db.scalars(stmt).all()
    return [ProductResponse.model_validate(p) for p in products]


@router.get("/{product_id}", response_model=ProductResponse)
def get_product(
    product_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProductResponse:
    """Get a single synthetic product while enforcing ownership."""
    product = db.scalar(select(Product).where(Product.id == product_id))
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    if product.owner_id != current_user.id and current_user.role != "admin":
        record_auth_failure("forbidden_ownership")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    return ProductResponse.model_validate(product)

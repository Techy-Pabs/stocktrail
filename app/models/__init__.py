# Import every model here so they all register on Base.metadata.
# Alembic imports this package to see the full set of tables.
from app.models.pharmacy import Pharmacy
from app.models.product import Product, ProductForm
from app.models.stock import Batch, MovementType, StockMovement, StockReceipt
from app.models.supplier import Supplier
from app.models.user import Role, User

__all__ = [
    "Batch",
    "MovementType",
    "Pharmacy",
    "Product",
    "ProductForm",
    "Role",
    "StockMovement",
    "StockReceipt",
    "Supplier",
    "User",
]

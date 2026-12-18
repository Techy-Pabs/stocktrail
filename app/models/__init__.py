# Import every model here so they all register on Base.metadata.
# Alembic imports this package to see the full set of tables.
from app.models.customer import Customer
from app.models.idempotency import IdempotencyKey
from app.models.pharmacy import Pharmacy
from app.models.product import Product, ProductForm
from app.models.sale import PaymentMethod, Sale, SaleLine
from app.models.sale_return import ReturnLine, SaleReturn
from app.models.stock import Batch, MovementType, StockMovement, StockReceipt
from app.models.supplier import Supplier
from app.models.user import Role, User

__all__ = [
    "Batch",
    "Customer",
    "IdempotencyKey",
    "MovementType",
    "PaymentMethod",
    "Pharmacy",
    "Product",
    "ProductForm",
    "ReturnLine",
    "Role",
    "Sale",
    "SaleLine",
    "SaleReturn",
    "StockMovement",
    "StockReceipt",
    "Supplier",
    "User",
]

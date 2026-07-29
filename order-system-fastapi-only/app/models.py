"""
Database models for the Automated Order Entry System.
Uses SQLite via SQLAlchemy for simplicity in the prototype.
"""
from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime, ForeignKey, Text
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from datetime import datetime

DATABASE_URL = "sqlite:///./orders.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class Product(Base):
    __tablename__ = "products"
    id = Column(Integer, primary_key=True, index=True)
    sku = Column(String, unique=True, index=True)
    name = Column(String)
    unit_price = Column(Float)
    max_order_qty = Column(Integer, default=1000)
    stock_qty = Column(Integer, default=0)   # units currently in stock


class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True, index=True)
    customer_name = Column(String)
    customer_email = Column(String, nullable=True)
    customer_phone = Column(String, nullable=True)
    shipping_address = Column(String, nullable=True)
    source = Column(String)              # "email_text", "excel", "pdf", "mixed" — format the order arrived in
    status = Column(String, default="pending")   # pending / confirmed / needs_review / rejected
    delivery_date = Column(String, nullable=True)   # deadline, as extracted/entered
    total_amount = Column(Float, default=0.0)
    raw_extract = Column(Text, nullable=True)     # original extracted JSON, for audit trail
    review_notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)   # date received

    # Assignment — who on the team is handling this order
    assigned_to = Column(String, nullable=True)

    # Finance / payment tracking
    payment_status = Column(String, default="unpaid")   # unpaid / partial / paid
    amount_paid = Column(Float, default=0.0)

    # Fulfillment tracking — separate from validation status; an order can be
    # "confirmed" but not yet shipped/completed
    fulfillment_status = Column(String, default="not_started")   # not_started / in_progress / completed
    owner_notes = Column(Text, nullable=True)   # free-text comments the owner adds manually

    # Original document, if the order arrived as an attachment (Excel/PDF),
    # kept so the team can refer back to the source document
    attachment_filename = Column(String, nullable=True)
    attachment_path = Column(String, nullable=True)

    items = relationship("OrderItem", back_populates="order", cascade="all, delete-orphan")
    events = relationship("OrderEvent", back_populates="order", cascade="all, delete-orphan",
                           order_by="OrderEvent.timestamp")


class OrderItem(Base):
    __tablename__ = "order_items"
    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey("orders.id"))
    product_name = Column(String)
    sku_matched = Column(String, nullable=True)
    quantity = Column(Float)
    unit_price = Column(Float, nullable=True)
    line_total = Column(Float, nullable=True)
    issue = Column(String, nullable=True)   # e.g. "SKU not found", "Qty exceeds max"

    order = relationship("Order", back_populates="items")


class OrderEvent(Base):
    """Audit trail: one row per notable thing that happened to an order,
    so the team can see the full history (received -> validated ->
    assigned -> paid -> fulfilled) rather than just the current state.
    """
    __tablename__ = "order_events"
    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey("orders.id"))
    event = Column(String)          # short label, e.g. "Auto-confirmed"
    detail = Column(String, nullable=True)
    timestamp = Column(DateTime, default=datetime.utcnow)

    order = relationship("Order", back_populates="events")


def init_db():
    Base.metadata.create_all(bind=engine)
    # Seed a small mock product catalog if empty
    db = SessionLocal()
    if db.query(Product).count() == 0:
        # Textile/garment wholesaler catalog: base product + color + size baked
        # into the name, since that's how these items appear in real orders.
        catalog = [
            Product(sku="CTN-SHT-BLU-L", name="Cotton Shirt Blue L", unit_price=450.0, max_order_qty=500, stock_qty=320),
            Product(sku="CTN-SHT-WHT-M", name="Cotton Shirt White M", unit_price=450.0, max_order_qty=500, stock_qty=410),
            Product(sku="CTN-SHT-WHT-L", name="Cotton Shirt White L", unit_price=450.0, max_order_qty=500, stock_qty=180),
            Product(sku="DNM-JNS-BLK-32", name="Denim Jeans Black 32", unit_price=850.0, max_order_qty=300, stock_qty=60),
            Product(sku="DNM-JNS-BLU-34", name="Denim Jeans Blue 34", unit_price=850.0, max_order_qty=300, stock_qty=150),
            Product(sku="SLK-SAR-RED-FS", name="Silk Saree Red Free Size", unit_price=2200.0, max_order_qty=100, stock_qty=40),
            Product(sku="SLK-SAR-GRN-FS", name="Silk Saree Green Free Size", unit_price=2200.0, max_order_qty=100, stock_qty=25),
            Product(sku="PLY-TSH-GRY-XL", name="Polyester T-Shirt Grey XL", unit_price=280.0, max_order_qty=600, stock_qty=500),
            Product(sku="PLY-TSH-BLK-M", name="Polyester T-Shirt Black M", unit_price=280.0, max_order_qty=600, stock_qty=90),
            Product(sku="CTN-KUR-YLW-M", name="Cotton Kurta Yellow M", unit_price=650.0, max_order_qty=250, stock_qty=140),
            Product(sku="CTN-KUR-YLW-L", name="Cotton Kurta Yellow L", unit_price=650.0, max_order_qty=250, stock_qty=70),
        ]
        db.add_all(catalog)
        db.commit()
    db.close()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

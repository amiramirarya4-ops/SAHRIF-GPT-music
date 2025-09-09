
import os
from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./sql_app.db")

# Normalize legacy URLs
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

# Note: The following line is a fallback for the user's current setup.
# For production, DATABASE_URL should point to PostgreSQL.
if "postgresql" not in DATABASE_URL and not DATABASE_URL.startswith("sqlite"):
    print("Warning: DATABASE_URL is not PostgreSQL/SQLite. Falling back to local SQLite.")
    DATABASE_URL = "sqlite:///./sql_app.db"


POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "10"))
MAX_OVERFLOW = int(os.getenv("DB_MAX_OVERFLOW", "20"))
POOL_RECYCLE = int(os.getenv("DB_POOL_RECYCLE", "1800"))  # 30 minutes
POOL_TIMEOUT = int(os.getenv("DB_POOL_TIMEOUT", "30"))

engine_kwargs = {
    "pool_pre_ping": True,
}
if DATABASE_URL.startswith("sqlite"):
    engine_kwargs["connect_args"] = {"check_same_thread": False}
else:
    engine_kwargs.update({
        "pool_size": POOL_SIZE,
        "max_overflow": MAX_OVERFLOW,
        "pool_recycle": POOL_RECYCLE,
        "pool_timeout": POOL_TIMEOUT,
    })

engine = create_engine(DATABASE_URL, **engine_kwargs)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

def init_db():
    """Initializes the database and creates tables."""
    print("Initializing database...")
    try:
        Base.metadata.create_all(bind=engine)
        print("Database initialized successfully. Tables created.")
    except Exception as e:
        print(f"An error occurred during database initialization: {e}")

def get_session():
    """Provides a new database session. Caller is responsible for closing it."""
    return SessionLocal()

if __name__ == "__main__":
    # This allows running `python database.py` to create the tables.
    init_db()

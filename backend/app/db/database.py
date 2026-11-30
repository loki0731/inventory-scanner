from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from app.core.config import settings

engine = create_async_engine(settings.database_url, pool_pre_ping=True, pool_recycle=1800)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

async def get_session():
    async with SessionLocal() as session:
        yield session


# A worker holds one connection for its asset lock while ordinary API and
# inventory transactions use the main pool.
scan_lock_engine = create_async_engine(
    settings.database_url, pool_pre_ping=True, isolation_level="READ COMMITTED",
    pool_size=settings.max_concurrent_scans, max_overflow=0,
)

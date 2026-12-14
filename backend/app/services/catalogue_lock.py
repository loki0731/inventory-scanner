from sqlalchemy import text


async def lock_catalogue(db) -> None:
    """Serialize changes to shared project and credential references."""
    await db.execute(text("SELECT pg_advisory_xact_lock(83721601)"))

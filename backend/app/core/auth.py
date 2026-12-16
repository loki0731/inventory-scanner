from dataclasses import dataclass
from hashlib import sha256
import secrets

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import set_context
from app.core.permissions import PERMISSIONS
from app.db.database import get_session
from app.db.models import AccessRole, AccountSession, UserAccount, utcnow

SESSION_COOKIE = "inventory_session"


@dataclass(frozen=True)
class Principal:
    username: str
    permissions: frozenset[str]
    user_id: int | None = None

    def allows(self, permission: str) -> bool:
        return permission in self.permissions or (
            permission.endswith(":read") and f"{permission.split(':')[0]}:manage" in self.permissions
        )


def token_digest(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def api_token_enabled() -> bool:
    return settings.api_token is not None and bool(settings.api_token.get_secret_value())


def valid_api_authorization(authorization: str) -> bool:
    configured = settings.api_token
    if configured is None or not configured.get_secret_value():
        return False
    scheme, _, token = authorization.partition(" ")
    return scheme.lower() == "bearer" and secrets.compare_digest(
        token.encode(), configured.get_secret_value().encode()
    )


async def current_principal(request: Request, db: AsyncSession = Depends(get_session)) -> Principal:
    authorization = request.headers.get("authorization")
    if authorization:
        if valid_api_authorization(authorization):
            principal = Principal("API administrator", frozenset(PERMISSIONS))
            db.info["principal"] = principal
            set_context(principal=principal, user_id=principal.user_id)
            return principal
        raise HTTPException(401, "Authentication required")

    token = request.cookies.get(SESSION_COOKIE)
    if not token or len(token) != 43:
        raise HTTPException(401, "Authentication required")
    if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("x-inventory-request") != "1":
        raise HTTPException(403, "Missing browser request header")

    row = (await db.execute(
        select(UserAccount, AccessRole.permissions)
        .join(AccountSession, AccountSession.user_id == UserAccount.id)
        .outerjoin(AccessRole, AccessRole.id == UserAccount.role_id)
        .where(AccountSession.token_hash == token_digest(token),
               AccountSession.expires_at > utcnow(), UserAccount.enabled.is_(True),
               UserAccount.approved_at.is_not(None))
    )).one_or_none()
    if row is None:
        raise HTTPException(401, "Authentication required")
    user, grants = row
    principal = Principal(user.username, frozenset(grants or ()), user.id)
    db.info["principal"] = principal
    set_context(principal=principal, user_id=principal.user_id)
    return principal


def require_permission(permission: str):
    async def authorize(principal: Principal = Depends(current_principal),
                        db: AsyncSession = Depends(get_session)) -> Principal:
        if principal.allows(permission):
            return principal
        from app.services.audit import audit

        await audit(db, "access.denied", "permission", permission, outcome="failure")
        await db.commit()
        raise HTTPException(403, "You do not have permission for this action")
    return authorize

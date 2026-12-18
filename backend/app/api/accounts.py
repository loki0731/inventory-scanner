from datetime import timedelta
import secrets
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, field_validator, model_validator
from sqlalchemy import case, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.auth import SESSION_COOKIE, Principal, current_principal, require_permission, token_digest, api_token_enabled
from app.core.config import settings
from app.core.passwords import hash_password, verify_password
from app.core.permissions import PERMISSIONS
from app.db.database import get_session
from app.db.models import AccessRole, AccountSession, AdministratorSetup, AuthLimit, UserAccount, utcnow
from app.services.audit import UNKNOWN_ACTOR, audit, changed

auth_router = APIRouter(prefix="/api/v1/auth")
access_router = APIRouter(prefix="/api/v1/access", dependencies=[Depends(require_permission("access:manage"))])
DB = Annotated[AsyncSession, Depends(get_session)]
CURRENT = Annotated[Principal, Depends(current_principal)]
SESSION_SECONDS = 8 * 60 * 60
INITIAL_ADMIN_USERNAME = "administrator"


Username = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")]


class LoginData(BaseModel):
    username: Username
    password: SecretStr = Field(min_length=1, max_length=256)


class PasswordPair(BaseModel):
    password: SecretStr = Field(min_length=12, max_length=256)
    password_confirmation: SecretStr = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def passwords_match(self):
        if self.password.get_secret_value() != self.password_confirmation.get_secret_value():
            raise ValueError("Passwords do not match")
        return self


class Registration(PasswordPair):
    username: Username


class SetupPassword(PasswordPair):
    model_config = ConfigDict(extra="forbid")


class PasswordChange(PasswordPair):
    current_password: SecretStr = Field(min_length=1, max_length=256)


class RoleSettings(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    permissions: list[str] = Field(max_length=len(PERMISSIONS))

    @field_validator("permissions")
    @classmethod
    def validate_permissions(cls, values: list[str]) -> list[str]:
        if set(values).difference(PERMISSIONS):
            raise ValueError("Unknown permission")
        return sorted(set(values))


class UserAccess(BaseModel):
    role_id: int | None = Field(gt=0)
    enabled: bool


class UserCreation(Registration):
    role_id: int | None = Field(default=None, gt=0)


def regular_username(value: str) -> str:
    name = value.lower()
    if name == INITIAL_ADMIN_USERNAME:
        raise HTTPException(422, "This username is reserved for the initial administrator")
    return name


async def rate_limit(db: AsyncSession, limits: dict[str, int]) -> None:
    bucket = int(utcnow().timestamp()) // 300
    await db.execute(delete(AuthLimit).where(AuthLimit.bucket < bucket - 1))
    exceeded = False
    for key, threshold in sorted(limits.items()):
        hashed = token_digest(key)
        count = await db.scalar(
            insert(AuthLimit).values(key=hashed, bucket=bucket, attempts=1)
            .on_conflict_do_update(index_elements=[AuthLimit.key, AuthLimit.bucket],
                                   set_={"attempts": AuthLimit.attempts + 1})
            .returning(AuthLimit.attempts)
        )
        exceeded |= count > threshold
    await db.commit()
    if exceeded:
        raise HTTPException(429, "Too many attempts. Try again in a few minutes.", headers={"Retry-After": "300"})


def client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@auth_router.post("/register", status_code=202)
async def register(data: Registration, request: Request, db: DB):
    await rate_limit(db, {f"register:{client_address(request)}": 20})
    username = regular_username(data.username)
    password_hash = await run_in_threadpool(hash_password, data.password.get_secret_value())
    user_id = await db.scalar(
        insert(UserAccount).values(username=username, password_hash=password_hash, enabled=False)
        .on_conflict_do_nothing(index_elements=[UserAccount.username]).returning(UserAccount.id)
    )
    if user_id is not None:
        await audit(db, "user.registered", "user", user_id, actor_id=user_id, actor_name=username)
    await db.commit()
    return {"message": "Registration submitted. An administrator must approve your account before you can sign in."}


@auth_router.post("/login", status_code=204)
async def login(data: LoginData, request: Request, response: Response, db: DB):
    username = data.username.lower()
    try:
        await rate_limit(db, {f"login:account:{username}": 10, f"login:ip:{client_address(request)}": 120})
    except HTTPException as error:
        await audit(db, "user.sign_in_failed", "authentication", outcome="failure", actor_type=UNKNOWN_ACTOR,
                    details={"http_status": error.status_code})
        await db.commit()
        raise
    user = await db.scalar(select(UserAccount).where(UserAccount.username == username))
    verified_hash = user.password_hash if user else None
    valid = await run_in_threadpool(verify_password, data.password.get_secret_value(), verified_hash)
    if not valid or user is None:
        await audit(db, "user.sign_in_failed", "authentication", outcome="failure", actor_type=UNKNOWN_ACTOR)
        await db.commit()
        raise HTTPException(401, "Invalid username or password")
    user = await db.get(UserAccount, user.id, with_for_update=True, populate_existing=True)
    if user is None or user.password_hash != verified_hash:
        await audit(db, "user.sign_in_failed", "authentication", outcome="failure", actor_type=UNKNOWN_ACTOR)
        await db.commit()
        raise HTTPException(401, "Invalid username or password")
    if user.approved_at is None:
        await audit(db, "user.sign_in_failed", "user", user.id, outcome="failure",
                    actor_id=user.id, actor_name=user.username)
        await db.commit()
        raise HTTPException(403, "Account is waiting for administrator approval")
    if not user.enabled or user.role_id is None:
        await audit(db, "user.sign_in_failed", "user", user.id, outcome="failure",
                    actor_id=user.id, actor_name=user.username)
        await db.commit()
        raise HTTPException(403, "Account access is disabled")
    await audit(db, "user.signed_in", "user", user.id, actor_id=user.id, actor_name=user.username)
    await start_session(request, response, db, user.id)


async def start_session(request: Request, response: Response, db: AsyncSession, user_id: int) -> None:
    now = utcnow()
    token = secrets.token_urlsafe(32)
    await db.execute(delete(AccountSession).where(AccountSession.expires_at <= now))
    previous = request.cookies.get(SESSION_COOKIE)
    if previous:
        await db.execute(delete(AccountSession).where(AccountSession.token_hash == token_digest(previous)))
    db.add(AccountSession(token_hash=token_digest(token), user_id=user_id,
                          expires_at=now + timedelta(seconds=SESSION_SECONDS)))
    await db.commit()
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
                        secure=settings.session_cookie_secure or request.url.scheme == "https",
                        samesite="strict", path="/api/v1")


@auth_router.get("/setup")
async def setup_status(response: Response, db: DB):
    setup = await db.get(AdministratorSetup, 1)
    response.headers["Cache-Control"] = "no-store"
    return {"required": setup is not None and setup.completed_at is None,
            "api_token_enabled": api_token_enabled()}


@auth_router.post("/setup", status_code=204)
async def set_up_administrator(data: SetupPassword, request: Request, response: Response, db: DB):
    await rate_limit(db, {f"setup:{client_address(request)}": 10})
    claimed = await db.scalar(
        update(AdministratorSetup).where(
            AdministratorSetup.id == 1, AdministratorSetup.completed_at.is_(None)
        ).values(completed_at=utcnow()).returning(AdministratorSetup.id)
    )
    if claimed is None:
        raise HTTPException(409, "Administrator setup is already complete")

    role = await db.scalar(select(AccessRole).where(AccessRole.name == "Administrator").with_for_update())
    if role is None or set(role.permissions) != set(PERMISSIONS):
        # An existing customized role may already be assigned to other users.
        role = AccessRole(name=f"Setup administrator {secrets.token_hex(8)}", permissions=list(PERMISSIONS))
        db.add(role)
        await db.flush()

    password_hash = await run_in_threadpool(hash_password, data.password.get_secret_value())
    approved_at = utcnow()
    user_id = await db.scalar(
        insert(UserAccount).values(username=INITIAL_ADMIN_USERNAME, password_hash=password_hash,
                                   enabled=True, approved_at=approved_at)
        .on_conflict_do_update(
            index_elements=[UserAccount.username],
            set_={"password_hash": password_hash, "enabled": True, "approved_at": approved_at},
            where=UserAccount.enabled.is_(False) & UserAccount.role_id.is_(None),
        ).returning(UserAccount.id)
    )
    if user_id is None:
        raise HTTPException(409, "The administrator username is already assigned to an existing account")
    await db.execute(delete(AccountSession).where(AccountSession.user_id == user_id))

    await db.execute(update(UserAccount).where(UserAccount.id == user_id).values(role_id=role.id))
    await audit(db, "administrator.setup_completed", "user", user_id,
                actor_id=user_id, actor_name=INITIAL_ADMIN_USERNAME)
    await start_session(request, response, db, user_id)


@auth_router.get("/me")
async def me(principal: CURRENT, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"username": principal.username, "permissions": sorted(principal.permissions), "user_id": principal.user_id}


@auth_router.post("/password", status_code=204)
async def change_password(data: PasswordChange, request: Request, response: Response, db: DB, principal: CURRENT):
    if principal.user_id is None:
        raise HTTPException(403, "Sign in with a user account to change its password")
    await rate_limit(db, {f"password:account:{principal.user_id}": 10})
    original_hash = await db.scalar(select(UserAccount.password_hash).where(UserAccount.id == principal.user_id))
    # Release the read transaction before doing password work.
    await db.rollback()
    valid = await run_in_threadpool(verify_password, data.current_password.get_secret_value(), original_hash)
    if not valid:
        raise HTTPException(403, "Current password is incorrect")
    new_hash = await run_in_threadpool(hash_password, data.password.get_secret_value())
    user = await db.get(UserAccount, principal.user_id, with_for_update=True)
    token = request.cookies.get(SESSION_COOKIE, "")
    session = await db.get(AccountSession, token_digest(token))
    if (user is None or not user.enabled or user.approved_at is None or user.role_id is None
            or session is None or session.user_id != principal.user_id or session.expires_at <= utcnow()):
        raise HTTPException(401, "Authentication required")
    if user.password_hash != original_hash:
        raise HTTPException(409, "Password changed during this request")
    user.password_hash = new_hash
    await db.execute(delete(AccountSession).where(AccountSession.user_id == user.id))
    await audit(db, "user.password_changed", "user", user.id)
    await start_session(request, response, db, user.id)


@auth_router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, db: DB, principal: CURRENT):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        await db.execute(delete(AccountSession).where(AccountSession.token_hash == token_digest(token)))
    await audit(db, "user.signed_out", "user", principal.user_id)
    await db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/api/v1", httponly=True, samesite="strict",
                           secure=settings.session_cookie_secure or request.url.scheme == "https")


def role_view(role: AccessRole) -> dict:
    return {"id": role.id, "name": role.name, "permissions": role.permissions}


@access_router.get("/roles")
async def roles(db: DB):
    items = (await db.scalars(select(AccessRole).order_by(AccessRole.name))).all()
    return {"items": [role_view(role) for role in items], "permissions": PERMISSIONS}


@access_router.post("/roles", status_code=201)
async def create_role(data: RoleSettings, db: DB, actor: CURRENT):
    row = (await db.execute(
        insert(AccessRole).values(name=data.name, permissions=data.permissions)
        .on_conflict_do_nothing(index_elements=[AccessRole.name]).returning(AccessRole)
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(409, "A role with this name already exists")
    result = role_view(row)
    await audit(db, "role.created", "role", row.id, details={"actor": actor.username})
    await db.commit()
    return result


@access_router.put("/roles/{role_id}")
async def update_role(role_id: int, data: RoleSettings, db: DB, actor: CURRENT):
    from sqlalchemy.exc import IntegrityError

    role = await db.get(AccessRole, role_id, with_for_update=True)
    if role is None:
        raise HTTPException(404, "Role not found")
    before = role_view(role)
    role.name = data.name
    role.permissions = data.permissions
    result = role_view(role)
    await audit(db, "role.updated", "role", role.id, resource_name=role.name, details={"changes": changed(before, result)})
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "A role with this name already exists") from exc
    return result


@access_router.delete("/roles/{role_id}", status_code=204)
async def delete_role(role_id: int, db: DB, actor: CURRENT):
    role = await db.get(AccessRole, role_id, with_for_update=True)
    if role is None:
        raise HTTPException(404, "Role not found")
    await db.delete(role)
    await audit(db, "role.deleted", "role", role_id, details={"actor": actor.username})
    await db.commit()


def user_view(user: UserAccount) -> dict:
    return {"id": user.id, "username": user.username, "enabled": user.enabled,
            "role_id": user.role_id, "created_at": user.created_at, "approved_at": user.approved_at}


@access_router.get("/users")
async def users(db: DB, limit: Annotated[int, Query(ge=1, le=100)] = 25,
                offset: Annotated[int, Query(ge=0)] = 0,
                sort: Literal["username", "role", "status"] | None = None,
                direction: Literal["asc", "desc"] = "asc"):
    query = select(UserAccount)
    if sort:
        if sort == "role":
            query = query.outerjoin(AccessRole, UserAccount.role_id == AccessRole.id)
        column = {
            "username": func.lower(UserAccount.username),
            "role": func.lower(func.coalesce(AccessRole.name, "Unassigned")),
            "status": case(
                (UserAccount.approved_at.is_(None), "Pending approval"),
                (UserAccount.enabled & UserAccount.role_id.is_not(None), "Active"),
                else_="Inactive",
            ),
        }[sort]
        query = query.order_by(column.desc() if direction == "desc" else column.asc())
    items = (await db.scalars(query.order_by(UserAccount.id.desc()).offset(offset).limit(limit))).all()
    total = await db.scalar(select(func.count()).select_from(UserAccount))
    return {"items": [user_view(user) for user in items], "total": total}


async def validate_user_access(db: AsyncSession, role_id: int | None, enabled: bool = False) -> None:
    if role_id is not None and await db.get(AccessRole, role_id, with_for_update={"read": True}) is None:
        raise HTTPException(422, "Role not found")
    if enabled and role_id is None:
        raise HTTPException(422, "Assign a role before activating the account")


@access_router.post("/users", status_code=201)
async def create_user(data: UserCreation, db: DB, actor: CURRENT):
    username = regular_username(data.username)
    await validate_user_access(db, data.role_id)
    password_hash = await run_in_threadpool(hash_password, data.password.get_secret_value())
    user = (await db.execute(
        insert(UserAccount).values(username=username, password_hash=password_hash,
                                   enabled=False, role_id=data.role_id)
        .on_conflict_do_nothing(index_elements=[UserAccount.username]).returning(UserAccount)
    )).scalar_one_or_none()
    if user is None:
        raise HTTPException(409, "That username already exists")
    result = user_view(user)
    await audit(db, "user.created", "user", user.id, details={"actor": actor.username})
    await db.commit()
    return result


@access_router.put("/users/{user_id}")
async def assign_access(user_id: int, data: UserAccess, db: DB, actor: CURRENT):
    await validate_user_access(db, data.role_id, data.enabled)
    user = await db.get(UserAccount, user_id, with_for_update=True)
    if user is None:
        raise HTTPException(404, "User not found")
    before = user_view(user)
    user.role_id = data.role_id
    user.enabled = data.enabled
    approved = user.enabled and user.approved_at is None
    if approved:
        user.approved_at = utcnow()
    if not user.enabled:
        await db.execute(delete(AccountSession).where(AccountSession.user_id == user_id))
    result = user_view(user)
    await audit(db, "user.approved" if approved else "user.access_updated", "user", user_id,
                details={"actor": actor.username, "role_id": data.role_id, "enabled": data.enabled})
    await db.commit()
    return result

"""Owner-only user management: /api/v1/users.

Every route works inside the owner's own pharmacy. A user from another
pharmacy gets the same 404 as one that doesn't exist, so ids from other
pharmacies can't even be confirmed. Users are never deleted, only deactivated.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.core.errors import BadRequest, Conflict, ErrorResponse, NotFound
from app.core.paging import Page, Pagination, paginate, sort_param
from app.dependencies import DbSession, OwnerUser, require_owner
from app.docs import examples
from app.models import Role, User
from app.schemas.user import UserResponse
from app.schemas.users import CreateUserRequest, ResetPasswordRequest, UpdateUserRequest
from app.services import users as service

# The router-level dependency guards every route here, including any added
# later: managers and staff get 403 before a route even runs.
router = APIRouter(
    prefix="/users",
    tags=["users"],
    dependencies=[Depends(require_owner)],
    responses={
        401: examples.response(
            "Not logged in", examples.error("not_authenticated", "Could not validate credentials"), ErrorResponse
        ),
        403: examples.response(
            "Only owners can manage users",
            examples.error("forbidden", "You don't have permission to do this"),
            ErrorResponse,
        ),
    },
)

USER_NOT_FOUND = "User not found"
NOT_FOUND = {
    404: examples.response("No such user in your pharmacy", examples.error("not_found", USER_NOT_FOUND), ErrorResponse)
}


def demo_refusal(message: str) -> dict:
    """The 403s of a route that refuses changes to shared demo accounts."""
    return {
        403: examples.responses(
            "Not an owner, or a shared demo account",
            {
                "forbidden": (
                    "Only owners can manage users",
                    examples.error("forbidden", "You don't have permission to do this"),
                ),
                "demo_account": ("A shared demo account", examples.error("demo_account", message)),
            },
            ErrorResponse,
        )
    }


UserSort = sort_param(
    {"full_name": User.full_name, "email": User.email, "created_at": User.created_at},
    default="full_name",
    tie_breaker=User.id,
)


def pharmacy_user(user_id: uuid.UUID, owner: OwnerUser, db: DbSession) -> User:
    """The user in the URL, only if they belong to the owner's pharmacy."""
    user = service.get_pharmacy_user(db, owner.pharmacy_id, user_id)
    if user is None:
        raise NotFound(USER_NOT_FOUND)
    return user


PharmacyUser = Annotated[User, Depends(pharmacy_user)]


@router.get(
    "", response_model=Page[UserResponse], responses={200: examples.response("A page of users", examples.USER_PAGE)}
)
def list_users(
    owner: OwnerUser,
    db: DbSession,
    page: Pagination = Depends(),
    order_by: list = Depends(UserSort),
    role: Role | None = Query(None, description="Only users with this role"),
    is_active: bool | None = Query(None, description="Only active (true) or deactivated (false) users"),
    q: str | None = Query(None, min_length=1, max_length=100, description="Search full name and email"),
):
    """The users of your pharmacy, a page at a time."""
    query = service.users_query(owner.pharmacy_id, role=role, is_active=is_active, q=q)
    return paginate(db, query, page, order_by, UserResponse.model_validate)


@router.post(
    "",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        201: examples.response("The new user", examples.STAFF),
        409: examples.response(
            "Email already registered", examples.error("conflict", "Email already registered"), ErrorResponse
        ),
    },
)
def create_user(body: CreateUserRequest, owner: OwnerUser, db: DbSession):
    """Add a user to your pharmacy with a starting password."""
    try:
        return service.create_user(
            db,
            pharmacy_id=owner.pharmacy_id,
            email=body.email,
            full_name=body.full_name,
            role=body.role,
            password=body.password,
        )
    except service.EmailAlreadyRegistered:
        raise Conflict("Email already registered") from None


@router.get(
    "/{user_id}",
    response_model=UserResponse,
    responses={200: examples.response("The user", examples.STAFF)} | NOT_FOUND,
)
def get_user(user: PharmacyUser):
    """One user in your pharmacy."""
    return user


@router.patch(
    "/{user_id}",
    response_model=UserResponse,
    responses={200: examples.response("The updated user", examples.STAFF | {"role": "manager"})}
    | NOT_FOUND
    | demo_refusal(service.DEMO_ACCESS_MESSAGE)
    | {
        409: examples.response(
            "Would remove the last active owner", examples.error("conflict", service.LAST_OWNER_MESSAGE), ErrorResponse
        )
    },
)
def update_user(body: UpdateUserRequest, user: PharmacyUser, db: DbSession):
    """Change a user's full name, role or active flag. Deactivate instead of deleting.
    A shared demo account's role and active status can't be changed (403)."""
    service.refuse_demo_access_change(user, role=body.role, is_active=body.is_active)
    try:
        return service.update_user(db, user, full_name=body.full_name, role=body.role, is_active=body.is_active)
    except service.LastActiveOwner:
        raise Conflict(service.LAST_OWNER_MESSAGE) from None


OWN_PASSWORD_MESSAGE = "Use PATCH /api/v1/me/password to change your own password."


@router.post(
    "/{user_id}/reset-password",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=NOT_FOUND
    | demo_refusal(service.DEMO_PASSWORD_MESSAGE)
    | {
        400: examples.response(
            "You can't reset your own password here", examples.error("bad_request", OWN_PASSWORD_MESSAGE), ErrorResponse
        )
    },
)
def reset_password(body: ResetPasswordRequest, user: PharmacyUser, owner: OwnerUser, db: DbSession):
    """Give another user a new starting password. Every token they had stops working.

    Not for your own account: that needs your current password, through
    PATCH /me/password, so a stolen token alone can't take the account over.
    A shared demo account's password can't be reset (403).
    """
    service.refuse_demo_password_change(user)
    if user.id == owner.id:
        raise BadRequest(OWN_PASSWORD_MESSAGE)
    service.set_password(db, user, body.new_password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

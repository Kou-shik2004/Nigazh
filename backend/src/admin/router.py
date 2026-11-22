"""The Admin's history of their own actions (low-level 2, Admin)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from src.accounts import models as accounts_models
from src.accounts import router as accounts_router
from src.admin import models as admin_models
from src.admin import service as admin_service
from src.core import database, pages, ratelimit

ActionReader = Annotated[
    accounts_models.Account,
    Depends(accounts_router.require_permission(accounts_models.Permission.ADMIN_ACTION_READ)),
]

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    responses=accounts_router.AUTH_RESPONSES,
    dependencies=[Depends(accounts_router.check_limit(ratelimit.Group.BROWSE))],
)


@router.get("/actions", summary="The Admin actions, newest first, a page at a time")
async def list_actions(
    _admin: ActionReader,
    query: Annotated[admin_models.ActionsQuery, Query()],
    engine: database.Engine,
) -> pages.CursorPage[admin_models.AdminAction]:
    return await admin_service.list_actions(engine, query)

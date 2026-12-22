from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Tenant


async def set_tenant_rls(session: AsyncSession, tenant_id: UUID) -> None:
    """Scope this transaction to one tenant. Must run before any users query."""
    await session.execute(
        text("SELECT set_config('app.tenant_id', :tenant_id, true)"),
        {"tenant_id": str(tenant_id)},
    )


async def lock_tenant(session: AsyncSession, tenant_id: UUID) -> None:
    """Let one request at a time through for this company, until the transaction ends.

    Call it before counting rows against a limit. Reads and unrelated writes still run.
    """
    await session.execute(
        select(Tenant.id).where(Tenant.id == tenant_id).with_for_update(key_share=True)
    )

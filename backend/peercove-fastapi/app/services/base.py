from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.models.member import AppPrincipal, MemberProfile


class BaseService:
    """Base class for domain service layer, encapsulating database sessions."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def ensure_principal(self, user_id: str) -> None:
        """Ensure an AppPrincipal (and basic MemberProfile) exists before relational writes."""
        if not user_id:
            return
        res = await self.db.execute(select(AppPrincipal).where(AppPrincipal.user_id == user_id))
        if not res.scalar_one_or_none():
            self.db.add(AppPrincipal(user_id=user_id, account_state="active"))
            await self.db.flush()
        prof_res = await self.db.execute(select(MemberProfile).where(MemberProfile.user_id == user_id))
        if not prof_res.scalar_one_or_none():
            display = (
                user_id.split("@")[0].replace(".", " ").replace("-", " ").title()
                if "@" in user_id
                else user_id.replace("usr-", "").replace("-", " ").title()
            )
            self.db.add(
                MemberProfile(
                    user_id=user_id,
                    display_name=display or "Member",
                    eligibility_state="eligible",
                    profile_state="active",
                )
            )
            await self.db.flush()

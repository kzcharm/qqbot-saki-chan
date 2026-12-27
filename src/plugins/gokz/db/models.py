from datetime import date, datetime, timezone

from sqlalchemy import CheckConstraint, UniqueConstraint
from sqlmodel import Field, SQLModel, Column, DateTime, func


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


STEAMID64_CHECK = (
    "length(steamid) = 17 AND steamid NOT GLOB '*[^0-9]*' "
    "AND steamid BETWEEN '76561197960265729' AND '76561202255233023'"
)


class BindingCodeRedemption(SQLModel, table=True):
    __tablename__ = "bot_binding_code_redemption"
    digest: str = Field(primary_key=True, max_length=64)
    expires_at: int


class User(SQLModel, table=True):
    __tablename__ = 'qqbot_users'
    __table_args__ = (
        CheckConstraint(STEAMID64_CHECK, name="ck_qq_steamid64"),
        UniqueConstraint("steamid", name="uq_qq_steamid64"),
    )
    qid: str = Field(nullable=False, primary_key=True)
    name: str
    steamid: str = Field(nullable=False)
    mode: str = Field(nullable=False, default="kz_timer")
    created_at: datetime = Field(default_factory=datetime.now, sa_column=Column(DateTime, default=func.now(), nullable=False))
    updated_at: datetime = Field(default_factory=datetime.now, sa_column=Column(DateTime, default=func.now(), onupdate=func.now(), nullable=False))


class GroupServerSetting(SQLModel, table=True):
    """The default public server group for one QQ group chat."""

    __tablename__ = "qqbot_group_server_settings"

    group_id: str = Field(nullable=False, primary_key=True, max_length=100)
    server_group: str = Field(nullable=False, max_length=100)
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime, default=func.now(), onupdate=func.now(), nullable=False),
    )


class GroupComplimentSetting(SQLModel, table=True):
    __tablename__ = "qqbot_group_compliment_setting"

    group_id: str = Field(primary_key=True)
    is_enabled: bool


class ComplimentedRun(SQLModel, table=True):
    """A GOKZ record that has claimed its one-time voice compliment."""

    __tablename__ = "qqbot_complimented_runs"

    record_id: int = Field(nullable=False, primary_key=True)
    claimed_at: datetime = Field(
        default_factory=datetime.now,
        sa_column=Column(DateTime, default=func.now(), nullable=False),
    )


class ComplimentedNativeRun(SQLModel, table=True):
    """One-time claim for a run without a GlobalAPI integer ID."""

    __tablename__ = "qqbot_complimented_native_run"

    record_uuid: str = Field(primary_key=True)


class DailyMapAssignment(SQLModel, table=True):
    """An immutable daily-map result for one player and category."""

    __tablename__ = "qqbot_daily_map_assignments"
    __table_args__ = (
        UniqueConstraint("qid", "assignment_date", "daily_type", name="uq_daily_map_assignment"),
    )

    id: int | None = Field(default=None, primary_key=True)
    qid: str = Field(nullable=False, index=True)
    assignment_date: date = Field(nullable=False, index=True)
    daily_type: str = Field(nullable=False, max_length=20)
    mode: str = Field(nullable=False, max_length=10)
    map_id: int = Field(nullable=False)
    map_name: str = Field(nullable=False, max_length=255)
    map_tier: int = Field(nullable=False)
    points: int | None = Field(default=None)
    last_pb_at: datetime | None = Field(default=None, sa_column=Column(DateTime, nullable=True))
    nub_finishers: int = Field(nullable=False, default=0)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime, default=func.now(), nullable=False),
    )


class DailyMapCache(SQLModel, table=True):
    """Small JSON payload cache for daily-map source data, keyed by scope and kind."""

    __tablename__ = "qqbot_daily_map_cache"

    cache_key: str = Field(primary_key=True, max_length=40)
    payload: str = Field(nullable=False)
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime, default=func.now(), nullable=False),
    )


class PlatformPreference(SQLModel, table=True):
    __tablename__ = "bot_platform_preferences"
    __table_args__ = (
        CheckConstraint(STEAMID64_CHECK, name="ck_discord_steamid64"),
        UniqueConstraint("steamid", name="uq_discord_steamid64"),
    )
    account_key: str = Field(primary_key=True, max_length=128)
    steamid: str | None = Field(default=None, max_length=32)
    mode: str = Field(default="OVR", max_length=10)

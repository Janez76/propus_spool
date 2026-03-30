import pytest
from httpx import AsyncClient

from app.core.security import hash_password, generate_token_secret
from app.models import (
    User, Filament, Manufacturer, Spool, SpoolStatus, SpoolEvent, UserSession,
)
from app.models.filament import FilamentRating
from app.models.user import OAuthIdentity
from sqlalchemy import select


# ---------------------------------------------------------------------------
# Helper fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
async def source_user(db_session):
    user = User(
        email="source@example.com",
        password_hash=hash_password("password"),
        display_name="Source User",
        is_active=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def target_user(db_session):
    user = User(
        email="target@example.com",
        password_hash=hash_password("password"),
        display_name="Target User",
        is_active=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def test_filament(db_session):
    mfr = Manufacturer(name="Merge Test Manufacturer")
    db_session.add(mfr)
    await db_session.commit()
    await db_session.refresh(mfr)

    filament = Filament(
        manufacturer_id=mfr.id,
        designation="Merge Test PLA",
        type="PLA",
        diameter_mm=1.75,
    )
    db_session.add(filament)
    await db_session.commit()
    await db_session.refresh(filament)
    return filament


@pytest.fixture
async def test_status(db_session):
    result = await db_session.execute(select(SpoolStatus).where(SpoolStatus.key == "new"))
    st = result.scalar_one_or_none()
    if not st:
        st = SpoolStatus(key="new", label="New")
        db_session.add(st)
        await db_session.commit()
        await db_session.refresh(st)
    return st


@pytest.fixture
async def test_spool(db_session, test_filament, test_status):
    spool = Spool(
        filament_id=test_filament.id,
        status_id=test_status.id,
        initial_total_weight_g=1000.0,
    )
    db_session.add(spool)
    await db_session.commit()
    await db_session.refresh(spool)
    return spool


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestMergeUsers:
    @pytest.mark.asyncio
    async def test_merge_transfers_spool_events(
        self, auth_client, db_session, source_user, target_user, test_spool
    ):
        client, csrf = auth_client

        event = SpoolEvent(
            spool_id=test_spool.id,
            event_type="measurement",
            event_at=__import__("datetime").datetime.utcnow(),
            user_id=source_user.id,
            measured_weight_g=900.0,
        )
        db_session.add(event)
        await db_session.commit()
        await db_session.refresh(event)

        response = await client.post(
            f"/api/v1/admin/users/{target_user.id}/merge",
            json={"source_user_id": source_user.id},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["transferred_spool_events"] == 1

        await db_session.refresh(event)
        assert event.user_id == target_user.id

    @pytest.mark.asyncio
    async def test_merge_soft_deletes_source_user(
        self, auth_client, db_session, source_user, target_user
    ):
        client, csrf = auth_client

        response = await client.post(
            f"/api/v1/admin/users/{target_user.id}/merge",
            json={"source_user_id": source_user.id},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 200

        await db_session.refresh(source_user)
        assert source_user.deleted_at is not None
        assert source_user.is_active is False

    @pytest.mark.asyncio
    async def test_merge_transfers_ratings_without_conflict(
        self, auth_client, db_session, source_user, target_user, test_filament
    ):
        client, csrf = auth_client

        rating = FilamentRating(
            filament_id=test_filament.id,
            user_id=source_user.id,
            stars=4,
        )
        db_session.add(rating)
        await db_session.commit()
        await db_session.refresh(rating)

        response = await client.post(
            f"/api/v1/admin/users/{target_user.id}/merge",
            json={"source_user_id": source_user.id},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["transferred_ratings"] == 1

        await db_session.refresh(rating)
        assert rating.user_id == target_user.id

    @pytest.mark.asyncio
    async def test_merge_keeps_target_rating_on_conflict(
        self, auth_client, db_session, source_user, target_user, test_filament
    ):
        client, csrf = auth_client

        source_rating = FilamentRating(
            filament_id=test_filament.id,
            user_id=source_user.id,
            stars=3,
        )
        target_rating = FilamentRating(
            filament_id=test_filament.id,
            user_id=target_user.id,
            stars=5,
        )
        db_session.add_all([source_rating, target_rating])
        await db_session.commit()

        response = await client.post(
            f"/api/v1/admin/users/{target_user.id}/merge",
            json={"source_user_id": source_user.id},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 200
        data = response.json()
        # Source rating was in conflict and deleted, not transferred
        assert data["transferred_ratings"] == 0

        # Target rating must survive with original stars
        result = await db_session.execute(
            select(FilamentRating).where(
                FilamentRating.filament_id == test_filament.id,
                FilamentRating.user_id == target_user.id,
            )
        )
        kept = result.scalar_one_or_none()
        assert kept is not None
        assert kept.stars == 5

    @pytest.mark.asyncio
    async def test_merge_self_returns_400(self, auth_client, target_user):
        client, csrf = auth_client

        response = await client.post(
            f"/api/v1/admin/users/{target_user.id}/merge",
            json={"source_user_id": target_user.id},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "bad_request"

    @pytest.mark.asyncio
    async def test_merge_missing_target_returns_404(self, auth_client, source_user):
        client, csrf = auth_client

        response = await client.post(
            "/api/v1/admin/users/99999/merge",
            json={"source_user_id": source_user.id},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_merge_missing_source_returns_404(self, auth_client, target_user):
        client, csrf = auth_client

        response = await client.post(
            f"/api/v1/admin/users/{target_user.id}/merge",
            json={"source_user_id": 99999},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_merge_transfers_oauth_identities_without_conflict(
        self, auth_client, db_session, source_user, target_user
    ):
        client, csrf = auth_client

        identity = OAuthIdentity(
            user_id=source_user.id,
            provider="google",
            provider_subject="google-123",
            provider_email="source@gmail.com",
        )
        db_session.add(identity)
        await db_session.commit()
        await db_session.refresh(identity)

        response = await client.post(
            f"/api/v1/admin/users/{target_user.id}/merge",
            json={"source_user_id": source_user.id},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["transferred_oauth_identities"] == 1

        await db_session.refresh(identity)
        assert identity.user_id == target_user.id

    @pytest.mark.asyncio
    async def test_merge_skips_oauth_identity_on_provider_conflict(
        self, auth_client, db_session, source_user, target_user
    ):
        client, csrf = auth_client

        source_identity = OAuthIdentity(
            user_id=source_user.id,
            provider="github",
            provider_subject="gh-source-111",
        )
        target_identity = OAuthIdentity(
            user_id=target_user.id,
            provider="github",
            provider_subject="gh-target-222",
        )
        db_session.add_all([source_identity, target_identity])
        await db_session.commit()

        response = await client.post(
            f"/api/v1/admin/users/{target_user.id}/merge",
            json={"source_user_id": source_user.id},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["transferred_oauth_identities"] == 0

        # Target identity unchanged
        await db_session.refresh(target_identity)
        assert target_identity.user_id == target_user.id

    @pytest.mark.asyncio
    async def test_merge_requires_auth(self, client: AsyncClient, source_user, target_user):
        response = await client.post(
            f"/api/v1/admin/users/{target_user.id}/merge",
            json={"source_user_id": source_user.id},
        )
        assert response.status_code == 401

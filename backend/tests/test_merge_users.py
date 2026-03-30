import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.security import hash_password, generate_token_secret
from app.models import User, UserSession, UserRole, Role, UserApiKey, OAuthIdentity


async def _make_auth_client(client, user, db_session):
    """Return (client, csrf_token) for a given user."""
    secret = generate_token_secret()
    session = UserSession(
        user_id=user.id,
        session_token_hash=hash_password(secret),
    )
    db_session.add(session)
    await db_session.commit()
    await db_session.refresh(session)

    token = f"sess.{session.id}.{secret}"
    csrf = generate_token_secret()
    client.cookies.set("session_id", token)
    client.cookies.set("csrf_token", csrf)
    return client, csrf


class TestMergeUsers:

    @pytest.mark.asyncio
    async def test_merge_success(self, client: AsyncClient, admin_user, normal_user, db_session):
        """Merging source user into target transfers data and soft-deletes source."""
        client, csrf = await _make_auth_client(client, admin_user, db_session)

        # Add an API key to the normal_user (source) so we can verify transfer
        api_key = UserApiKey(
            user_id=normal_user.id,
            name="test-key",
            key_hash=hash_password("somekey"),
        )
        db_session.add(api_key)
        await db_session.commit()

        response = await client.post(
            f"/api/v1/admin/users/{admin_user.id}/merge",
            json={"source_user_id": normal_user.id},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 200, response.text
        data = response.json()
        assert data["id"] == admin_user.id

        # Source user should be soft-deleted
        result = await db_session.execute(select(User).where(User.id == normal_user.id))
        source = result.scalar_one()
        assert source.deleted_at is not None

        # API key should now belong to the target user
        await db_session.refresh(api_key)
        assert api_key.user_id == admin_user.id

    @pytest.mark.asyncio
    async def test_merge_self_fails(self, client: AsyncClient, admin_user, db_session):
        """Merging a user into themselves must return 400."""
        client, csrf = await _make_auth_client(client, admin_user, db_session)

        response = await client.post(
            f"/api/v1/admin/users/{admin_user.id}/merge",
            json={"source_user_id": admin_user.id},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "bad_request"

    @pytest.mark.asyncio
    async def test_merge_nonexistent_source_fails(self, client: AsyncClient, admin_user, db_session):
        """Merging with a non-existent source user must return 404."""
        client, csrf = await _make_auth_client(client, admin_user, db_session)

        response = await client.post(
            f"/api/v1/admin/users/{admin_user.id}/merge",
            json={"source_user_id": 99999},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_merge_nonexistent_target_fails(self, client: AsyncClient, admin_user, normal_user, db_session):
        """Merging into a non-existent target user must return 404."""
        client, csrf = await _make_auth_client(client, admin_user, db_session)

        response = await client.post(
            "/api/v1/admin/users/99999/merge",
            json={"source_user_id": normal_user.id},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_merge_requires_permission(self, client: AsyncClient, normal_user, admin_user, db_session):
        """Non-admin users cannot call the merge endpoint."""
        client, csrf = await _make_auth_client(client, normal_user, db_session)

        response = await client.post(
            f"/api/v1/admin/users/{admin_user.id}/merge",
            json={"source_user_id": normal_user.id},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 403

    @pytest.mark.asyncio
    async def test_merge_last_superadmin_fails(self, client: AsyncClient, admin_user, db_session):
        """Merging the last superadmin as source must return 400."""
        client, csrf = await _make_auth_client(client, admin_user, db_session)

        # Create a non-superadmin target user for the merge
        target = User(
            email="merge-target@example.com",
            password_hash=hash_password("pw"),
            is_superadmin=False,
            is_active=True,
        )
        db_session.add(target)
        await db_session.commit()
        await db_session.refresh(target)

        response = await client.post(
            f"/api/v1/admin/users/{target.id}/merge",
            json={"source_user_id": admin_user.id},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "bad_request"

    @pytest.mark.asyncio
    async def test_merge_roles_combined(self, client: AsyncClient, admin_user, db_session):
        """Roles from both users are combined in the target after merge."""
        client, csrf = await _make_auth_client(client, admin_user, db_session)

        # Create source user with a 'user' role
        source = User(
            email="source-roles@example.com",
            password_hash=hash_password("pw"),
            is_superadmin=False,
            is_active=True,
        )
        db_session.add(source)
        await db_session.commit()
        await db_session.refresh(source)

        result = await db_session.execute(select(Role).where(Role.key == "user"))
        user_role = result.scalar_one_or_none()

        if user_role:
            db_session.add(UserRole(user_id=source.id, role_id=user_role.id))
            await db_session.commit()

        response = await client.post(
            f"/api/v1/admin/users/{admin_user.id}/merge",
            json={"source_user_id": source.id},
            headers={"X-CSRF-Token": csrf},
        )

        assert response.status_code == 200
        data = response.json()
        # If source had the "user" role and admin didn't, the role should now be in target
        if user_role:
            assert "user" in data["roles"]

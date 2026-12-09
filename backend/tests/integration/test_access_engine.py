"""The SQL access engine, rule by rule (docs/security/authorization.md §4-5).

State is arranged as the superuser (no RLS); every decision is evaluated through
the application role inside an organization-scoped transaction, which is how the
API calls it. Each numbered step of the decision procedure has its own test, plus
the precedence between steps.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.engine import SessionFactory, create_session_factory
from app.db.session import scoped_transaction
from tests.integration.harness import as_superuser


@dataclass
class Org:
    engine: AsyncEngine
    sessions: SessionFactory
    org_id: uuid.UUID = field(default_factory=uuid.uuid4)
    users: dict[str, uuid.UUID] = field(default_factory=dict)
    members: dict[str, uuid.UUID] = field(default_factory=dict)

    async def sql(self, sql: str, **params: Any) -> list[Any]:
        return await as_superuser(self.engine, sql, **params)

    async def create(self) -> None:
        founder = await self.user("founder", role="owner", register=False)
        member_id = uuid.uuid4()
        async with self.engine.begin() as connection:  # the owner invariant is deferred
            await connection.execute(
                text(
                    "INSERT INTO nexus.organizations (id, slug, name, created_by) "
                    "VALUES (:o, :slug, 'Acme', :u)"
                ),
                {"o": self.org_id, "slug": f"org-{uuid.uuid4().hex[:12]}", "u": founder},
            )
            await connection.execute(
                text(
                    "INSERT INTO nexus.memberships (id, org_id, user_id, role) "
                    "VALUES (:m, :o, :u, 'owner')"
                ),
                {"m": member_id, "o": self.org_id, "u": founder},
            )
        self.members["founder"] = member_id

    async def user(self, name: str, *, role: str = "member", register: bool = True) -> uuid.UUID:
        user_id = uuid.uuid4()
        await self.sql(
            "INSERT INTO nexus.users (id, email, display_name) VALUES (:i, :e, :n)",
            i=user_id,
            e=f"{name}-{user_id.hex[:8]}@example.com",
            n=name,
        )
        self.users[name] = user_id
        if register:
            await self._membership(name, user_id, role)
        return user_id

    async def _membership(
        self, name: str, user_id: uuid.UUID, role: str, status: str = "active"
    ) -> None:
        member_id = uuid.uuid4()
        await self.sql(
            "INSERT INTO nexus.memberships (id, org_id, user_id, role, status) "
            "VALUES (:m, :o, :u, :r, :s)",
            m=member_id,
            o=self.org_id,
            u=user_id,
            r=role,
            s=status,
        )
        self.members[name] = member_id

    async def collection(self) -> uuid.UUID:
        collection_id = uuid.uuid4()
        await self.sql(
            "INSERT INTO nexus.collections (id, org_id, name, created_by) VALUES (:c, :o, :n, :u)",
            c=collection_id,
            o=self.org_id,
            n=f"c-{collection_id.hex[:8]}",
            u=self.users["founder"],
        )
        return collection_id

    async def document(
        self,
        collection_id: uuid.UUID,
        *,
        owner: str = "founder",
        classification: str = "confidential",
        inherit: bool = True,
        lifecycle: str = "active",
    ) -> uuid.UUID:
        document_id = uuid.uuid4()
        await self.sql(
            "INSERT INTO nexus.documents (id, org_id, collection_id, owner_user_id, title, "
            "classification, inherit_collection_acl, lifecycle_status) "
            "VALUES (:d, :o, :c, :u, 'Doc', CAST(:k AS nexus.classification), :i, "
            "CAST(:l AS nexus.document_lifecycle))",
            d=document_id,
            o=self.org_id,
            c=collection_id,
            u=self.users[owner],
            k=classification,
            i=inherit,
            l=lifecycle,
        )
        return document_id

    async def grant(
        self,
        *,
        document: uuid.UUID | None = None,
        collection: uuid.UUID | None = None,
        principal: str,
        permission: str = "read",
        effect: str = "allow",
        revoked: bool = False,
    ) -> None:
        kind, _, ref = principal.partition(":")
        principal_id: uuid.UUID | None
        principal_role: str | None = None
        if kind == "user":
            principal_id = self.users[ref]
        elif kind == "group":
            principal_id = self.groups[ref]
        elif kind == "department":
            principal_id = self.departments[ref]
        else:
            principal_id, principal_role = None, ref
        await self.sql(
            "INSERT INTO nexus.access_grants (id, org_id, collection_id, document_id, "
            "principal_type, principal_id, principal_role, permission, effect, created_by, "
            "revoked_at, revoked_by) VALUES (:id, :o, :c, :d, CAST(:pt AS nexus.principal_type), "
            ":pi, CAST(:pr AS nexus.org_role), CAST(:perm AS nexus.permission), "
            "CAST(:e AS nexus.grant_effect), :by, "
            "CASE WHEN :rev THEN now() END, CASE WHEN :rev THEN CAST(:by AS uuid) END)",
            id=uuid.uuid4(),
            o=self.org_id,
            c=collection,
            d=document,
            pt=kind,
            pi=principal_id,
            pr=principal_role,
            perm=permission,
            e=effect,
            by=self.users["founder"],
            rev=revoked,
        )

    groups: dict[str, uuid.UUID] = field(default_factory=dict)
    departments: dict[str, uuid.UUID] = field(default_factory=dict)

    async def group(self, name: str, *members: str) -> None:
        group_id = uuid.uuid4()
        await self.sql(
            "INSERT INTO nexus.groups (id, org_id, name) VALUES (:g, :o, :n)",
            g=group_id,
            o=self.org_id,
            n=name,
        )
        self.groups[name] = group_id
        for member in members:
            await self.sql(
                "INSERT INTO nexus.group_members (org_id, group_id, membership_id) "
                "VALUES (:o, :g, :m)",
                o=self.org_id,
                g=group_id,
                m=self.members[member],
            )

    async def department(self, name: str, *members: str) -> None:
        department_id = uuid.uuid4()
        await self.sql(
            "INSERT INTO nexus.departments (id, org_id, name) VALUES (:d, :o, :n)",
            d=department_id,
            o=self.org_id,
            n=name,
        )
        self.departments[name] = department_id
        for member in members:
            await self.sql(
                "UPDATE nexus.memberships SET department_id = :d WHERE id = :m",
                d=department_id,
                m=self.members[member],
            )

    async def elevate(
        self,
        document: uuid.UUID | None,
        user: str,
        *,
        collection: uuid.UUID | None = None,
        expires: str = "1 hour",
        revoked: bool = False,
    ) -> None:
        await self.sql(
            "INSERT INTO nexus.access_elevations (id, org_id, user_id, collection_id, document_id, "
            "reason, granted_at, expires_at, revoked_at, revoked_by) VALUES (:id, :o, :u, :c, :d, "
            "'break glass for audit', now() - interval '2 hours', "
            "now() - interval '2 hours' + CAST(CAST(:exp AS text) AS interval), "
            "CASE WHEN :rev THEN now() END, CASE WHEN :rev THEN CAST(:by AS uuid) END)",
            id=uuid.uuid4(),
            o=self.org_id,
            u=self.users[user],
            c=collection,
            d=document,
            exp=expires,
            rev=revoked,
            by=self.users["founder"],
        )

    async def decide(
        self, user: str, document: uuid.UUID, permission: str = "read"
    ) -> tuple[bool, int, bool]:
        async with scoped_transaction(
            self.sessions, user_id=self.users[user], org_id=self.org_id
        ) as session:
            row = (
                await session.execute(
                    text(
                        "SELECT allowed, step, via_elevation FROM nexus.document_decision("
                        "CAST(:u AS uuid), CAST(:d AS uuid), CAST(:p AS nexus.permission))"
                    ),
                    {"u": self.users[user], "d": document, "p": permission},
                )
            ).one()
            wrapped = (
                await session.execute(
                    text(f"SELECT nexus.can_{permission}(CAST(:u AS uuid), CAST(:d AS uuid))"),
                    {"u": self.users[user], "d": document},
                )
            ).scalar_one()
            assert wrapped == row.allowed  # the wrappers agree with the explained decision
            return bool(row.allowed), int(row.step), bool(row.via_elevation)

    async def collection_decide(self, user: str, collection: uuid.UUID, permission: str) -> bool:
        async with scoped_transaction(
            self.sessions, user_id=self.users[user], org_id=self.org_id
        ) as session:
            return bool(
                (
                    await session.execute(
                        text(
                            f"SELECT nexus.can_{permission}_collection("
                            "CAST(:u AS uuid), CAST(:c AS uuid))"
                        ),
                        {"u": self.users[user], "c": collection},
                    )
                ).scalar_one()
            )

    async def authorized_versions(self, user: str) -> set[uuid.UUID]:
        async with scoped_transaction(
            self.sessions, user_id=self.users[user], org_id=self.org_id
        ) as session:
            rows = await session.execute(
                text("SELECT version_id FROM nexus.authorized_versions(:u, :o)"),
                {"u": self.users[user], "o": self.org_id},
            )
            return {row.version_id for row in rows}

    async def epoch(self) -> int:
        rows = await self.sql(
            "SELECT acl_epoch FROM nexus.organizations WHERE id = :o", o=self.org_id
        )
        return int(rows[0].acl_epoch)

    async def version(
        self, document: uuid.UUID, status: str = "completed", *, current: bool = True, n: int = 1
    ) -> uuid.UUID:
        version_id = uuid.uuid4()
        await self.sql(
            "INSERT INTO nexus.document_versions (id, org_id, document_id, version_no, "
            "storage_key, original_filename, detected_format, detected_mime, size_bytes, sha256, "
            "processing_status, uploaded_by) VALUES (:v, :o, :d, :n, :k, 'a.pdf', 'pdf', "
            "'application/pdf', 10, decode(repeat('ab', 32), 'hex'), "
            "CAST(:s AS nexus.processing_status), :u)",
            v=version_id,
            o=self.org_id,
            d=document,
            n=n,
            k=f"k/{version_id}",
            s=status,
            u=self.users["founder"],
        )
        if current:
            await self.sql(
                "UPDATE nexus.documents SET current_version_id = :v WHERE id = :d",
                v=version_id,
                d=document,
            )
        return version_id


@pytest.fixture
async def org(superuser_engine: AsyncEngine, api_engine: AsyncEngine) -> Org:
    sessions = create_session_factory(api_engine)
    organization = Org(engine=superuser_engine, sessions=sessions)
    await organization.create()
    await organization.user("admin", role="admin")
    await organization.user("manager", role="manager")
    await organization.user("alice")
    await organization.user("bob")
    await organization.user("viewer", role="viewer")
    return organization


# --- step 1: membership ----------------------------------------------------------


async def test_step1_non_member_is_denied(org: Org) -> None:
    await org.user("outsider", register=False)
    document = await org.document(await org.collection(), classification="public")
    # The outsider is a user of the platform but not of this organization.
    assert await org.decide("outsider", document) == (False, 1, False)


async def test_step1_suspended_member_is_denied_even_for_public_content(org: Org) -> None:
    await org.sql(
        "UPDATE nexus.memberships SET status = 'suspended' WHERE id = :m", m=org.members["alice"]
    )
    document = await org.document(await org.collection(), classification="public")
    assert await org.decide("alice", document) == (False, 1, False)


# --- step 2: lifecycle ------------------------------------------------------------


@pytest.mark.parametrize("lifecycle", ["archived", "deleting", "deleted"])
async def test_step2_inactive_documents_are_never_readable_not_even_by_the_owner(
    org: Org, lifecycle: str
) -> None:
    document = await org.document(
        await org.collection(), owner="alice", classification="public", lifecycle=lifecycle
    )
    assert await org.decide("alice", document) == (False, 2, False)
    assert (await org.decide("alice", document, "contribute"))[0] is False


async def test_step2_archived_documents_stay_manageable_deleting_ones_do_not(org: Org) -> None:
    archived = await org.document(await org.collection(), lifecycle="archived")
    deleting = await org.document(await org.collection(), lifecycle="deleting")
    assert (await org.decide("admin", archived, "manage"))[0] is True
    assert (await org.decide("admin", deleting, "manage"))[0] is False


async def test_step2_viewers_cannot_contribute_or_manage_even_when_granted(org: Org) -> None:
    collection = await org.collection()
    document = await org.document(collection, classification="public")
    # Rows the API refuses to create; the engine must still ignore them.
    await org.grant(document=document, principal="user:viewer", permission="contribute")
    await org.grant(document=document, principal="user:viewer", permission="manage")
    assert (await org.decide("viewer", document, "read"))[0] is True
    assert (await org.decide("viewer", document, "contribute"))[0] is False
    assert (await org.decide("viewer", document, "manage"))[0] is False


# --- step 3: explicit deny --------------------------------------------------------


async def test_step3_deny_on_user_beats_allow_on_group_az08(org: Org) -> None:
    await org.group("hr", "alice")
    document = await org.document(await org.collection())
    await org.grant(document=document, principal="group:hr")
    assert (await org.decide("alice", document))[:2] == (True, 6)
    await org.grant(document=document, principal="user:alice", effect="deny")
    assert (await org.decide("alice", document))[:2] == (False, 3)


async def test_step3_deny_on_collection_applies_only_when_document_inherits(org: Org) -> None:
    collection = await org.collection()
    inheriting = await org.document(collection, classification="internal")
    standalone = await org.document(collection, classification="internal", inherit=False)
    await org.grant(collection=collection, principal="user:alice", effect="deny")
    assert (await org.decide("alice", inheriting))[:2] == (False, 3)
    assert (await org.decide("alice", standalone))[:2] == (True, 8)


@pytest.mark.parametrize(
    ("principal", "setup"),
    [("department:legal", "department"), ("role:member", "role"), ("group:g", "group")],
)
async def test_step3_deny_matches_every_principal_type(
    org: Org, principal: str, setup: str
) -> None:
    if setup == "department":
        await org.department("legal", "alice")
    if setup == "group":
        await org.group("g", "alice")
    document = await org.document(await org.collection(), classification="public")
    await org.grant(document=document, principal=principal, effect="deny")
    assert (await org.decide("alice", document))[:2] == (False, 3)
    assert (await org.decide("manager", document))[0] is True  # a principal the deny misses


async def test_step3_revoked_deny_no_longer_applies(org: Org) -> None:
    document = await org.document(await org.collection(), classification="internal")
    await org.grant(document=document, principal="user:alice", effect="deny", revoked=True)
    assert (await org.decide("alice", document))[:2] == (True, 8)


async def test_step3_deny_is_per_permission(org: Org) -> None:
    document = await org.document(await org.collection(), owner="alice", classification="public")
    await org.grant(document=document, principal="user:alice", permission="manage", effect="deny")
    assert (await org.decide("alice", document, "read"))[0] is True
    assert (await org.decide("alice", document, "manage"))[0] is False


# --- step 4: elevation -------------------------------------------------------------


async def test_admin_without_grant_cannot_read_confidential_content_az05(org: Org) -> None:
    document = await org.document(await org.collection(), classification="confidential")
    assert await org.decide("admin", document) == (False, 9, False)
    assert await org.decide("founder", document) == (True, 5, False)  # founder owns it


async def test_step4_elevation_allows_read_and_is_tagged_az06(org: Org) -> None:
    document = await org.document(await org.collection(), classification="restricted")
    await org.elevate(document, "admin", expires="3 hours")
    assert await org.decide("admin", document) == (True, 4, True)


async def test_step4_elevation_on_collection_covers_its_documents(org: Org) -> None:
    collection = await org.collection()
    document = await org.document(collection, classification="restricted")
    await org.elevate(None, "admin", collection=collection, expires="3 hours")
    assert await org.decide("admin", document) == (True, 4, True)


async def test_step4_expired_elevation_stops_working_without_any_job_az07(org: Org) -> None:
    document = await org.document(await org.collection(), classification="restricted")
    await org.elevate(document, "admin", expires="1 hour")  # granted 2 h ago: already over
    assert await org.decide("admin", document) == (False, 9, False)


async def test_step4_revoked_elevation_does_not_apply(org: Org) -> None:
    document = await org.document(await org.collection(), classification="restricted")
    await org.elevate(document, "admin", expires="3 hours", revoked=True)
    assert (await org.decide("admin", document))[0] is False


async def test_step4_explicit_deny_still_beats_elevation(org: Org) -> None:
    document = await org.document(await org.collection(), classification="restricted")
    await org.elevate(document, "admin", expires="3 hours")
    await org.grant(document=document, principal="user:admin", effect="deny")
    assert await org.decide("admin", document) == (False, 3, False)


async def test_step4_elevation_is_ignored_once_the_user_is_no_longer_an_admin(org: Org) -> None:
    document = await org.document(await org.collection(), classification="restricted")
    await org.elevate(document, "admin", expires="3 hours")
    await org.sql(
        "UPDATE nexus.memberships SET role = 'member' WHERE id = :m", m=org.members["admin"]
    )
    assert (await org.decide("admin", document))[0] is False


async def test_step4_elevation_is_not_available_to_other_roles(org: Org) -> None:
    document = await org.document(await org.collection(), classification="restricted")
    await org.elevate(document, "manager", expires="3 hours")  # a row the API would refuse
    assert (await org.decide("manager", document))[0] is False


async def test_elevation_duration_is_capped_at_24_hours_by_the_database(org: Org) -> None:
    document = await org.document(await org.collection())
    with pytest.raises(Exception, match="access_elevations_duration"):
        await org.elevate(document, "admin", expires="25 hours")


# --- step 5: owner -----------------------------------------------------------------


async def test_step5_document_owner_reads_even_restricted_content(org: Org) -> None:
    document = await org.document(
        await org.collection(), owner="alice", classification="restricted"
    )
    assert await org.decide("alice", document) == (True, 5, False)
    assert (await org.decide("bob", document))[0] is False


# --- step 6: document grants ---------------------------------------------------------


@pytest.mark.parametrize("principal", ["user:alice", "group:g", "department:d", "role:member"])
async def test_step6_document_allow_matches_every_principal_type(org: Org, principal: str) -> None:
    await org.group("g", "alice")
    await org.department("d", "alice")
    document = await org.document(await org.collection(), classification="restricted")
    assert (await org.decide("alice", document))[0] is False
    await org.grant(document=document, principal=principal)
    assert (await org.decide("alice", document))[:2] == (True, 6)
    assert (await org.decide("bob", document))[0] is (principal == "role:member")


async def test_step6_revoked_allow_no_longer_applies(org: Org) -> None:
    document = await org.document(await org.collection(), classification="restricted")
    await org.grant(document=document, principal="user:alice", revoked=True)
    assert (await org.decide("alice", document))[0] is False


async def test_step6_grants_are_per_permission(org: Org) -> None:
    document = await org.document(await org.collection(), classification="confidential")
    await org.grant(document=document, principal="user:alice", permission="contribute")
    assert (await org.decide("alice", document, "contribute"))[:2] == (True, 6)
    assert (await org.decide("alice", document, "read"))[0] is False
    assert (await org.decide("alice", document, "manage"))[0] is False


# --- step 7: inherited collection grants ----------------------------------------------


async def test_step7_collection_allow_is_inherited_by_confidential_documents(org: Org) -> None:
    collection = await org.collection()
    document = await org.document(collection, classification="confidential")
    await org.grant(collection=collection, principal="user:alice")
    assert (await org.decide("alice", document))[:2] == (True, 7)


async def test_step7_restricted_documents_ignore_collection_grants_az09(org: Org) -> None:
    collection = await org.collection()
    document = await org.document(collection, classification="restricted")
    await org.grant(collection=collection, principal="user:alice")
    assert (await org.decide("alice", document))[:2] == (False, 9)


async def test_step7_documents_that_do_not_inherit_ignore_collection_grants(org: Org) -> None:
    collection = await org.collection()
    document = await org.document(collection, classification="confidential", inherit=False)
    await org.grant(collection=collection, principal="user:alice")
    assert (await org.decide("alice", document))[:2] == (False, 9)


# --- step 8 and 9: classification defaults and default deny ---------------------------


@pytest.mark.parametrize(
    ("classification", "expected"),
    [("public", True), ("internal", True), ("confidential", False), ("restricted", False)],
)
async def test_step8_classification_default_for_every_member_role(
    org: Org, classification: str, expected: bool
) -> None:
    document = await org.document(await org.collection(), classification=classification)
    for name in ("alice", "viewer", "manager"):
        assert (await org.decide(name, document))[0] is expected
    expected_step = 8 if expected else 9
    assert (await org.decide("alice", document))[1] == expected_step


async def test_classification_never_grants_contribute_or_manage(org: Org) -> None:
    document = await org.document(await org.collection(), classification="public")
    assert (await org.decide("alice", document, "contribute"))[:2] == (False, 9)
    assert (await org.decide("alice", document, "manage"))[:2] == (False, 9)


# --- manage and contribute -----------------------------------------------------------


async def test_owners_and_admins_manage_every_document_but_manage_deny_does_not_bind_them(
    org: Org,
) -> None:
    document = await org.document(await org.collection(), classification="restricted")
    await org.grant(document=document, principal="role:admin", permission="manage", effect="deny")
    assert (await org.decide("admin", document, "manage"))[0] is True
    assert (await org.decide("founder", document, "manage"))[0] is True
    assert (await org.decide("manager", document, "manage"))[0] is False


async def test_document_owner_manages_and_contributes_to_their_own_document(org: Org) -> None:
    document = await org.document(await org.collection(), owner="alice")
    assert (await org.decide("alice", document, "manage"))[0] is True
    assert (await org.decide("alice", document, "contribute"))[0] is True
    assert (await org.decide("bob", document, "manage"))[0] is False


async def test_collection_manager_manages_inheriting_documents_only(org: Org) -> None:
    collection = await org.collection()
    inheriting = await org.document(collection, classification="confidential")
    restricted = await org.document(collection, classification="restricted")
    await org.grant(collection=collection, principal="user:manager", permission="manage")
    assert (await org.decide("manager", inheriting, "manage"))[:2] == (True, 7)
    assert (await org.decide("manager", restricted, "manage"))[0] is False
    # managing is not reading (permissions are independent)
    assert (await org.decide("manager", inheriting, "read"))[0] is False


async def test_admin_can_manage_but_not_read_confidential_content(org: Org) -> None:
    document = await org.document(await org.collection(), classification="confidential")
    assert (await org.decide("admin", document, "manage"))[0] is True
    assert (await org.decide("admin", document, "read"))[0] is False


async def test_collection_decisions(org: Org) -> None:
    collection = await org.collection()
    assert await org.collection_decide("admin", collection, "manage") is True
    assert await org.collection_decide("alice", collection, "manage") is False
    assert await org.collection_decide("alice", collection, "contribute") is False
    await org.grant(collection=collection, principal="user:alice", permission="contribute")
    await org.grant(collection=collection, principal="user:manager", permission="manage")
    assert await org.collection_decide("alice", collection, "contribute") is True
    assert await org.collection_decide("manager", collection, "manage") is True
    await org.grant(
        collection=collection, principal="user:alice", permission="contribute", effect="deny"
    )
    assert await org.collection_decide("alice", collection, "contribute") is False
    assert await org.collection_decide("viewer", collection, "contribute") is False
    await org.sql("UPDATE nexus.collections SET archived_at = now() WHERE id = :c", c=collection)
    assert await org.collection_decide("manager", collection, "contribute") is False


# --- the authorized version set --------------------------------------------------------


async def test_authorized_versions_contain_only_completed_current_readable_versions(
    org: Org,
) -> None:
    collection = await org.collection()
    readable = await org.document(collection, classification="internal")
    secret = await org.document(collection, classification="confidential")
    pending = await org.document(collection, classification="internal")
    archived = await org.document(collection, classification="internal")
    readable_version = await org.version(readable)
    await org.version(secret)
    await org.version(pending, status="extracting")
    await org.version(archived)
    await org.sql(
        "UPDATE nexus.documents SET lifecycle_status = 'archived' WHERE id = :d", d=archived
    )
    assert await org.authorized_versions("alice") == {readable_version}  # AZ-03, AZ-12


async def test_incomplete_new_version_never_replaces_the_served_one_az13(org: Org) -> None:
    document = await org.document(await org.collection(), classification="internal")
    served = await org.version(document)
    await org.version(document, status="embedding", current=False, n=2)
    assert await org.authorized_versions("alice") == {served}


async def test_authorized_versions_follow_revocation_immediately(org: Org) -> None:
    document = await org.document(await org.collection(), classification="restricted")
    version = await org.version(document)
    await org.grant(document=document, principal="user:alice")
    assert await org.authorized_versions("alice") == {version}
    await org.sql(
        "UPDATE nexus.access_grants SET revoked_at = now(), revoked_by = :u", u=org.users["founder"]
    )
    assert await org.authorized_versions("alice") == set()


async def test_authorized_versions_are_scoped_to_the_requested_organization(org: Org) -> None:
    other = Org(engine=org.engine, sessions=org.sessions)
    await other.create()
    await other.user("alice")
    document = await other.document(await other.collection(), classification="public")
    await other.version(document)
    # Alice of org A asks for org B's set under org A's context: nothing, via RLS.
    async with scoped_transaction(
        org.sessions, user_id=org.users["alice"], org_id=org.org_id
    ) as session:
        rows = await session.execute(
            text("SELECT version_id FROM nexus.authorized_versions(:u, :o)"),
            {"u": other.users["alice"], "o": other.org_id},
        )
        assert rows.all() == []


# --- acl_epoch is bumped by the database in the same transaction ---------------------------


async def test_acl_epoch_is_bumped_for_every_access_affecting_change(org: Org) -> None:
    collection = await org.collection()
    document = await org.document(collection)
    changes: list[tuple[str, Callable[[], Awaitable[Any]]]] = [
        ("grant", lambda: org.grant(document=document, principal="user:alice")),
        (
            "revoke",
            lambda: org.sql(
                "UPDATE nexus.access_grants SET revoked_at = now(), revoked_by = :u",
                u=org.users["founder"],
            ),
        ),
        ("elevation", lambda: org.elevate(document, "admin", expires="3 hours")),
        ("group", lambda: org.group("g", "alice")),
        (
            "role",
            lambda: org.sql(
                "UPDATE nexus.memberships SET role = 'viewer' WHERE id = :m", m=org.members["bob"]
            ),
        ),
        (
            "classification",
            lambda: org.sql(
                "UPDATE nexus.documents SET classification = 'public' WHERE id = :d", d=document
            ),
        ),
        (
            "archive",
            lambda: org.sql(
                "UPDATE nexus.documents SET lifecycle_status = 'archived' WHERE id = :d", d=document
            ),
        ),
        ("new document", lambda: org.document(collection)),
    ]
    for name, change in changes:
        before = await org.epoch()
        await change()
        assert await org.epoch() > before, name


async def test_acl_epoch_is_bumped_when_a_version_completes(org: Org) -> None:
    document = await org.document(await org.collection())
    version = await org.version(document, status="extracting")
    before = await org.epoch()
    await org.sql(
        "UPDATE nexus.document_versions SET processing_status = 'completed' WHERE id = :v",
        v=version,
    )
    assert await org.epoch() > before


async def test_unrelated_updates_do_not_bump_acl_epoch(org: Org) -> None:
    document = await org.document(await org.collection())
    before = await org.epoch()
    await org.sql(
        "UPDATE nexus.documents SET title = 'Renamed', tags = '{a}' WHERE id = :d", d=document
    )
    assert await org.epoch() == before


# --- structural invariants -----------------------------------------------------------------


async def test_current_version_must_belong_to_the_same_document(org: Org) -> None:
    collection = await org.collection()
    first = await org.document(collection)
    second = await org.document(collection)
    foreign = await org.version(second, current=False)
    with pytest.raises(Exception, match="documents_current_version"):
        await org.sql(
            "UPDATE nexus.documents SET current_version_id = :v WHERE id = :d", v=foreign, d=first
        )


async def test_duplicate_active_grants_are_rejected_but_revoked_history_is_kept(org: Org) -> None:
    document = await org.document(await org.collection())
    await org.grant(document=document, principal="user:alice")
    with pytest.raises(Exception, match="access_grants_active_principal_key"):
        await org.grant(document=document, principal="user:alice")
    await org.grant(document=document, principal="role:member")
    with pytest.raises(Exception, match="access_grants_active_role_key"):
        await org.grant(document=document, principal="role:member")
    await org.grant(document=document, principal="user:bob", revoked=True)
    await org.grant(document=document, principal="user:bob", revoked=True)  # history may repeat
    await org.grant(document=document, principal="user:bob")


async def test_tenant_tables_enforce_rls_for_the_new_tables(org: Org) -> None:
    other = Org(engine=org.engine, sessions=org.sessions)
    await other.create()
    document = await other.document(await other.collection())
    await other.grant(document=document, principal="role:member")
    async with scoped_transaction(
        org.sessions, user_id=org.users["alice"], org_id=org.org_id
    ) as session:
        for table in ("collections", "documents", "access_grants", "document_versions", "jobs"):
            rows = await session.execute(
                text(f"SELECT 1 FROM nexus.{table} WHERE org_id = :o"),  # noqa: S608
                {"o": other.org_id},
            )
            assert rows.all() == [], table

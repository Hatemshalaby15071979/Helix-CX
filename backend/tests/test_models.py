"""Tests for database models."""

from sqlalchemy import select

from app.models import Customer, Document, Permission, Role, Tenant, User
from app.models.role import permission_roles_table


class TestTenantModel:
    """Tests for Tenant model."""

    async def test_tenant_create(self, db_session, tenant_data):
        """Test tenant creation."""
        tenant = Tenant(**tenant_data)
        db_session.add(tenant)
        await db_session.commit()
        await db_session.refresh(tenant)

        assert tenant.id is not None
        assert tenant.name == "Test Organization"
        assert tenant.is_active is True
        assert tenant.created_at is not None

    async def test_tenant_query(self, db_session, test_tenant: Tenant):
        """Test tenant query."""
        result = await db_session.execute(select(Tenant).where(Tenant.id == test_tenant.id))
        tenant = result.scalar_one()
        assert tenant.name == "Test Tenant"


class TestRoleModel:
    """Tests for Role model."""

    def test_role_definitions_exist(self):
        """Test that all 8 role definitions exist."""
        expected_roles = {
            "superadmin",
            "admin",
            "manager",
            "supervisor",
            "agent",
            "kbase",
            "auditor",
            "viewer",
        }
        assert set(Role.ROLES.keys()) == expected_roles

    async def test_role_create(self, db_session, test_roles):
        """Test role creation."""
        assert "admin" in test_roles
        assert test_roles["admin"].hierarchy == 90

    async def test_role_hierarchy(self, db_session):
        """Test role hierarchy ordering matches defined values."""
        # Roles should be ordered by hierarchy (highest to lowest)
        # Note: ROLES dict is NOT ordered by hierarchy - test verifies values are correctly assigned
        expected_hierarchies = {
            "superadmin": 100,
            "admin": 90,
            "manager": 80,
            "supervisor": 70,
            "kbase": 60,
            "agent": 50,
            "auditor": 40,
            "viewer": 10,
        }
        for role_name, expected_hierarchy in expected_hierarchies.items():
            assert Role.ROLES[role_name]["hierarchy"] == expected_hierarchy


class TestUserModel:
    """Tests for User model."""

    async def test_user_create(self, db_session, test_tenant: Tenant):
        """Test user creation."""
        user = User(
            email="newuser@test.com",
            full_name="New User",
            password_hash="hashed_password",
            tenant_id=test_tenant.id,
        )
        db_session.add(user)
        await db_session.commit()
        await db_session.refresh(user)

        assert user.id is not None
        assert user.email == "newuser@test.com"
        assert user.is_active is True
        assert user.is_verified is False

    async def test_user_role_assignment(self, db_session, test_user: User, test_roles):
        """Test user role assignment."""
        await db_session.refresh(test_user)
        assert test_roles["admin"] in test_user.roles

    async def test_user_to_dict(self, db_session, test_user: User):
        """Test user to_dict method."""
        result = test_user.to_dict()
        assert isinstance(result, dict)
        assert "id" in result
        assert "email" in result


class TestCustomerModel:
    """Tests for Customer model."""

    async def test_customer_create(self, db_session, test_tenant: Tenant):
        """Test customer creation."""
        customer = Customer(
            tenant_id=test_tenant.id,
            name="Customer Name",
            email="customer@example.com",
            phone="+1234567890",
            customer_type="individual",
        )
        db_session.add(customer)
        await db_session.commit()
        await db_session.refresh(customer)

        assert customer.id is not None
        assert customer.name == "Customer Name"
        assert customer.is_active is True

    async def test_customer_to_dict(self, db_session, test_customer: Customer):
        """Test customer to_dict method."""
        result = test_customer.to_dict()
        assert isinstance(result, dict)
        assert "id" in result
        assert "name" in result


class TestDocumentModel:
    """Tests for Document model."""

    async def test_document_create(self, db_session, test_tenant: Tenant):
        """Test document creation with Arabic content."""
        doc = Document(
            tenant_id=test_tenant.id,
            title="Test Document",
            title_ar="وثيقة اختبار",
            content="English content",
            content_ar="محتوى عربي",
            language="ar",
        )
        db_session.add(doc)
        await db_session.commit()
        await db_session.refresh(doc)

        assert doc.id is not None
        assert doc.title == "Test Document"
        assert doc.title_ar == "وثيقة اختبار"

    async def test_document_chunk_create(self, db_session, test_document: Document, test_tenant):
        """Test document chunk creation."""
        from app.models import DocumentChunk

        chunk = DocumentChunk(
            document_id=test_document.id,
            tenant_id=test_tenant.id,
            chunk_index=0,
            text="First chunk content",
            text_ar="محتوى الكتلة الأولى",
            chunk_size=512,
        )
        db_session.add(chunk)
        await db_session.commit()
        await db_session.refresh(chunk)

        assert chunk.id is not None
        assert chunk.chunk_index == 0


class TestRBACRelationships:
    """Tests for RBAC relationships."""

    async def test_user_roles_relationship(self, db_session, test_user: User):
        """Test User <-> Role many-to-many relationship."""
        await db_session.refresh(test_user)
        assert len(test_user.roles) >= 1

    async def test_role_users_relationship(self, db_session, test_roles):
        """Test Role <-> User many-to-many relationship."""

        await db_session.refresh(test_roles["admin"])
        assert len(test_roles["admin"].users) >= 1

    async def test_permission_roles_relationship(self, db_session, test_roles):
        """Test Permission <-> Role relationship."""
        from sqlalchemy import insert

        # Create a permission
        perm = Permission(
            name="customer_read",
            resource="customer",
            action="read",
            description="Read customer data",
        )
        db_session.add(perm)
        await db_session.commit()

        # Get admin role - query fresh within this session
        admin_role = test_roles["admin"]
        result = await db_session.execute(select(Role).where(Role.id == admin_role.id))
        admin_role = result.scalar_one()

        # Add permission via association table to avoid lazy loading issues
        await db_session.execute(
            insert(permission_roles_table).values(permission_id=perm.id, role_id=admin_role.id)
        )
        await db_session.commit()

        # Verify the relationship
        result = await db_session.execute(
            select(Permission)
            .join(permission_roles_table, Permission.id == permission_roles_table.c.permission_id)
            .where(permission_roles_table.c.role_id == admin_role.id)
        )
        perms = result.scalars().all()
        assert perm in perms

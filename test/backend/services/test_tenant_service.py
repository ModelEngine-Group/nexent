# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import sys
import os
import importlib.machinery
import types
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../.."))

import pytest
from unittest.mock import AsyncMock, patch, MagicMock

# Mock external dependencies before importing
sys.modules['psycopg2'] = MagicMock()
boto3_module = types.ModuleType("boto3")
boto3_module.client = MagicMock()
boto3_module.resource = MagicMock()
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
sys.modules['boto3'] = boto3_module

# Patch storage factory and MinIO config validation to avoid errors during initialization
# These patches must be started before any imports that use MinioClient
storage_client_mock = MagicMock()
minio_client_mock = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config',
      return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate',
      lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient',
      return_value=minio_client_mock).start()

from contracts.errors.exceptions import (
    ForbiddenError,
    NotFoundException,
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
    TenantResourceLimitError,
    ValidationError,
)
from management.services.permission.identity.tenants import (
    _delete_skills_for_tenant,
    get_tenant_info,
    get_tenant_info_for_user,
    get_tenants_paginated,
    get_tenants_paginated_for_user,
    create_tenant,
    update_tenant_info,
    update_tenant_info_for_user,
    delete_tenant,
    check_tenant_name_exists
)


class TestTenantAuthorization:
    """Test tenant role and scope enforcement."""

    def test_su_can_list_all_tenants(self):
        with patch(
            "management.services.permission.identity.tenants.get_tenants_paginated",
            return_value={"data": [], "total": 0},
        ) as mock_list:
            result = get_tenants_paginated_for_user(requester_role="SU")

        assert result == {"data": [], "total": 0}
        mock_list.assert_called_once_with(page=1, page_size=20)

    @pytest.mark.parametrize("role", ["ADMIN", "DEV", "USER"])
    def test_non_su_cannot_list_tenants(self, role):
        with pytest.raises(ForbiddenError, match="super administrators"):
            get_tenants_paginated_for_user(requester_role=role)

    def test_non_su_can_only_read_own_tenant(self):
        with patch(
            "management.services.permission.identity.tenants.get_tenant_info",
            return_value={"tenant_id": "tenant-1"},
        ) as mock_get:
            result = get_tenant_info_for_user(
                "tenant-1",
                requester_tenant_id="tenant-1",
                requester_role="USER",
            )

        assert result == {"tenant_id": "tenant-1"}
        mock_get.assert_called_once_with("tenant-1")

    def test_non_su_cannot_read_other_tenant(self):
        with pytest.raises(ForbiddenError, match="access this tenant"):
            get_tenant_info_for_user(
                "tenant-2",
                requester_tenant_id="tenant-1",
                requester_role="ADMIN",
            )


@pytest.fixture
def service_mocks():
    """Create mocks for service layer dependencies"""
    with patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_single_config, \
            patch('management.services.permission.identity.tenants.insert_config') as mock_insert_config, \
            patch('management.services.permission.identity.tenants.create_tenant_with_default_group') as mock_create_tenant_with_default_group, \
            patch('management.services.permission.identity.tenants.update_config_by_tenant_config_id') as mock_update_config, \
            patch('management.services.permission.identity.tenants.get_all_tenant_ids') as mock_get_all_tenant_ids, \
            patch('management.services.permission.identity.tenants.tenant_exists', return_value=True) as mock_tenant_exists, \
            patch('management.services.permission.identity.tenants.get_existing_tenant_ids', side_effect=lambda ids: list(ids)) as mock_get_existing_tenant_ids:

        yield {
            'get_single_config_info': mock_get_single_config,
            'insert_config': mock_insert_config,
            'create_tenant_with_default_group': mock_create_tenant_with_default_group,
            'update_config_by_tenant_config_id': mock_update_config,
            'get_all_tenant_ids': mock_get_all_tenant_ids,
            'tenant_exists': mock_tenant_exists,
            'get_existing_tenant_ids': mock_get_existing_tenant_ids
        }


class TestGetTenantInfo:
    """Test cases for get_tenant_info function"""

    def test_get_tenant_info_success(self, service_mocks):
        """Test successfully retrieving tenant information"""
        # Setup
        tenant_id = "test_tenant_id"
        expected_name = "Test Tenant"
        expected_group_id = "group-123"

        # Mock config functions
        service_mocks['get_single_config_info'].side_effect = [
            {"config_value": expected_name},  # TENANT_NAME
            {"config_value": expected_group_id}  # DEFAULT_GROUP_ID
        ]

        # Execute
        result = get_tenant_info(tenant_id)

        # Assert
        assert result["tenant_id"] == tenant_id
        assert result["tenant_name"] == expected_name
        assert result["default_group_id"] == expected_group_id

        # Verify calls
        service_mocks['get_single_config_info'].assert_any_call(
            tenant_id, "TENANT_NAME")
        service_mocks['get_single_config_info'].assert_any_call(
            tenant_id, "DEFAULT_GROUP_ID")

    def test_get_tenant_info_ignores_virtual_default_tenant(self, service_mocks):
        """Virtual default tenant should not be materialized as a managed tenant."""
        from contracts.constants.constants import DEFAULT_TENANT_ID

        result = get_tenant_info(DEFAULT_TENANT_ID)

        assert result == {}
        service_mocks['get_single_config_info'].assert_not_called()
        service_mocks['insert_config'].assert_not_called()

    def test_get_tenant_info_name_not_found(self, service_mocks):
        """A missing name row yields an empty name; the read stays side-effect free."""
        # Setup
        tenant_id = "test_tenant_id"

        # Mock config functions
        service_mocks['get_single_config_info'].side_effect = [
            {},                    # TENANT_NAME (not found)
            {"config_value": "group-123"}  # DEFAULT_GROUP_ID
        ]

        # Execute
        result = get_tenant_info(tenant_id)

        # Assert - empty name, no write-back (read path must stay read-only)
        assert result["tenant_id"] == tenant_id
        assert result["tenant_name"] == ""
        assert result["default_group_id"] == "group-123"

        # Verify no config is auto-created on read
        service_mocks['insert_config'].assert_not_called()

    def test_get_tenant_info_with_empty_group_id(self, service_mocks):
        """Test get_tenant_info when default group ID is empty"""
        # Setup
        tenant_id = "test_tenant_id"
        expected_name = "Test Tenant"

        # Mock config functions
        service_mocks['get_single_config_info'].side_effect = [
            {"config_value": expected_name},  # TENANT_NAME
            {}  # DEFAULT_GROUP_ID not found
        ]

        # Execute
        result = get_tenant_info(tenant_id)

        # Assert
        assert result["tenant_id"] == tenant_id
        assert result["tenant_name"] == expected_name
        assert result["default_group_id"] == ""

    def test_get_tenant_info_get_single_config_exception(self, service_mocks):
        """Test get_tenant_info when get_single_config_info raises exception"""
        # Setup
        tenant_id = "test_tenant_id"

        # Mock get_single_config_info to raise exception
        service_mocks['get_single_config_info'].side_effect = Exception(
            "Database connection error")

        # Execute & Assert
        with pytest.raises(Exception, match="Database connection error"):
            get_tenant_info(tenant_id)

    def test_get_tenant_info_both_configs_none(self, service_mocks):
        """A missing name row yields an empty name; the read stays side-effect free."""
        # Setup
        tenant_id = "test_tenant_id"

        # Mock config functions:
        # 1st call: TENANT_NAME not found (None)
        # 2nd call: DEFAULT_GROUP_ID returns None
        service_mocks['get_single_config_info'].side_effect = [
            None,                    # TENANT_NAME (None)
            None                     # DEFAULT_GROUP_ID (None)
        ]

        # Execute
        result = get_tenant_info(tenant_id)

        # Assert - empty name and group, no write-back on read
        assert result["tenant_id"] == tenant_id
        assert result["tenant_name"] == ""
        assert result["default_group_id"] == ""

        # Verify no config is auto-created on read
        service_mocks['insert_config'].assert_not_called()

    def test_get_tenant_info_missing_identity_raises_not_found(self, service_mocks):
        """A deleted tenant (identity row gone) must not be resurrected on read.

        Regression for the API-024 product defect: get_tenant_info used to
        auto-backfill the missing TENANT_NAME config of a deleted tenant and
        returned 200 with a placeholder "Unnamed Tenant" name.
        """
        service_mocks['tenant_exists'].return_value = False

        with pytest.raises(NotFoundException, match="does not exist"):
            get_tenant_info("deleted_tenant")

        # The resurrection path must not run: no name config is read or inserted.
        service_mocks['get_single_config_info'].assert_not_called()
        service_mocks['insert_config'].assert_not_called()

    def test_get_tenant_info_verified_exists_skips_identity_query(self, service_mocks):
        """Listing paths pass verified_exists to avoid re-checking batched ids."""
        tenant_id = "test_tenant_id"
        service_mocks['get_single_config_info'].side_effect = [
            {"config_value": "Test Tenant"},
            {"config_value": "group-1"},
        ]

        result = get_tenant_info(tenant_id, verified_exists=True)

        assert result["tenant_name"] == "Test Tenant"
        # The per-id existence lookup is skipped entirely.
        service_mocks['tenant_exists'].assert_not_called()


class TestGetTenantsPaginated:
    """Test cases for get_tenants_paginated function"""

    def test_get_tenants_paginated_success(self, service_mocks):
        """Test successfully retrieving tenants with pagination"""
        # Setup
        tenant_ids = ["tenant1", "tenant2", "tenant3"]
        tenant_infos = [
            {"tenant_id": "tenant1", "tenant_name": "Tenant 1", "default_group_id": "group1"},
            {"tenant_id": "tenant2", "tenant_name": "Tenant 2", "default_group_id": "group2"},
            {"tenant_id": "tenant3", "tenant_name": "Tenant 3", "default_group_id": "group3"}
        ]

        # Mock dependencies
        with patch('management.services.permission.identity.tenants.get_all_tenant_ids', return_value=tenant_ids), \
             patch('management.services.permission.identity.tenants.get_tenant_info', side_effect=tenant_infos):

            # Execute
            result = get_tenants_paginated(page=1, page_size=20)

            # Assert
            assert result["total"] == 3
            assert result["page"] == 1
            assert result["page_size"] == 20
            assert result["total_pages"] == 1
            assert len(result["data"]) == 3
            assert result["data"] == tenant_infos

    def test_get_tenants_paginated_excludes_tenants_without_identity_row(self, service_mocks):
        """Ghost ids (identity row gone) are filtered via one batched query, not per-id lookups."""
        service_mocks['get_all_tenant_ids'].return_value = ["tenant1", "ghost", "tenant2"]
        service_mocks['get_existing_tenant_ids'].side_effect = \
            lambda ids: [tid for tid in ids if tid != "ghost"]

        with patch('management.services.permission.identity.tenants.get_tenant_info', side_effect=[
            {"tenant_id": "tenant1", "tenant_name": "Tenant 1", "default_group_id": "g1"},
            {"tenant_id": "tenant2", "tenant_name": "Tenant 2", "default_group_id": "g2"},
        ]) as mock_get_info:
            result = get_tenants_paginated(page=1, page_size=20)

        assert [t["tenant_id"] for t in result["data"]] == ["tenant1", "tenant2"]
        assert result["total"] == 2
        assert result["total_pages"] == 1
        # One batched existence query replaces per-id lookups.
        service_mocks['get_existing_tenant_ids'].assert_called_once()
        service_mocks['tenant_exists'].assert_not_called()
        # The page loop skips the per-id re-check via verified_exists.
        assert all(
            kwargs.get("verified_exists") is True
            for _, kwargs in mock_get_info.call_args_list
        )

    def test_get_tenants_paginated_excludes_virtual_tenants(self, service_mocks):
        """Virtual/system tenants must not appear in admin tenant listings."""
        from contracts.constants.constants import ASSET_OWNER_TENANT_ID, DEFAULT_TENANT_ID

        tenant_ids = ["tenant1", ASSET_OWNER_TENANT_ID, DEFAULT_TENANT_ID, "", "tenant2"]
        tenant_infos = [
            {"tenant_id": "tenant1", "tenant_name": "Tenant 1", "default_group_id": "g1"},
            {"tenant_id": "tenant2", "tenant_name": "Tenant 2", "default_group_id": "g2"},
        ]

        with patch("management.services.permission.identity.tenants.get_all_tenant_ids", return_value=tenant_ids), \
             patch("management.services.permission.identity.tenants.get_tenant_info", side_effect=tenant_infos):
            result = get_tenants_paginated(page=1, page_size=20)

        assert result["total"] == 2
        returned_ids = [t["tenant_id"] for t in result["data"]]
        assert ASSET_OWNER_TENANT_ID not in returned_ids
        assert DEFAULT_TENANT_ID not in returned_ids
        assert "" not in returned_ids
        assert returned_ids == ["tenant1", "tenant2"]

    def test_get_tenants_paginated_with_missing_configs(self, service_mocks):
        """Test get_tenants_paginated when some tenants have missing configs"""
        # Setup
        tenant_ids = ["tenant1", "tenant2", "tenant3"]

        # Mock get_tenant_info to return tenant info for all, but with missing configs for tenant3
        def mock_get_tenant_info(tenant_id, **kwargs):
            if tenant_id == "tenant3":
                # Simulate missing name config - returns empty name
                return {
                    "tenant_id": tenant_id,
                    "tenant_name": "",  # Missing name config
                    "default_group_id": "group3"
                }
            return {
                "tenant_id": tenant_id,
                "tenant_name": f"Tenant {tenant_id[-1]}",
                "default_group_id": f"group{tenant_id[-1]}"
            }

        # Mock dependencies
        with patch('management.services.permission.identity.tenants.get_all_tenant_ids', return_value=tenant_ids), \
             patch('management.services.permission.identity.tenants.get_tenant_info', side_effect=mock_get_tenant_info):

            # Execute
            result = get_tenants_paginated(page=1, page_size=20)

            # Assert - should return all tenants, with failed tenant having empty fields
            assert result["total"] == 3
            assert len(result["data"]) == 3
            assert result["data"][0]["tenant_id"] == "tenant1"
            assert result["data"][0]["tenant_name"] == "Tenant 1"
            assert result["data"][0]["default_group_id"] == "group1"
            assert result["data"][1]["tenant_id"] == "tenant2"
            assert result["data"][1]["tenant_name"] == "Tenant 2"
            assert result["data"][1]["default_group_id"] == "group2"
            # Failed tenant should have empty name and default_group_id
            assert result["data"][2]["tenant_id"] == "tenant3"
            assert result["data"][2]["tenant_name"] == ""
            assert result["data"][2]["default_group_id"] == 'group3'

    def test_get_tenants_paginated_empty_list(self, service_mocks):
        """Test get_tenants_paginated when no tenants exist"""
        # Mock dependencies
        with patch('management.services.permission.identity.tenants.get_all_tenant_ids', return_value=[]) as mock_get_tenant_ids:

            # Execute
            result = get_tenants_paginated(page=1, page_size=20)

            # Assert
            assert result["data"] == []
            assert result["total"] == 0
            assert result["total_pages"] == 1
            mock_get_tenant_ids.assert_called_once()

    def test_get_tenants_paginated_get_all_tenant_ids_exception(self, service_mocks):
        """Test get_tenants_paginated when get_all_tenant_ids raises exception"""
        # Mock dependencies
        with patch('management.services.permission.identity.tenants.get_all_tenant_ids', side_effect=Exception("Database error")) as mock_get_tenant_ids:

            # Execute & Assert
            with pytest.raises(Exception, match="Database error"):
                get_tenants_paginated(page=1, page_size=20)

    def test_get_tenants_paginated_custom_page_size(self, service_mocks):
        """Test get_tenants_paginated with custom page and page_size"""
        # Setup
        tenant_ids = ["tenant1", "tenant2", "tenant3", "tenant4", "tenant5"]

        # Create a function that returns tenant info based on tenant_id
        def mock_get_tenant_info(tenant_id, **kwargs):
            idx = int(tenant_id.replace("tenant", ""))
            return {"tenant_id": tenant_id, "tenant_name": f"Tenant {idx}", "default_group_id": f"group{idx}"}

        # Mock dependencies
        with patch('management.services.permission.identity.tenants.get_all_tenant_ids', return_value=tenant_ids), \
             patch('management.services.permission.identity.tenants.get_tenant_info', side_effect=mock_get_tenant_info):

            # Execute - page 2 with page_size 2 should return tenants 3 and 4
            result = get_tenants_paginated(page=2, page_size=2)

            # Assert
            assert result["total"] == 5
            assert result["page"] == 2
            assert result["page_size"] == 2
            assert result["total_pages"] == 3
            assert len(result["data"]) == 2
            assert result["data"][0]["tenant_id"] == "tenant3"
            assert result["data"][1]["tenant_id"] == "tenant4"

    def test_get_tenants_paginated_last_page(self, service_mocks):
        """Test get_tenants_paginated on the last page with fewer items"""
        # Setup
        tenant_ids = ["tenant1", "tenant2", "tenant3", "tenant4", "tenant5"]

        # Create a function that returns tenant info based on tenant_id
        def mock_get_tenant_info(tenant_id, **kwargs):
            idx = int(tenant_id.replace("tenant", ""))
            return {"tenant_id": tenant_id, "tenant_name": f"Tenant {idx}", "default_group_id": f"group{idx}"}

        # Mock dependencies
        with patch('management.services.permission.identity.tenants.get_all_tenant_ids', return_value=tenant_ids), \
             patch('management.services.permission.identity.tenants.get_tenant_info', side_effect=mock_get_tenant_info):

            # Execute - page 3 with page_size 2 should return only tenant5
            result = get_tenants_paginated(page=3, page_size=2)

            # Assert
            assert result["total"] == 5
            assert result["page"] == 3
            assert result["page_size"] == 2
            assert result["total_pages"] == 3
            assert len(result["data"]) == 1
            assert result["data"][0]["tenant_id"] == "tenant5"


class TestCreateTenant:
    """Test cases for create_tenant function"""

    def test_create_tenant_success(self, service_mocks):
        """Tenant creation does not provision shared system Agents."""
        # Setup
        tenant_name = "New Tenant"
        user_id = "creator_user"
        group_id = 123

        service_mocks['create_tenant_with_default_group'].return_value = group_id
        with patch('management.services.permission.identity.tenants.check_tenant_name_exists', return_value=False), \
                patch('management.services.agent.system_release.release_system_agents') as release:
            result = create_tenant(tenant_name, user_id, locale="zh")

        assert result["tenant_name"] == tenant_name
        assert result["default_group_id"] == str(group_id)
        assert "tenant_id" in result
        service_mocks['create_tenant_with_default_group'].assert_called_once()
        release.assert_not_called()

    def test_create_tenant_registers_tools_before_installing_official_skill(self, service_mocks, mocker):
        from management.services.permission.identity import tenants

        service_mocks["create_tenant_with_default_group"].return_value = 15
        mocker.patch.object(tenants, "check_tenant_name_exists", return_value=False)
        register = mocker.patch.object(tenants, "_register_static_tools")
        package = "search-web-tavily"

        def install(*, skill_names, tenant_id, user_id, locale):
            register.assert_called_once_with(tenant_id, "creator")
            assert skill_names == [package]
            assert user_id == "creator"
            return skill_names

        install_skills = mocker.patch.object(tenants, "install_skills_from_zip_for_tenant", side_effect=install)
        result = create_tenant("New test tenant", created_by="creator", skill_names=[package])

        install_skills.assert_called_once()
        assert result["installed_skill_names"] == [package]

    def test_create_tenant_name_already_exists(self, service_mocks):
        """Test creating tenant with a name that already exists"""
        # Setup
        tenant_name = "Existing Tenant"
        user_id = "creator_user"

        # Mock check_tenant_name_exists to return True (name already taken)
        with patch('management.services.permission.identity.tenants.check_tenant_name_exists', return_value=True):

            # Execute & Assert
            with pytest.raises(ValidationError, match="already exists"):
                create_tenant(tenant_name, user_id)

    def test_create_tenant_empty_name(self, service_mocks):
        """Test creating tenant with empty name"""
        # Setup
        tenant_name = ""
        user_id = "creator_user"

        # Mock check_tenant_name_exists (won't be called due to empty name validation)
        with patch('management.services.permission.identity.tenants.check_tenant_name_exists', return_value=False):

            # Execute & Assert
            with pytest.raises(ValidationError, match="Tenant name cannot be empty"):
                create_tenant(tenant_name, user_id)

    def test_create_tenant_rolls_back_when_transactional_creation_fails(self, service_mocks):
        """Test create_tenant surfaces a transactional creation failure."""
        tenant_name = "New Tenant"
        user_id = "creator_user"
        service_mocks['create_tenant_with_default_group'].side_effect = RuntimeError("Database error")

        with patch('management.services.permission.identity.tenants.check_tenant_name_exists', return_value=False):
            with pytest.raises(ValidationError, match="Failed to create tenant: Database error"):
                create_tenant(tenant_name, user_id)

    def test_create_tenant_whitespace_name(self, service_mocks):
        """Test creating tenant with whitespace-only name"""
        # Setup
        tenant_name = "   \t\n   "  # Only whitespace
        user_id = "creator_user"

        # Mock check_tenant_name_exists (won't be called due to whitespace validation)
        with patch('management.services.permission.identity.tenants.check_tenant_name_exists', return_value=False):

            # Execute & Assert
            with pytest.raises(ValidationError, match="Tenant name cannot be empty"):
                create_tenant(tenant_name, user_id)

    def test_create_tenant_limit_failure_happens_before_any_group_is_persisted(self, service_mocks):
        """The transactional helper must own all tenant and default-group writes."""
        tenant_name = "New Tenant"
        user_id = "creator_user"
        service_mocks['create_tenant_with_default_group'].side_effect = ValidationError(
            "Tenant limit reached: maximum 1 tenants"
        )

        with patch('management.services.permission.identity.tenants.check_tenant_name_exists', return_value=False):
            with pytest.raises(ValidationError, match="maximum 1 tenants"):
                create_tenant(tenant_name, user_id)

    def test_create_tenant_preserves_structured_limit_error(self, service_mocks):
        """Tenant quota details must reach the HTTP layer unchanged."""
        limit_error = TenantResourceLimitError(
            "Tenant limit reached: maximum 100 tenants",
            resource="tenants",
            scope="platform",
            limit=100,
            current_count=100,
        )
        service_mocks['create_tenant_with_default_group'].side_effect = limit_error

        with patch('management.services.permission.identity.tenants.check_tenant_name_exists', return_value=False):
            with pytest.raises(TenantResourceLimitError) as exc_info:
                create_tenant("New Tenant", "creator_user")

        assert exc_info.value.to_detail() == {
            "resource": "tenants",
            "scope": "platform",
            "limit": 100,
            "current_count": 100,
        }

    def test_create_tenant_uuid_collision(self, service_mocks):
        """Test create_tenant when UUID collision occurs (unlikely but possible)"""
        # Note: This test is now obsolete since we removed UUID collision check.
        # UUIDs are random and collision probability is astronomically low.
        # Keeping for reference - this scenario should never happen in practice.
        pass


def test_tenant_module_has_no_system_agent_backfill():
    from management.services.permission.identity import tenants
    assert not hasattr(tenants, "backfill_workbench_main_agents")
    assert not hasattr(tenants, "ensure_workbench_main_agent")


class TestUpdateTenantInfo:
    """Test cases for update_tenant_info function"""

    def test_update_tenant_info_success(self, service_mocks):
        """Test successfully updating tenant information"""
        # Setup
        tenant_id = "test_tenant"
        new_tenant_name = "Updated Tenant Name"
        user_id = "updater_user"

        # Mock config info
        config_info = {"tenant_config_id": 123, "config_value": "Old Name"}

        # Mock dependencies
        with patch('management.services.permission.identity.tenants.get_tenant_info') as mock_get_tenant_info:

            service_mocks['get_single_config_info'].return_value = config_info
            service_mocks['update_config_by_tenant_config_id'].return_value = True

            mock_get_tenant_info.return_value = {
                "tenant_id": tenant_id,
                "tenant_name": new_tenant_name,
                "default_group_id": "group-123"
            }

            # Execute
            result = update_tenant_info(tenant_id, new_tenant_name, user_id)

            # Assert
            assert result["tenant_id"] == tenant_id
            assert result["tenant_name"] == new_tenant_name

    def test_update_tenant_info_tenant_not_found(self, service_mocks):
        """A missing identity row must fail before any write.

        Regression for the deleted-tenant rename path: without the identity
        precondition, update_tenant_info inserted the TENANT_NAME row first
        and only the trailing read raised 404, leaving a ghost row behind.
        """
        # Setup
        tenant_id = "nonexistent_tenant"
        new_tenant_name = "Updated Name"
        user_id = "updater_user"

        # No live TENANT_ID identity row: the tenant was never created or
        # was already deleted.
        service_mocks['tenant_exists'].return_value = False

        # Execute & Assert: reject before any write so a deleted tenant
        # cannot be renamed (and resurrected) through the update path.
        with pytest.raises(NotFoundException, match="does not exist"):
            update_tenant_info(tenant_id, new_tenant_name, user_id)

        # No name row may be inserted or updated for the missing tenant.
        service_mocks['get_single_config_info'].assert_not_called()
        service_mocks['insert_config'].assert_not_called()
        service_mocks['update_config_by_tenant_config_id'].assert_not_called()

    def test_update_tenant_info_empty_name(self, service_mocks):
        """Test update_tenant_info with empty name"""
        # Setup
        tenant_id = "test_tenant"
        new_tenant_name = ""
        user_id = "updater_user"

        # Mock config info
        config_info = {"tenant_config_id": 123, "config_value": "Old Name"}

        # Mock dependencies
        service_mocks['get_single_config_info'].return_value = config_info

        # Execute & Assert
        with pytest.raises(ValidationError, match="Tenant name cannot be empty"):
            update_tenant_info(tenant_id, new_tenant_name, user_id)

    def test_update_tenant_info_update_failure(self, service_mocks):
        """Test update_tenant_info when config update fails"""
        # Setup
        tenant_id = "test_tenant"
        new_tenant_name = "Updated Name"
        user_id = "updater_user"

        # Mock config info
        config_info = {"tenant_config_id": 123, "config_value": "Old Name"}

        # Mock dependencies
        service_mocks['get_single_config_info'].return_value = config_info
        service_mocks['update_config_by_tenant_config_id'].return_value = False

        # Execute & Assert
        with pytest.raises(ValidationError, match="Failed to update tenant name"):
            update_tenant_info(tenant_id, new_tenant_name, user_id)

    def test_update_tenant_info_whitespace_name(self, service_mocks):
        """Test update_tenant_info with whitespace-only name"""
        # Setup
        tenant_id = "test_tenant"
        new_tenant_name = "   \t\n   "  # Only whitespace
        user_id = "updater_user"

        # Mock config info
        config_info = {"tenant_config_id": 123, "config_value": "Old Name"}

        # Mock dependencies
        service_mocks['get_single_config_info'].return_value = config_info

        # Execute & Assert
        with pytest.raises(ValidationError, match="Tenant name cannot be empty"):
            update_tenant_info(tenant_id, new_tenant_name, user_id)

    def test_update_tenant_info_name_already_exists(self, service_mocks):
        """Test update_tenant_info raises error when name already exists on another tenant"""
        # Setup
        tenant_id = "test_tenant"
        new_tenant_name = "Duplicate Name"
        user_id = "updater_user"

        # Mock check_tenant_name_exists to return True (name already taken by another tenant)
        with patch('management.services.permission.identity.tenants.check_tenant_name_exists', return_value=True) as mock_check:
            # Execute & Assert
            with pytest.raises(ValidationError, match="already exists"):
                update_tenant_info(tenant_id, new_tenant_name, user_id)

            # Verify check_tenant_name_exists was called with the right parameters
            mock_check.assert_called_once_with(new_tenant_name.strip(), exclude_tenant_id=tenant_id)


class TestUpdateTenantInfoForUser:
    """Authorization wrapper for tenant rename (regression: cross-tenant IDOR).

    The API used to call update_tenant_info with no requester role or tenant,
    so any authenticated user could rename any tenant. The wrapper must allow
    SU any tenant, ADMIN only its own tenant, and reject everything else
    before any write happens.
    """

    @pytest.mark.parametrize("role", ["SU", ("SU",)])
    def test_su_can_update_any_tenant(self, role):
        with patch(
            "management.services.permission.identity.tenants.update_tenant_info",
            return_value={"tenant_id": "tenant-2", "tenant_name": "New Name"},
        ) as mock_update:
            result = update_tenant_info_for_user(
                "tenant-2",
                "New Name",
                requester_tenant_id="tenant-1",
                requester_role=role,
                updated_by="user-1",
            )

        assert result == {"tenant_id": "tenant-2", "tenant_name": "New Name"}
        mock_update.assert_called_once_with(
            tenant_id="tenant-2", tenant_name="New Name", updated_by="user-1"
        )

    @pytest.mark.parametrize("role", ["ADMIN", ("ADMIN",), ("ADMIN", "DEV")])
    def test_admin_can_update_own_tenant(self, role):
        with patch(
            "management.services.permission.identity.tenants.update_tenant_info",
            return_value={"tenant_id": "tenant-1"},
        ) as mock_update:
            result = update_tenant_info_for_user(
                "tenant-1",
                "New Name",
                requester_tenant_id="tenant-1",
                requester_role=role,
                updated_by="user-1",
            )

        assert result == {"tenant_id": "tenant-1"}
        mock_update.assert_called_once_with(
            tenant_id="tenant-1", tenant_name="New Name", updated_by="user-1"
        )

    def test_admin_cannot_update_other_tenant(self):
        with patch(
            "management.services.permission.identity.tenants.update_tenant_info"
        ) as mock_update:
            with pytest.raises(ForbiddenError, match="Not authorized to update this tenant"):
                update_tenant_info_for_user(
                    "tenant-2",
                    "Hijacked",
                    requester_tenant_id="tenant-1",
                    requester_role="ADMIN",
                    updated_by="user-1",
                )

        # The rejection must happen before any rename write.
        mock_update.assert_not_called()

    @pytest.mark.parametrize("role", ["USER", "DEV", "OPS", ("USER",)])
    def test_other_roles_cannot_update_even_own_tenant(self, role):
        with patch(
            "management.services.permission.identity.tenants.update_tenant_info"
        ) as mock_update:
            with pytest.raises(ForbiddenError, match="Not authorized to update this tenant"):
                update_tenant_info_for_user(
                    "tenant-1",
                    "New Name",
                    requester_tenant_id="tenant-1",
                    requester_role=role,
                    updated_by="user-1",
                )

        mock_update.assert_not_called()

    @pytest.mark.parametrize("role", [None, "", "UNKNOWN", ("ADMIN", "SU")])
    def test_malformed_or_mixed_roles_fail_closed(self, role):
        with patch(
            "management.services.permission.identity.tenants.update_tenant_info"
        ) as mock_update:
            with pytest.raises(ForbiddenError):
                update_tenant_info_for_user(
                    "tenant-1",
                    "New Name",
                    requester_tenant_id="tenant-1",
                    requester_role=role,
                    updated_by="user-1",
                )

        mock_update.assert_not_called()

    def test_missing_tenant_still_raises_not_found_for_su(self, service_mocks):
        """Authorization must not bypass the identity-row precondition."""
        service_mocks['tenant_exists'].return_value = False

        with pytest.raises(NotFoundException, match="does not exist"):
            update_tenant_info_for_user(
                "deleted_tenant",
                "New Name",
                requester_tenant_id="tenant-1",
                requester_role="SU",
                updated_by="user-1",
            )

        service_mocks['insert_config'].assert_not_called()
        service_mocks['update_config_by_tenant_config_id'].assert_not_called()


class TestDeleteTenant:
    """Test cases for delete_tenant function"""

    @pytest.fixture(autouse=True)
    def membership_cleanup(self, mocker):
        return mocker.patch("management.services.permission.identity.tenants.soft_delete_users_by_tenant_id", return_value=True)

    @pytest.fixture(autouse=True)
    def tenant_existence(self, mocker):
        return mocker.patch("management.services.permission.identity.tenants.tenant_exists", return_value=True)

    @pytest.fixture(autouse=True)
    def skill_cleanup(self, mocker):
        return mocker.patch(
            "management.services.permission.identity.tenants._delete_skills_for_tenant",
            new_callable=AsyncMock,
        )

    @pytest.mark.asyncio
    async def test_delete_tenant_success(self, skill_cleanup):
        """Test successfully deleting a tenant and all associated resources"""
        # Setup
        tenant_id = "test_tenant"
        deleted_by = "admin_user"

        # Mock dependencies
        with patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config, \
             patch('management.services.permission.identity.tenants.get_users_by_tenant_id') as mock_get_users, \
             patch('management.services.permission.identity.tenants.user_service.delete_user_and_cleanup') as mock_delete_user, \
             patch('management.services.permission.identity.tenants.query_groups_by_tenant') as mock_query_groups, \
             patch('management.services.permission.identity.tenants.remove_group') as mock_remove_group, \
             patch('management.services.permission.identity.tenants.deactivate_tenant_models') as mock_deactivate, \
             patch('management.services.permission.identity.tenants.get_knowledge_info_by_tenant_id') as mock_get_knowledge, \
             patch('management.services.permission.identity.tenants.delete_knowledge_record') as mock_delete_knowledge, \
             patch('management.services.permission.identity.tenants.query_all_agent_info_by_tenant_id') as mock_get_agents, \
             patch('management.services.permission.identity.tenants.delete_tools_by_agent_id') as mock_delete_tools, \
             patch('management.services.permission.identity.tenants.delete_agent_relationship') as mock_delete_rel, \
             patch('management.services.permission.identity.tenants.delete_agent_by_id') as mock_delete_agent, \
             patch('management.services.permission.identity.tenants.get_mcp_records_by_tenant') as mock_get_mcp, \
             patch('management.services.permission.identity.tenants.delete_mcp_record_by_name_and_url') as mock_delete_mcp, \
             patch('management.services.permission.identity.tenants.query_invitations_by_tenant') as mock_get_invitations, \
             patch('management.services.permission.identity.tenants.remove_invitation') as mock_remove_invitation, \
             patch('management.services.permission.identity.tenants.get_all_configs_by_tenant_id') as mock_get_all_configs, \
             patch('management.services.permission.identity.tenants.delete_config_by_tenant_config_id') as mock_delete_config:

            # Configure mocks
            mock_get_config.return_value = {"tenant_config_id": 1, "config_value": "Test Tenant"}

            # Empty user list
            mock_get_users.return_value = {"users": [], "total": 0}

            # Empty lists for resources
            mock_query_groups.return_value = {"data": []}
            mock_get_knowledge.return_value = []
            mock_get_agents.return_value = []
            mock_get_mcp.return_value = []
            mock_get_invitations.return_value = []
            # Return some configs to verify deletion is called
            mock_get_all_configs.return_value = [
                {"tenant_config_id": 1},
                {"tenant_config_id": 2},
                {"tenant_config_id": 3}
            ]

            # Execute
            result = await delete_tenant(tenant_id, deleted_by)

            # Assert
            assert result is True

            # Verify user cleanup was called
            mock_get_users.assert_called_once_with(
                tenant_id, page=1, page_size=10000, email_required=False
            )
            mock_delete_user.assert_not_called()

            # Verify configs deletion was called
            mock_delete_config.assert_called()

            # Verify skill cleanup is actually awaited (regression: the call
            # used to miss `await`, silently skipping skill cascade deletion)
            skill_cleanup.assert_awaited_once_with(tenant_id, deleted_by)

    @pytest.mark.asyncio
    async def test_delete_tenant_not_found(self, tenant_existence):
        """Test delete_tenant when the tenant identity row does not exist.

        A stale name-only config row (ghost left by the old read-backfill bug)
        must not make the tenant deletable.
        """
        # Setup
        tenant_id = "ghost_tenant"
        deleted_by = "admin_user"

        tenant_existence.return_value = False

        # Mock get_single_config_info to return a name row on purpose: identity
        # absence must win over a leftover TENANT_NAME row.
        with patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config, \
                patch('management.services.permission.identity.tenants.delete_config_by_tenant_config_id') as mock_delete_config:

            mock_get_config.return_value = {"tenant_config_id": 1, "config_value": "Ghost Tenant"}

            # Execute & Assert
            with pytest.raises(NotFoundException, match="does not exist"):
                await delete_tenant(tenant_id, deleted_by)

            # The ghost name-only row is purged so the id stops resurfacing.
            mock_delete_config.assert_called_once_with(1)

    @pytest.mark.asyncio
    async def test_delete_tenant_not_found_without_ghost_rows(self):
        """No leftover name rows: 404 without any purge writes."""
        tenant_id = "clean_missing_tenant"
        deleted_by = "admin_user"

        with patch('management.services.permission.identity.tenants.tenant_exists', return_value=False), \
                patch('management.services.permission.identity.tenants.get_single_config_info', return_value={}) as mock_get_config, \
                patch('management.services.permission.identity.tenants.delete_config_by_tenant_config_id') as mock_delete_config:

            with pytest.raises(NotFoundException, match="does not exist"):
                await delete_tenant(tenant_id, deleted_by)

            mock_get_config.assert_called_once()
            mock_delete_config.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("runtime_error", [
        RuntimeServiceUnavailableError("Runtime service is unavailable"),
        RuntimeServiceTimeoutError("Runtime service timed out"),
    ])
    async def test_delete_tenant_runtime_unavailable_passthrough(self, runtime_error):
        """Runtime availability failures surface unmapped instead of a misleading ValidationError."""
        # Setup
        tenant_id = "test_tenant"
        deleted_by = "admin_user"

        with patch('management.services.permission.identity.tenants.deactivate_tenant_models', side_effect=runtime_error), \
             patch('management.services.permission.identity.tenants.get_users_by_tenant_id') as mock_get_users:
            mock_get_users.return_value = {"users": [], "total": 0}

            # Execute & Assert
            with pytest.raises(type(runtime_error)):
                await delete_tenant(tenant_id, deleted_by)

    @pytest.mark.asyncio
    async def test_delete_tenant_validation_error(self):
        """Test delete_tenant when validation fails"""
        # Setup
        tenant_id = "test_tenant"
        deleted_by = "admin_user"

        # Mock dependencies to raise ValidationError during deletion
        with patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config, \
             patch('management.services.permission.identity.tenants.deactivate_tenant_models'), \
             patch('management.services.permission.identity.tenants.get_users_by_tenant_id') as mock_get_users:
            mock_get_config.return_value = {"tenant_config_id": 1}
            mock_get_users.side_effect = ValidationError("Database error")

            # Execute & Assert
            with pytest.raises(ValidationError, match="Failed to delete tenant"):
                await delete_tenant(tenant_id, deleted_by)

    @pytest.mark.asyncio
    async def test_delete_tenant_with_groups(self):
        """Test delete_tenant deletes all groups in the tenant"""
        # Setup
        tenant_id = "test_tenant"
        deleted_by = "admin_user"

        with patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config, \
             patch('management.services.permission.identity.tenants.get_users_by_tenant_id') as mock_get_users, \
             patch('management.services.permission.identity.tenants.query_groups_by_tenant') as mock_query_groups, \
             patch('management.services.permission.identity.tenants.remove_group') as mock_remove_group, \
             patch('management.services.permission.identity.tenants.deactivate_tenant_models') as mock_deactivate, \
             patch('management.services.permission.identity.tenants.get_knowledge_info_by_tenant_id') as mock_get_knowledge, \
             patch('management.services.permission.identity.tenants.query_all_agent_info_by_tenant_id') as mock_get_agents, \
             patch('management.services.permission.identity.tenants.get_mcp_records_by_tenant') as mock_get_mcp, \
             patch('management.services.permission.identity.tenants.query_invitations_by_tenant') as mock_get_invitations, \
             patch('management.services.permission.identity.tenants.get_all_configs_by_tenant_id') as mock_get_all_configs, \
             patch('management.services.permission.identity.tenants.delete_config_by_tenant_config_id') as mock_delete_config:

            mock_get_config.return_value = {"tenant_config_id": 1}

            # Empty user list
            mock_get_users.return_value = {"users": [], "total": 0}

            # Mock groups
            mock_query_groups.return_value = {
                "data": [
                    {"group_id": 1, "group_name": "Group 1"},
                    {"group_id": 2, "group_name": "Group 2"}
                ]
            }

            mock_get_knowledge.return_value = []
            mock_get_agents.return_value = []
            mock_get_mcp.return_value = []
            mock_get_invitations.return_value = []
            mock_get_all_configs.return_value = []

            # Execute
            result = await delete_tenant(tenant_id, deleted_by)

            # Assert
            assert result is True
            assert mock_remove_group.call_count == 2

    @pytest.mark.asyncio
    async def test_delete_tenant_with_group_deletion_error(self):
        """Test delete_tenant handles group deletion errors gracefully"""
        # Setup
        tenant_id = "test_tenant"
        deleted_by = "admin_user"

        with patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config, \
             patch('management.services.permission.identity.tenants.get_users_by_tenant_id') as mock_get_users, \
             patch('management.services.permission.identity.tenants.query_groups_by_tenant') as mock_query_groups, \
             patch('management.services.permission.identity.tenants.remove_group') as mock_remove_group, \
             patch('management.services.permission.identity.tenants.deactivate_tenant_models') as mock_deactivate, \
             patch('management.services.permission.identity.tenants.get_knowledge_info_by_tenant_id') as mock_get_knowledge, \
             patch('management.services.permission.identity.tenants.query_all_agent_info_by_tenant_id') as mock_get_agents, \
             patch('management.services.permission.identity.tenants.get_mcp_records_by_tenant') as mock_get_mcp, \
             patch('management.services.permission.identity.tenants.query_invitations_by_tenant') as mock_get_invitations, \
             patch('management.services.permission.identity.tenants.get_all_configs_by_tenant_id') as mock_get_all_configs, \
             patch('management.services.permission.identity.tenants.delete_config_by_tenant_config_id') as mock_delete_config:

            mock_get_config.return_value = {"tenant_config_id": 1}

            # Empty user list
            mock_get_users.return_value = {"users": [], "total": 0}

            # Mock groups - one group
            mock_query_groups.return_value = {
                "data": [
                    {"group_id": 1, "group_name": "Group 1"},
                ]
            }

            # Make remove_group raise an exception to test error handling
            mock_remove_group.side_effect = Exception("Database error deleting group")

            mock_get_knowledge.return_value = []
            mock_get_agents.return_value = []
            mock_get_mcp.return_value = []
            mock_get_invitations.return_value = []
            mock_get_all_configs.return_value = []

            # Execute - should not raise, should handle exception gracefully
            result = await delete_tenant(tenant_id, deleted_by)

            # Assert - deletion should still succeed despite group deletion error
            assert result is True
            # Verify remove_group was called and exception was caught
            mock_remove_group.assert_called_once()

    @pytest.mark.asyncio
    async def test_delete_tenant_with_models(self):
        """Test delete_tenant deletes all models in the tenant"""
        # Setup
        tenant_id = "test_tenant"
        deleted_by = "admin_user"

        with patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config, \
             patch('management.services.permission.identity.tenants.get_users_by_tenant_id') as mock_get_users, \
             patch('management.services.permission.identity.tenants.query_groups_by_tenant') as mock_query_groups, \
             patch('management.services.permission.identity.tenants.remove_group') as mock_remove_group, \
             patch('management.services.permission.identity.tenants.deactivate_tenant_models') as mock_deactivate, \
             patch('management.services.permission.identity.tenants.get_knowledge_info_by_tenant_id') as mock_get_knowledge, \
             patch('management.services.permission.identity.tenants.query_all_agent_info_by_tenant_id') as mock_get_agents, \
             patch('management.services.permission.identity.tenants.get_mcp_records_by_tenant') as mock_get_mcp, \
             patch('management.services.permission.identity.tenants.query_invitations_by_tenant') as mock_get_invitations, \
             patch('management.services.permission.identity.tenants.get_all_configs_by_tenant_id') as mock_get_all_configs, \
             patch('management.services.permission.identity.tenants.delete_config_by_tenant_config_id') as mock_delete_config:

            mock_get_config.return_value = {"tenant_config_id": 1}
            mock_query_groups.return_value = {"data": []}

            # Mock models

            mock_get_knowledge.return_value = []
            mock_get_agents.return_value = []
            mock_get_mcp.return_value = []
            mock_get_invitations.return_value = []
            mock_get_all_configs.return_value = []

            # Execute
            result = await delete_tenant(tenant_id, deleted_by)

            # Assert
            assert result is True
            mock_deactivate.assert_awaited_once_with(deleted_by, tenant_id)

    @pytest.mark.asyncio
    async def test_delete_tenant_with_model_deletion_error(self):
        """A failed Runtime cleanup prevents the local cascade."""
        # Setup
        tenant_id = "test_tenant"
        deleted_by = "admin_user"

        with patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config, \
             patch('management.services.permission.identity.tenants.get_users_by_tenant_id') as mock_get_users, \
             patch('management.services.permission.identity.tenants.query_groups_by_tenant') as mock_query_groups, \
             patch('management.services.permission.identity.tenants.remove_group') as mock_remove_group, \
             patch('management.services.permission.identity.tenants.deactivate_tenant_models') as mock_deactivate, \
             patch('management.services.permission.identity.tenants.get_knowledge_info_by_tenant_id') as mock_get_knowledge, \
             patch('management.services.permission.identity.tenants.query_all_agent_info_by_tenant_id') as mock_get_agents, \
             patch('management.services.permission.identity.tenants.get_mcp_records_by_tenant') as mock_get_mcp, \
             patch('management.services.permission.identity.tenants.query_invitations_by_tenant') as mock_get_invitations, \
             patch('management.services.permission.identity.tenants.get_all_configs_by_tenant_id') as mock_get_all_configs, \
             patch('management.services.permission.identity.tenants.delete_config_by_tenant_config_id') as mock_delete_config:

            mock_get_config.return_value = {"tenant_config_id": 1}
            mock_query_groups.return_value = {"data": []}

            mock_deactivate.side_effect = Exception("Runtime unavailable")

            mock_get_knowledge.return_value = []
            mock_get_agents.return_value = []
            mock_get_mcp.return_value = []
            mock_get_invitations.return_value = []
            mock_get_all_configs.return_value = []

            with pytest.raises(ValidationError, match="Runtime unavailable"):
                await delete_tenant(tenant_id, deleted_by)
            mock_get_users.assert_not_called()
            mock_delete_config.assert_not_called()

    @pytest.mark.asyncio
    async def test_delete_tenant_with_agents(self):
        """Test delete_tenant deletes all agents in the tenant"""
        # Setup
        tenant_id = "test_tenant"
        deleted_by = "admin_user"

        with patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config, \
             patch('management.services.permission.identity.tenants.get_users_by_tenant_id') as mock_get_users, \
             patch('management.services.permission.identity.tenants.query_groups_by_tenant') as mock_query_groups, \
             patch('management.services.permission.identity.tenants.remove_group') as mock_remove_group, \
             patch('management.services.permission.identity.tenants.deactivate_tenant_models') as mock_deactivate, \
             patch('management.services.permission.identity.tenants.get_knowledge_info_by_tenant_id') as mock_get_knowledge, \
             patch('management.services.permission.identity.tenants.query_all_agent_info_by_tenant_id') as mock_get_agents, \
             patch('management.services.permission.identity.tenants.delete_tools_by_agent_id') as mock_delete_tools, \
             patch('management.services.permission.identity.tenants.delete_agent_relationship') as mock_delete_rel, \
             patch('management.services.permission.identity.tenants.delete_agent_by_id') as mock_delete_agent, \
             patch('management.services.permission.identity.tenants.get_mcp_records_by_tenant') as mock_get_mcp, \
             patch('management.services.permission.identity.tenants.query_invitations_by_tenant') as mock_get_invitations, \
             patch('management.services.permission.identity.tenants.get_all_configs_by_tenant_id') as mock_get_all_configs, \
             patch('management.services.permission.identity.tenants.delete_config_by_tenant_config_id') as mock_delete_config:

            mock_get_config.return_value = {"tenant_config_id": 1}
            mock_query_groups.return_value = {"data": []}
            mock_get_knowledge.return_value = []

            # Mock agents - both draft and published
            mock_get_agents.return_value = [
                {"agent_id": "agent-1", "agent_name": "Agent 1"},
            ]

            mock_get_mcp.return_value = []
            mock_get_invitations.return_value = []
            mock_get_all_configs.return_value = []

            # Execute
            result = await delete_tenant(tenant_id, deleted_by)

            # Assert
            assert result is True
            # Verify agent deletion calls (version 0)
            mock_delete_tools.assert_called()
            mock_delete_rel.assert_called()
            mock_delete_agent.assert_called()

    @pytest.mark.asyncio
    async def test_delete_tenant_with_mcp_records(self):
        """Test delete_tenant deletes all MCP configurations in the tenant"""
        # Setup
        tenant_id = "test_tenant"
        deleted_by = "admin_user"

        with patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config, \
             patch('management.services.permission.identity.tenants.get_users_by_tenant_id') as mock_get_users, \
             patch('management.services.permission.identity.tenants.query_groups_by_tenant') as mock_query_groups, \
             patch('management.services.permission.identity.tenants.remove_group') as mock_remove_group, \
             patch('management.services.permission.identity.tenants.deactivate_tenant_models') as mock_deactivate, \
             patch('management.services.permission.identity.tenants.get_knowledge_info_by_tenant_id') as mock_get_knowledge, \
             patch('management.services.permission.identity.tenants.query_all_agent_info_by_tenant_id') as mock_get_agents, \
             patch('management.services.permission.identity.tenants.get_mcp_records_by_tenant') as mock_get_mcp, \
             patch('management.services.permission.identity.tenants.delete_mcp_record_by_name_and_url') as mock_delete_mcp, \
             patch('management.services.permission.identity.tenants.query_invitations_by_tenant') as mock_get_invitations, \
             patch('management.services.permission.identity.tenants.get_all_configs_by_tenant_id') as mock_get_all_configs, \
             patch('management.services.permission.identity.tenants.delete_config_by_tenant_config_id') as mock_delete_config:

            mock_get_config.return_value = {"tenant_config_id": 1}
            mock_query_groups.return_value = {"data": []}
            mock_get_knowledge.return_value = []
            mock_get_agents.return_value = []

            # Mock MCP records
            mock_get_mcp.return_value = [
                {"mcp_id": 1, "mcp_name": "MCP 1", "mcp_server": "http://mcp1.com"},
                {"mcp_id": 2, "mcp_name": "MCP 2", "mcp_server": "http://mcp2.com"}
            ]

            mock_get_invitations.return_value = []
            mock_get_all_configs.return_value = []

            # Execute
            result = await delete_tenant(tenant_id, deleted_by)

            # Assert
            assert result is True
            assert mock_delete_mcp.call_count == 2

    @pytest.mark.asyncio
    async def test_delete_tenant_with_invitations(self):
        """Test delete_tenant deletes all invitations in the tenant"""
        # Setup
        tenant_id = "test_tenant"
        deleted_by = "admin_user"

        with patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config, \
             patch('management.services.permission.identity.tenants.get_users_by_tenant_id') as mock_get_users, \
             patch('management.services.permission.identity.tenants.query_groups_by_tenant') as mock_query_groups, \
             patch('management.services.permission.identity.tenants.remove_group') as mock_remove_group, \
             patch('management.services.permission.identity.tenants.deactivate_tenant_models') as mock_deactivate, \
             patch('management.services.permission.identity.tenants.get_knowledge_info_by_tenant_id') as mock_get_knowledge, \
             patch('management.services.permission.identity.tenants.query_all_agent_info_by_tenant_id') as mock_get_agents, \
             patch('management.services.permission.identity.tenants.get_mcp_records_by_tenant') as mock_get_mcp, \
             patch('management.services.permission.identity.tenants.query_invitations_by_tenant') as mock_get_invitations, \
             patch('management.services.permission.identity.tenants.remove_invitation') as mock_remove_invitation, \
             patch('management.services.permission.identity.tenants.get_all_configs_by_tenant_id') as mock_get_all_configs, \
             patch('management.services.permission.identity.tenants.delete_config_by_tenant_config_id') as mock_delete_config:

            mock_get_config.return_value = {"tenant_config_id": 1}
            mock_query_groups.return_value = {"data": []}
            mock_get_knowledge.return_value = []
            mock_get_agents.return_value = []
            mock_get_mcp.return_value = []

            # Mock invitations
            mock_get_invitations.return_value = [
                {"invitation_id": "inv-1"},
                {"invitation_id": "inv-2"}
            ]

            mock_get_all_configs.return_value = []

            # Execute
            result = await delete_tenant(tenant_id, deleted_by)

            # Assert
            assert result is True
            assert mock_remove_invitation.call_count == 2


class TestCheckTenantNameExists:
    """Test cases for check_tenant_name_exists function"""

    def test_check_tenant_name_exists_returns_false_when_no_match(self):
        """Test check_tenant_name_exists returns False when no tenant has the name"""
        # Setup
        tenant_name = "Unique Tenant Name"
        tenant_ids = ["tenant1", "tenant2", "tenant3"]

        # Mock with fresh mocks to avoid fixture conflicts
        with patch('management.services.permission.identity.tenants.get_all_tenant_ids', return_value=tenant_ids), \
             patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config:
            # Each tenant has a different name
            mock_get_config.side_effect = [
                {"config_value": "Tenant 1"},  # tenant1
                {"config_value": "Tenant 2"},  # tenant2
                {"config_value": "Tenant 3"}   # tenant3
            ]

            # Execute
            result = check_tenant_name_exists(tenant_name)

            # Assert
            assert result is False

    def test_check_tenant_name_exists_returns_true_when_match_found(self):
        """Test check_tenant_name_exists returns True when a tenant has the name"""
        # Setup
        tenant_name = "Existing Tenant"
        tenant_ids = ["tenant1", "tenant2", "tenant3"]

        # Mock with fresh mocks
        with patch('management.services.permission.identity.tenants.get_all_tenant_ids', return_value=tenant_ids), \
             patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config:
            # tenant2 has the name we're looking for
            mock_get_config.side_effect = [
                {"config_value": "Tenant 1"},  # tenant1
                {"config_value": "Existing Tenant"},  # tenant2 - match!
                {"config_value": "Tenant 3"}   # tenant3
            ]

            # Execute
            result = check_tenant_name_exists(tenant_name)

            # Assert
            assert result is True

    def test_check_tenant_name_exists_excludes_specified_tenant(self):
        """Test check_tenant_name_exists excludes the specified tenant ID when checking"""
        # Setup
        tenant_name = "My Tenant"
        exclude_tenant_id = "tenant2"
        tenant_ids = ["tenant1", "tenant2", "tenant3"]

        # Mock with fresh mocks
        with patch('management.services.permission.identity.tenants.get_all_tenant_ids', return_value=tenant_ids), \
             patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config:
            # tenant2 has the name, but should be excluded
            mock_get_config.side_effect = [
                {"config_value": "My Tenant"},  # tenant1 - match (not excluded)
                {"config_value": "My Tenant"},  # tenant2 - would match but excluded
                {"config_value": "Tenant 3"}   # tenant3
            ]

            # Execute
            result = check_tenant_name_exists(tenant_name, exclude_tenant_id=exclude_tenant_id)

            # Assert - should return True because tenant1 has the name
            assert result is True

    def test_check_tenant_name_exists_empty_tenant_list(self):
        """Test check_tenant_name_exists returns False when no tenants exist"""
        # Setup
        tenant_name = "Any Tenant"

        # Mock dependencies - no tenants
        with patch('management.services.permission.identity.tenants.get_all_tenant_ids', return_value=[]):

            # Execute
            result = check_tenant_name_exists(tenant_name)

            # Assert
            assert result is False

    def test_check_tenant_name_exists_case_sensitive(self):
        """Test check_tenant_name_exists is case-sensitive"""
        # Setup
        tenant_name = "my tenant"  # lowercase
        tenant_ids = ["tenant1"]

        # Mock with fresh mock
        with patch('management.services.permission.identity.tenants.get_all_tenant_ids', return_value=tenant_ids), \
             patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config:
            mock_get_config.return_value = {"config_value": "My Tenant"}  # different case

            # Execute
            result = check_tenant_name_exists(tenant_name)

            # Assert - should return False because comparison is case-sensitive
            assert result is False

    def test_check_tenant_name_exists_with_empty_name_config(self):
        """Test check_tenant_name_exists handles tenants with empty name config"""
        # Setup
        tenant_name = "Test Tenant"
        tenant_ids = ["tenant1", "tenant2"]

        # Mock with fresh mocks
        with patch('management.services.permission.identity.tenants.get_all_tenant_ids', return_value=tenant_ids), \
             patch('management.services.permission.identity.tenants.get_single_config_info') as mock_get_config:
            # tenant1 has empty name config (empty dict is falsy), tenant2 has different name
            mock_get_config.side_effect = [
                None,  # tenant1 - empty/falsy config
                {"config_value": "Other Tenant"}  # tenant2
            ]

            # Execute
            result = check_tenant_name_exists(tenant_name)

            # Assert - should return False because no tenant has "Test Tenant"
            assert result is False

            # Assert
            assert result is False


@pytest.mark.asyncio
async def test_delete_skills_for_tenant_listing_failure_isolated():
    """A skill listing failure only skips per-skill cleanup; nothing is raised.

    Regression for the review finding: after the missing `await` was fixed,
    an unguarded list_skills() failure could abort the whole cascade and
    leave a partially deleted tenant behind.
    """
    tenant_id = "test_tenant"

    with patch('management.services.permission.identity.tenants.skill_db') as mock_skill_db, \
            patch('management.services.permission.identity.tenants.CONTAINER_SKILLS_PATH', ""):
        mock_skill_db.list_skills.side_effect = Exception("skill listing failed")

        # Must not raise; the failure only skips per-skill soft-deletion.
        await _delete_skills_for_tenant(tenant_id, "system")

        mock_skill_db.delete_skill_instances_by_tenant.assert_called_once_with(
            tenant_id, "system")
        mock_skill_db.delete_skill.assert_not_called()


class TestDeleteTenantRuntimeTransport:
    """Runtime transport failures abort before the local cascade and propagate unwrapped."""

    @pytest.mark.parametrize("error", [
        RuntimeServiceUnavailableError("Runtime service is unavailable"),
        RuntimeServiceTimeoutError("AgentOS request timed out"),
    ])
    async def test_runtime_transport_error_propagates_without_local_cascade(self, error):
        with patch(
            'management.services.permission.identity.tenants.tenant_exists',
            return_value=True,
        ), patch(
            'management.services.permission.identity.tenants.deactivate_tenant_models',
            side_effect=error,
        ) as mock_deactivate, patch(
            'management.services.permission.identity.tenants.get_users_by_tenant_id',
        ) as mock_users:
            with pytest.raises(type(error)):
                await delete_tenant("tenant-1", deleted_by="user-1")
            mock_deactivate.assert_awaited_once()
            # The local cascade must not start when Runtime cannot confirm model cleanup.
            mock_users.assert_not_called()

    async def test_unexpected_error_still_wraps_as_validation_error(self):
        with patch(
            'management.services.permission.identity.tenants.tenant_exists',
            return_value=True,
        ), patch(
            'management.services.permission.identity.tenants.deactivate_tenant_models',
            side_effect=RuntimeError("database down"),
        ):
            with pytest.raises(ValidationError):
                await delete_tenant("tenant-1", deleted_by="user-1")

# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Invitation presentation/status contracts; transactions are covered separately."""
from unittest.mock import patch, MagicMock
import pytest
from contracts.constants.constants import ASSET_OWNER_INVITE_CODE_TYPE, ASSET_OWNER_TENANT_ID
from contracts.errors.exceptions import NotFoundException, UnauthorizedError, DuplicateError
from management.services.identity.invitations import (
    _generate_unique_invitation_code, _normalize_invitation_data, get_invitation_by_code,
    check_invitation_available, update_invitation_code_status, get_invitations_list,
)
@pytest.fixture
def mock_user_info():
    """Mock user tenant information"""
    return {
        "user_tenant_id": 1,
        "user_id": "test_user",
        "tenant_id": "test_tenant",
        "user_role": "SU"
    }


@pytest.fixture
def mock_invitation_info():
    """Mock invitation code information"""
    return {
        "invitation_id": 123,
        "tenant_id": "test_tenant",
        "invitation_code": "ABC123",
        "code_type": "ADMIN_INVITE",
        "group_ids": [],
        "capacity": 5,
        "expiry_date": "2024-12-31T23:59:59",
        "status": "IN_USE"
    }


def test_normalize_invitation_data_empty_input():
    """Test _normalize_invitation_data with empty input (lines 180-181)"""
    # Test with None input
    result = _normalize_invitation_data(None)
    assert result is None

    # Test with empty dict input
    result = _normalize_invitation_data({})
    assert result == {}


def test_normalize_invitation_data_datetime_conversion():
    """Test _normalize_invitation_data datetime to ISO conversion (lines 188-189)"""
    from datetime import datetime

    test_datetime = datetime(2024, 12, 31, 23, 59, 59)
    input_data = {
        "invitation_id": 123,
        "created_at": test_datetime,
        "updated_at": test_datetime,
        "capacity": 5,
        "group_ids": [1, 2, 3]
    }

    result = _normalize_invitation_data(input_data)

    # Check that datetime objects are converted to ISO strings
    assert result["created_at"] == "2024-12-31T23:59:59"
    assert result["updated_at"] == "2024-12-31T23:59:59"
    # Other fields should remain unchanged
    assert result["invitation_id"] == 123
    assert result["capacity"] == 5
    assert result["group_ids"] == [1, 2, 3]


def test_normalize_invitation_data_group_ids_conversion():
    """Test _normalize_invitation_data group_ids string/list conversion (lines 199-202)"""
    # Test string to list conversion (comma-separated format from database)
    input_data_string = {
        "invitation_id": 123,
        "group_ids": "1,2,3"
    }
    result = _normalize_invitation_data(input_data_string)
    assert result["group_ids"] == [1, 2, 3]

    # Test None to empty list conversion
    input_data_none = {
        "invitation_id": 123,
        "group_ids": None
    }
    result = _normalize_invitation_data(input_data_none)
    assert result["group_ids"] == []

    # Test list remains unchanged
    input_data_list = {
        "invitation_id": 123,
        "group_ids": [4, 5, 6]
    }
    result = _normalize_invitation_data(input_data_list)
    assert result["group_ids"] == [4, 5, 6]


@patch('management.services.identity.invitations.count_invitation_usage')
@patch('management.services.identity.invitations.query_invitation_by_code')
def test_get_invitation_by_code_success(mock_query_invitation_by_code, mock_count_usage):
    """Test get_invitation_by_code function success case (lines 217-218)"""
    mock_data = {
        "invitation_id": 123,
        "invitation_code": "ABC123",
        "code_type": "ADMIN_INVITE",
        "group_ids": "1,2,3",  # Comma-separated string format from database
        "capacity": 5,
        "status": "IN_USE"
    }
    mock_query_invitation_by_code.return_value = mock_data
    mock_count_usage.return_value = 2  # Less than capacity, so status should remain IN_USE

    result = get_invitation_by_code("ABC123")

    assert result is not None
    assert result["invitation_id"] == 123
    assert result["invitation_code"] == "ABC123"
    assert result["group_ids"] == [1, 2, 3]  # Should be normalized
    assert result["status"] == "IN_USE"  # Should maintain status
    mock_query_invitation_by_code.assert_called_once_with("ABC123")
    mock_count_usage.assert_called_once_with(123)


@patch('management.services.identity.invitations.query_invitation_by_code')
def test_get_invitation_by_code_not_found(mock_query_invitation_by_code):
    """Test get_invitation_by_code function when invitation not found"""
    mock_query_invitation_by_code.return_value = None

    result = get_invitation_by_code("NONEXISTENT")

    assert result is None
    mock_query_invitation_by_code.assert_called_once_with("NONEXISTENT")


@patch('management.services.identity.invitations.query_invitation_by_code')
@patch('management.services.identity.invitations.count_invitation_usage')
def test_check_invitation_available_not_found(mock_count_usage, mock_query_invitation_by_code):
    """Test check_invitation_available when invitation not found (line 231-233)"""
    mock_query_invitation_by_code.return_value = None

    result = check_invitation_available("NONEXISTENT")

    assert result is False
    mock_query_invitation_by_code.assert_called_once_with("NONEXISTENT")
    mock_count_usage.assert_not_called()


@patch('management.services.identity.invitations.query_invitation_by_code')
@patch('management.services.identity.invitations.count_invitation_usage')
def test_check_invitation_available_not_in_use(mock_count_usage, mock_query_invitation_by_code):
    """Test check_invitation_available when status is not IN_USE (lines 235-237)"""
    mock_query_invitation_by_code.return_value = {
        "invitation_id": 123,
        "status": "EXPIRE",
        "capacity": 5
    }

    result = check_invitation_available("ABC123")

    assert result is False
    mock_query_invitation_by_code.assert_called_once_with("ABC123")
    mock_count_usage.assert_not_called()


@patch('management.services.identity.invitations.query_invitation_by_code')
@patch('management.services.identity.invitations.count_invitation_usage')
def test_check_invitation_available_capacity_exceeded(mock_count_usage, mock_query_invitation_by_code):
    """Test check_invitation_available when capacity exceeded (lines 239-241)"""
    mock_query_invitation_by_code.return_value = {
        "invitation_id": 123,
        "status": "IN_USE",
        "capacity": 5
    }
    mock_count_usage.return_value = 5  # At capacity

    result = check_invitation_available("ABC123")

    assert result is False
    mock_query_invitation_by_code.assert_called_once_with("ABC123")
    mock_count_usage.assert_called_once_with(123)


@patch('management.services.identity.invitations.query_invitation_by_code')
@patch('management.services.identity.invitations.count_invitation_usage')
def test_check_invitation_available_success(mock_count_usage, mock_query_invitation_by_code):
    """Test check_invitation_available success case"""
    mock_query_invitation_by_code.return_value = {
        "invitation_id": 123,
        "status": "IN_USE",
        "capacity": 5
    }
    mock_count_usage.return_value = 2  # Below capacity

    result = check_invitation_available("ABC123")

    assert result is True
    mock_query_invitation_by_code.assert_called_once_with("ABC123")
    mock_count_usage.assert_called_once_with(123)


@patch('management.services.identity.invitations.query_invitation_by_id')
@patch('management.services.identity.invitations.count_invitation_usage')
@patch('management.services.identity.invitations.modify_invitation')
def test_update_invitation_code_status_expired(
    mock_modify_invitation,
    mock_count_invitation_usage,
    mock_query_invitation_by_code,
    mock_invitation_info
):
    """Test updating invitation status to expired"""
    from datetime import datetime

    # Mock expired invitation
    mock_invitation_info["expiry_date"] = "2020-01-01T00:00:00"
    mock_query_invitation_by_code.return_value = mock_invitation_info
    mock_count_invitation_usage.return_value = 2

    result = update_invitation_code_status(123)

    assert result is True
    mock_modify_invitation.assert_called_once_with(
        invitation_id=123,
        updates={"status": "EXPIRE"},
        updated_by="system"
    )


@patch('management.services.identity.invitations.query_invitation_by_id')
@patch('management.services.identity.invitations.count_invitation_usage')
@patch('management.services.identity.invitations.modify_invitation')
def test_update_invitation_code_status_run_out(
    mock_modify_invitation,
    mock_count_invitation_usage,
    mock_query_invitation_by_code
):
    """Test updating invitation status to run out"""
    from datetime import datetime

    # Mock invitation at capacity with future expiry date
    future_date = datetime.now().replace(year=datetime.now().year + 1).isoformat()
    mock_query_invitation_by_code.return_value = {
        "invitation_id": 123,
        "expiry_date": future_date,  # Ensure it's not expired
        "capacity": 5,
        "status": "IN_USE"
    }
    mock_count_invitation_usage.return_value = 5  # At capacity

    result = update_invitation_code_status(123)

    assert result is True
    mock_modify_invitation.assert_called_once_with(
        invitation_id=123,
        updates={"status": "RUN_OUT"},
        updated_by="system"
    )


@patch('management.services.identity.invitations.query_invitation_by_id')
def test_update_invitation_code_status_invitation_not_found(mock_query_invitation_by_id):
    """Test update_invitation_code_status when invitation not found (lines 304-305)"""
    mock_query_invitation_by_id.return_value = None

    result = update_invitation_code_status(999)

    assert result is False
    mock_query_invitation_by_id.assert_called_once_with(999)


@patch('management.services.identity.invitations.query_invitation_by_id')
@patch('management.services.identity.invitations.count_invitation_usage')
def test_update_invitation_code_status_invalid_expiry_date(mock_count_invitation_usage, mock_query_invitation_by_id):
    """Test update_invitation_code_status with invalid expiry date handling (lines 317-327)"""
    # Mock invitation with invalid expiry date
    mock_query_invitation_by_id.return_value = {
        "invitation_id": 123,
        "expiry_date": "invalid-date-format",
        "capacity": 5,
        "status": "IN_USE"
    }
    mock_count_invitation_usage.return_value = 2

    result = update_invitation_code_status(123)

    # Should return False because status didn't change and invalid date was logged but not crashed
    assert result is False
    mock_query_invitation_by_id.assert_called_once_with(123)
    mock_count_invitation_usage.assert_called_once_with(123)


@patch('management.services.identity.invitations.query_invitation_by_id')
@patch('management.services.identity.invitations.count_invitation_usage')
@patch('management.services.identity.invitations.modify_invitation')
def test_update_invitation_code_status_recover_from_run_out(mock_modify_invitation, mock_count_invitation_usage, mock_query_invitation_by_id):
    """Test update_invitation_code_status recovers from RUN_OUT to IN_USE when capacity increases"""
    from datetime import datetime

    # Mock invitation that was RUN_OUT but now capacity increased
    future_date = datetime.now().replace(year=datetime.now().year + 1).isoformat()
    mock_query_invitation_by_id.return_value = {
        "invitation_id": 123,
        "expiry_date": future_date,
        "capacity": 10,  # Increased capacity
        "status": "RUN_OUT"
    }
    mock_count_invitation_usage.return_value = 5  # Usage is now below new capacity

    result = update_invitation_code_status(123)

    # Should return True because status changed from RUN_OUT to IN_USE
    assert result is True
    mock_modify_invitation.assert_called_once_with(
        invitation_id=123,
        updates={"status": "IN_USE"},
        updated_by="system"
    )


@patch('management.services.identity.invitations.query_invitation_by_id')
@patch('management.services.identity.invitations.count_invitation_usage')
@patch('management.services.identity.invitations.modify_invitation')
def test_update_invitation_code_status_recover_from_expire(mock_modify_invitation, mock_count_invitation_usage, mock_query_invitation_by_id):
    """Test update_invitation_code_status recovers from EXPIRE to IN_USE when expiry date is extended"""
    from datetime import datetime

    # Mock invitation that was EXPIRE but now expiry date is in future
    future_date = datetime.now().replace(year=datetime.now().year + 1).isoformat()
    mock_query_invitation_by_id.return_value = {
        "invitation_id": 123,
        "expiry_date": future_date,  # Extended expiry date
        "capacity": 10,
        "status": "EXPIRE"
    }
    mock_count_invitation_usage.return_value = 5  # Below capacity

    result = update_invitation_code_status(123)

    # Should return True because status changed from EXPIRE to IN_USE
    assert result is True
    mock_modify_invitation.assert_called_once_with(
        invitation_id=123,
        updates={"status": "IN_USE"},
        updated_by="system"
    )


@patch('management.services.identity.invitations.query_invitation_by_id')
@patch('management.services.identity.invitations.count_invitation_usage')
def test_update_invitation_code_status_no_change(mock_count_invitation_usage, mock_query_invitation_by_id):
    """Test update_invitation_code_status when status doesn't change (line 343)"""
    from datetime import datetime

    # Mock invitation that's not expired and not at capacity
    future_date = datetime.now().replace(year=datetime.now().year + 1).isoformat()
    mock_query_invitation_by_id.return_value = {
        "invitation_id": 123,
        "expiry_date": future_date,
        "capacity": 10,
        "status": "IN_USE"
    }
    mock_count_invitation_usage.return_value = 5  # Well below capacity

    result = update_invitation_code_status(123)

    # Should return False because status didn't change
    assert result is False
    mock_query_invitation_by_id.assert_called_once_with(123)
    mock_count_invitation_usage.assert_called_once_with(123)


def test_calculate_current_status_empty_invitation_data():
    """Test _calculate_current_status with empty invitation_data (line 276-277)"""
    from management.services.identity.invitations import _calculate_current_status

    # Test with None input
    result = _calculate_current_status(None)
    assert result is None

    # Test with empty dict input
    result = _calculate_current_status({})
    assert result == {}


def test_calculate_current_status_missing_invitation_id():
    """Test _calculate_current_status with missing invitation_id (lines 279-281)"""
    from management.services.identity.invitations import _calculate_current_status

    # Test with invitation_data missing invitation_id
    input_data = {
        "code_type": "ADMIN_INVITE",
        "capacity": 5,
        "status": "IN_USE"
    }

    result = _calculate_current_status(input_data)

    # Should return unchanged data since no invitation_id
    assert result == input_data
    assert result["code_type"] == "ADMIN_INVITE"
    assert result["capacity"] == 5
    assert result["status"] == "IN_USE"


@patch('management.services.identity.invitations.count_invitation_usage')
def test_calculate_current_status_datetime_expiry_date(mock_count_usage):
    """Test _calculate_current_status with datetime object expiry_date (lines 296-297)"""
    from management.services.identity.invitations import _calculate_current_status
    from datetime import datetime

    # Mock usage count below capacity
    mock_count_usage.return_value = 2

    # Test with datetime object expiry_date
    past_datetime = datetime.now().replace(year=datetime.now().year - 1)  # Expired
    input_data = {
        "invitation_id": 123,
        "expiry_date": past_datetime,
        "capacity": 5,
        "status": "IN_USE"
    }

    result = _calculate_current_status(input_data)

    # Should set status to EXPIRE due to expired datetime
    assert result["status"] == "EXPIRE"


@patch('management.services.identity.invitations.count_invitation_usage')
def test_calculate_current_status_string_expiry_date(mock_count_usage):
    """Test _calculate_current_status with string expiry_date conversion (lines 299-300)"""
    from management.services.identity.invitations import _calculate_current_status
    from datetime import datetime

    # Mock usage count below capacity
    mock_count_usage.return_value = 1

    # Test with ISO string expiry_date (expired) - use format without timezone
    past_date_str = "2020-01-01T00:00:00"
    input_data = {
        "invitation_id": 123,
        "expiry_date": past_date_str,
        "capacity": 5,
        "status": "IN_USE"
    }

    result = _calculate_current_status(input_data)

    # Should set status to EXPIRE due to expired date string
    assert result["status"] == "EXPIRE"


@patch('management.services.identity.invitations.count_invitation_usage')
def test_calculate_current_status_expired_check_logic(mock_count_usage):
    """Test _calculate_current_status expiry check logic (lines 301-302)"""
    from management.services.identity.invitations import _calculate_current_status
    from datetime import datetime

    # Mock usage count below capacity
    mock_count_usage.return_value = 1

    # Test with future expiry date (should not expire)
    future_datetime = datetime.now().replace(year=datetime.now().year + 1)
    input_data = {
        "invitation_id": 123,
        "expiry_date": future_datetime,
        "capacity": 5,
        "status": "IN_USE"
    }

    result = _calculate_current_status(input_data)

    # Should keep original status since not expired
    assert result["status"] == "IN_USE"


@patch('management.services.identity.invitations.logger')
@patch('management.services.identity.invitations.count_invitation_usage')
def test_calculate_current_status_invalid_expiry_date_format(mock_count_usage, mock_logger):
    """Test _calculate_current_status with invalid expiry_date format (lines 303-304)"""
    from management.services.identity.invitations import _calculate_current_status

    # Mock usage count below capacity
    mock_count_usage.return_value = 1

    # Test with invalid expiry_date format
    input_data = {
        "invitation_id": 123,
        "expiry_date": "invalid-date-format",
        "capacity": 5,
        "status": "IN_USE"
    }

    result = _calculate_current_status(input_data)

    # Should keep original status and log warning
    assert result["status"] == "IN_USE"
    mock_logger.warning.assert_called_once_with("Invalid expiry_date format for invitation 123: invalid-date-format")


@patch('management.services.identity.invitations.count_invitation_usage')
def test_calculate_current_status_capacity_check(mock_count_usage):
    """Test _calculate_current_status capacity check logic (lines 307-308)"""
    from management.services.identity.invitations import _calculate_current_status
    from datetime import datetime

    # Mock usage count at capacity
    mock_count_usage.return_value = 5

    # Test with capacity reached
    future_datetime = datetime.now().replace(year=datetime.now().year + 1)  # Not expired
    input_data = {
        "invitation_id": 123,
        "expiry_date": future_datetime,
        "capacity": 5,
        "status": "IN_USE"
    }

    result = _calculate_current_status(input_data)

    # Should set status to RUN_OUT due to capacity exceeded
    assert result["status"] == "RUN_OUT"


@patch('management.services.identity.invitations.query_invitation_by_code')
def test_generate_unique_invitation_code(mock_query_invitation_by_code):
    """Test generating unique invitation code"""
    # Mock that first code exists, second doesn't
    mock_query_invitation_by_code.side_effect = [True, None]

    with patch('random.choices') as mock_random:
        mock_random.return_value = ['A', 'B', 'C', '1', '2', '3']

        result = _generate_unique_invitation_code()

        assert result == "ABC123"
        assert len(result) == 6


@patch('management.services.identity.invitations.query_invitation_by_code')
def test_generate_unique_invitation_code_uniqueness_logic(mock_query_invitation_by_code):
    """Test _generate_unique_invitation_code uniqueness logic (line 359)"""
    # Mock that first two codes exist, third doesn't
    mock_query_invitation_by_code.side_effect = [True, True, None]

    with patch('random.choices') as mock_random:
        # First call returns existing code, second call also returns existing code, third call succeeds
        mock_random.side_effect = [
            ['A', 'B', 'C', '1', '2', '3'],  # First attempt - exists
            ['D', 'E', 'F', '4', '5', '6'],  # Second attempt - exists
            ['G', 'H', 'I', '7', '8', '9']   # Third attempt - doesn't exist
        ]

        result = _generate_unique_invitation_code()

        assert result == "GHI789"
        assert len(result) == 6
        # Should be called 3 times: twice for existing codes, once for success
        assert mock_query_invitation_by_code.call_count == 3


@patch('management.services.identity.invitations.query_invitation_by_code')
def test_generate_unique_invitation_code_max_attempts_exception(mock_query_invitation_by_code):
    """Test _generate_unique_invitation_code max attempts exception (line 369)"""
    # Mock that all codes exist (never find a unique one)
    mock_query_invitation_by_code.return_value = True

    with patch('random.choices') as mock_random:
        mock_random.return_value = ['A', 'B', 'C', '1', '2', '3']

        with pytest.raises(RuntimeError, match="Failed to generate unique invitation code after 100 attempts"):
            _generate_unique_invitation_code()

        # Should be called 100 times (max_attempts)
        assert mock_query_invitation_by_code.call_count == 100


@patch('management.services.identity.invitations.get_user_tenant_by_user_id')
@patch('management.services.identity.invitations.query_invitations_with_pagination')
def test_get_invitations_list_success(mock_query_invitations, mock_get_user, mock_user_info):
    """Test getting invitations list successfully"""
    mock_get_user.return_value = mock_user_info

    mock_invitations_data = {
        "items": [
            {
                "invitation_id": 123,
                "invitation_code": "ABC123",
                "code_type": "ADMIN_INVITE",
                "group_ids": [],
                "capacity": 5,
                "expiry_date": "2024-12-31T23:59:59",
                "status": "IN_USE"
            }
        ],
        "total": 1,
        "page": 1,
        "page_size": 10
    }
    mock_query_invitations.return_value = mock_invitations_data

    result = get_invitations_list(
        tenant_id="test_tenant",
        page=1,
        page_size=10,
        user_id="test_user"
    )

    assert result["total"] == 1
    assert len(result["items"]) == 1
    assert result["items"][0]["invitation_code"] == "ABC123"
    mock_query_invitations.assert_called_once_with(
        tenant_id="test_tenant",
        page=1,
        page_size=10,
        sort_by=None,
        sort_order=None
    )


@patch('management.services.identity.invitations.get_user_tenant_by_user_id')
@patch('management.services.identity.invitations.query_invitations_with_pagination')
def test_get_invitations_list_with_sorting(mock_query_invitations, mock_get_user, mock_user_info):
    """Test getting invitations list with sorting parameters"""
    mock_get_user.return_value = mock_user_info

    mock_invitations_data = {
        "items": [
            {
                "invitation_id": 123,
                "invitation_code": "ABC123",
                "code_type": "ADMIN_INVITE",
                "group_ids": [],
                "capacity": 5,
                "expiry_date": "2024-12-31T23:59:59",
                "status": "IN_USE",
                "update_time": "2024-01-02T10:00:00"
            }
        ],
        "total": 1,
        "page": 1,
        "page_size": 10
    }
    mock_query_invitations.return_value = mock_invitations_data

    result = get_invitations_list(
        tenant_id="test_tenant",
        page=1,
        page_size=10,
        user_id="test_user",
        sort_by="update_time",
        sort_order="desc"
    )

    assert result["total"] == 1
    assert len(result["items"]) == 1
    assert result["items"][0]["invitation_code"] == "ABC123"
    mock_query_invitations.assert_called_once_with(
        tenant_id="test_tenant",
        page=1,
        page_size=10,
        sort_by="update_time",
        sort_order="desc"
    )


@patch('management.services.identity.invitations.get_user_tenant_by_user_id')
def test_get_invitations_list_user_not_found(mock_get_user):
    """Test getting invitations list when user doesn't exist"""
    mock_get_user.return_value = None

    with pytest.raises(UnauthorizedError, match="User test_user not found"):
        get_invitations_list(
            tenant_id="test_tenant",
            page=1,
            page_size=10,
            user_id="test_user"
        )


@patch('management.services.identity.invitations.get_user_tenant_by_user_id')
@patch('management.services.identity.invitations.query_invitations_with_pagination')
def test_get_invitations_list_unauthorized_user_role(mock_query_invitations, mock_get_user, mock_user_info):
    """Test getting invitations list with unauthorized user role"""
    mock_user_info["user_role"] = "USER"
    mock_get_user.return_value = mock_user_info

    with pytest.raises(UnauthorizedError, match="not authorized to view invitation lists"):
        get_invitations_list(
            tenant_id="test_tenant",
            page=1,
            page_size=10,
            user_id="test_user"
        )


@patch('management.services.identity.invitations.get_user_tenant_by_user_id')
def test_get_invitations_list_unauthorized_user_role_all_tenants(mock_get_user, mock_user_info):
    """Test getting invitations list for all tenants with insufficient permissions"""
    mock_user_info["user_role"] = "ADMIN"
    mock_get_user.return_value = mock_user_info

    with pytest.raises(UnauthorizedError, match="not authorized to view all tenant invitations"):
        get_invitations_list(
            tenant_id=None,  # Requesting all tenants
            page=1,
            page_size=10,
            user_id="test_user"
        )


@patch('management.services.identity.invitations.count_invitation_usage')
def test_calculate_current_status_same_day_not_expired(mock_count_usage):
    """Test _calculate_current_status with same-day expiry date should NOT be expired (new logic)"""
    from management.services.identity.invitations import _calculate_current_status
    from datetime import datetime

    # Mock usage count below capacity
    mock_count_usage.return_value = 2

    # Test with today's date as expiry - should NOT be expired
    today = datetime.now().date()
    today_datetime = datetime.combine(today, datetime.min.time())
    input_data = {
        "invitation_id": 123,
        "expiry_date": today_datetime,
        "capacity": 5,
        "status": "IN_USE"
    }

    result = _calculate_current_status(input_data)

    # Should keep original status since same day is not expired
    assert result["status"] == "IN_USE"


@patch('management.services.identity.invitations.count_invitation_usage')
def test_calculate_current_status_yesterday_expired(mock_count_usage):
    """Test _calculate_current_status with yesterday's date as expiry SHOULD be expired"""
    from management.services.identity.invitations import _calculate_current_status
    from datetime import datetime, timedelta

    # Mock usage count below capacity
    mock_count_usage.return_value = 2

    # Test with yesterday's date as expiry - should be expired
    yesterday = datetime.now().date() - timedelta(days=1)
    yesterday_datetime = datetime.combine(yesterday, datetime.min.time())
    input_data = {
        "invitation_id": 123,
        "expiry_date": yesterday_datetime,
        "capacity": 5,
        "status": "IN_USE"
    }

    result = _calculate_current_status(input_data)

    # Should set status to EXPIRE since yesterday is strictly before today
    assert result["status"] == "EXPIRE"


@patch('management.services.identity.invitations.count_invitation_usage')
def test_calculate_current_status_same_day_string_not_expired(mock_count_usage):
    """Test _calculate_current_status with same-day string expiry date should NOT be expired (new logic)"""
    from management.services.identity.invitations import _calculate_current_status
    from datetime import datetime

    # Mock usage count below capacity
    mock_count_usage.return_value = 1

    # Test with today's date as expiry string - should NOT be expired
    today = datetime.now()
    today_str = today.strftime("%Y-%m-%dT%H:%M:%S")
    input_data = {
        "invitation_id": 123,
        "expiry_date": today_str,
        "capacity": 5,
        "status": "IN_USE"
    }

    result = _calculate_current_status(input_data)

    # Should keep original status since same day is not expired
    assert result["status"] == "IN_USE"


@patch('management.services.identity.invitations.query_invitation_by_id')
@patch('management.services.identity.invitations.count_invitation_usage')
@patch('management.services.identity.invitations.modify_invitation')
def test_update_invitation_code_status_same_day_not_expired(
    mock_modify_invitation,
    mock_count_usage,
    mock_query_invitation_by_id
):
    """Test update_invitation_code_status with today's expiry date should NOT expire"""
    from datetime import datetime, timedelta

    # Mock invitation expiring today
    today = datetime.now().date()
    today_datetime = datetime.combine(today, datetime.min.time())

    mock_query_invitation_by_id.return_value = {
        "invitation_id": 123,
        "expiry_date": today_datetime.isoformat(),  # Today's date as expiry
        "capacity": 5,
        "status": "IN_USE"
    }
    mock_count_usage.return_value = 2  # Below capacity

    result = update_invitation_code_status(123)

    # Should return False because status didn't change (today is not expired)
    assert result is False
    mock_modify_invitation.assert_not_called()


@patch("management.services.identity.invitations.query_invitations_with_pagination")
@patch("management.services.identity.invitations.get_user_tenant_by_user_id")
def test_get_invitations_list_asset_owner_tenant_su_success(
    mock_get_user_info,
    mock_query_invitations,
    mock_user_info,
):
    """SU can list invitations for the asset-owner virtual tenant."""
    mock_user_info["user_role"] = "SU"
    mock_get_user_info.return_value = mock_user_info
    mock_query_invitations.return_value = {"items": [], "total": 0}

    result = get_invitations_list(
        tenant_id=ASSET_OWNER_TENANT_ID,
        page=1,
        page_size=10,
        user_id="su_user",
    )

    assert result["total"] == 0
    mock_query_invitations.assert_called_once()


@patch("management.services.identity.invitations.get_user_tenant_by_user_id")
def test_get_invitations_list_asset_owner_tenant_admin_forbidden(
    mock_get_user_info,
    mock_user_info,
):
    """ADMIN cannot list asset-owner tenant invitations."""
    mock_user_info["user_role"] = "ADMIN"
    mock_get_user_info.return_value = mock_user_info

    with pytest.raises(
        UnauthorizedError,
        match="not authorized to view asset owner invitations",
    ):
        get_invitations_list(
            tenant_id=ASSET_OWNER_TENANT_ID,
            page=1,
            page_size=10,
            user_id="admin_user",
        )


@patch('management.services.identity.invitations.role_names_for', return_value={})
@patch('management.services.identity.invitations.has_permission')
@patch('management.services.identity.invitations.get_user_tenant_by_user_id')
@patch('management.services.identity.invitations.query_invitations_with_pagination')
def test_admin_invitation_code_masked_for_custom_invite_manager(
    mock_query, mock_get_user, mock_has_permission, _mock_names
):
    """A custom role with tenant.invite:view/edit must not read live ADMIN codes."""
    mock_get_user.return_value = {
        "user_id": "custom_manager", "tenant_id": "test_tenant", "user_roles": ["R1"],
    }
    mock_has_permission.side_effect = lambda roles, permission, tenant_id=None: permission in {
        "tenant.invite:view", "tenant.invite:edit",
    }
    mock_query.return_value = {"items": [
        {"invitation_id": 1, "invitation_code": "ADMINCODE", "code_type": "ADMIN_INVITE",
         "roles": ["ADMIN"], "group_ids": [], "capacity": 5, "expiry_date": None, "status": "IN_USE"},
        {"invitation_id": 2, "invitation_code": "USERCODE", "code_type": "USER_INVITE",
         "roles": ["USER"], "group_ids": [], "capacity": 5, "expiry_date": None, "status": "IN_USE"},
    ], "total": 2, "page": 1, "page_size": 10}

    result = get_invitations_list(tenant_id="test_tenant", page=1, page_size=10, user_id="custom_manager")

    items = {item["invitation_id"]: item for item in result["items"]}
    assert items[1]["invitation_code"] == ""
    assert items[2]["invitation_code"] == "USERCODE"


@patch('management.services.identity.invitations.role_names_for', return_value={})
@patch('management.services.identity.invitations.has_permission')
@patch('management.services.identity.invitations.get_user_tenant_by_user_id')
@patch('management.services.identity.invitations.query_invitations_with_pagination')
def test_admin_invitation_code_visible_to_builtin_admin(
    mock_query, mock_get_user, mock_has_permission, _mock_names
):
    mock_get_user.return_value = {
        "user_id": "admin", "tenant_id": "test_tenant", "user_role": "ADMIN",
    }
    mock_has_permission.side_effect = lambda roles, permission, tenant_id=None: True
    mock_query.return_value = {"items": [
        {"invitation_id": 1, "invitation_code": "ADMINCODE", "code_type": "ADMIN_INVITE",
         "roles": ["ADMIN"], "group_ids": [], "capacity": 5, "expiry_date": None, "status": "IN_USE"},
    ], "total": 1, "page": 1, "page_size": 10}

    result = get_invitations_list(tenant_id="test_tenant", page=1, page_size=10, user_id="admin")

    assert result["items"][0]["invitation_code"] == "ADMINCODE"

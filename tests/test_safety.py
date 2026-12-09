import pytest

from bellhaven_sync.safety import WriteNotApproved, assert_write_allowed


def test_write_is_refused_by_default():
    with pytest.raises(WriteNotApproved):
        assert_write_allowed(False, False, "update an account")


def test_environment_switch_alone_does_not_allow_a_write():
    with pytest.raises(WriteNotApproved):
        assert_write_allowed(True, False, "create an account")


def test_approval_alone_does_not_allow_a_write():
    with pytest.raises(WriteNotApproved):
        assert_write_allowed(False, True, "update a contact")


def test_both_locks_must_be_open():
    assert_write_allowed(True, True, "update an account")

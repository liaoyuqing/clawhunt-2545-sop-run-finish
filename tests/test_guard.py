"""破坏性守卫：库名必须以 _test 结尾，否则直接拒绝。"""
from __future__ import annotations

import pytest

from tests.conftest import ALLOWED_DB_SUFFIX, _assert_test_database

pytestmark = pytest.mark.notdb


def test_guard_rejects_non_test_database() -> None:
    url = "postgresql+psycopg://u:p@h:5432/clawhunt2545"
    with pytest.raises(RuntimeError) as exc:
        _assert_test_database(url)
    assert "_test" in str(exc.value)


def test_guard_accepts_test_database() -> None:
    url = "postgresql+psycopg://u:p@h:5432/clawhunt2545_test"
    assert _assert_test_database(url) == "clawhunt2545_test"


def test_guard_handles_query_string() -> None:
    url = "postgresql+psycopg://u:p@h:5432/clawhunt2545_test?sslmode=disable"
    assert _assert_test_database(url) == "clawhunt2545_test"


def test_allowed_suffix_constant() -> None:
    assert ALLOWED_DB_SUFFIX == "_test"

import pytest
from sqlalchemy import Engine
from sqlalchemy.engine import make_url

from tests import e2e_database


def test_create_makes_a_separate_database_and_drop_removes_it(db_engine: Engine) -> None:
    name = make_url(e2e_database.create()).database
    try:
        assert name != db_engine.url.database
        assert name in e2e_database.existing()
    finally:
        e2e_database.drop(name)
    assert name not in e2e_database.existing()


@pytest.mark.parametrize(
    "name",
    [
        "relationship_archive",
        "relationship_archive_test",
        "ra_e2e_test",
        "ra_e2e_0123456789ab_test; drop database relationship_archive",
        "ra_e2e_0123456789ab_test\n",
    ],
)
def test_drop_refuses_any_name_it_did_not_generate(name: str) -> None:
    with pytest.raises(SystemExit, match="Refusing"):
        e2e_database.drop(name)

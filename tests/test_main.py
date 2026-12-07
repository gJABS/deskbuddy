import pytest

from desk_buddy.__main__ import parse_args


def test_listens_locally_by_default(monkeypatch):
    monkeypatch.delenv("DESK_BUDDY_BIND", raising=False)
    monkeypatch.delenv("PORT", raising=False)
    args = parse_args([])
    assert (args.bind, args.port) == ("127.0.0.1", 8765)


def test_address_and_port_come_from_the_environment(monkeypatch):
    # as on Azure App Service
    monkeypatch.setenv("DESK_BUDDY_BIND", "0.0.0.0")
    monkeypatch.setenv("PORT", "8000")
    assert (parse_args([]).bind, parse_args([]).port) == ("0.0.0.0", 8000)
    assert parse_args(["--bind", "127.0.0.1", "--port", "9000"]).port == 9000


def test_bad_port_in_environment_is_reported(monkeypatch):
    monkeypatch.setenv("PORT", "eighty")
    with pytest.raises(SystemExit):
        parse_args([])


def test_max_users_comes_from_the_environment(monkeypatch):
    monkeypatch.delenv("DESK_BUDDY_MAX_USERS", raising=False)
    assert parse_args([]).max_users == 20
    monkeypatch.setenv("DESK_BUDDY_MAX_USERS", "5")
    assert parse_args([]).max_users == 5
    assert parse_args(["--max-users", "2"]).max_users == 2


def test_bad_max_users_in_environment_is_reported(monkeypatch):
    monkeypatch.setenv("DESK_BUDDY_MAX_USERS", "lots")
    with pytest.raises(SystemExit):
        parse_args([])

import pytest


@pytest.fixture(autouse=True)
def no_test_lines_in_the_real_log(monkeypatch):
    import listener
    monkeypatch.setattr(listener, "log", lambda text: None)


@pytest.fixture(autouse=True)
def private_mode_of_the_owner_is_not_touched(monkeypatch, tmp_path_factory):
    import private
    monkeypatch.setattr(private, "FILE", tmp_path_factory.mktemp("private") / "private.json")


@pytest.fixture(autouse=True)
def pictures_and_limits_of_the_owner_are_not_touched(monkeypatch, tmp_path_factory):
    import eyes, hub, pc, pictures
    place = tmp_path_factory.mktemp("eyes")
    monkeypatch.setattr(pictures, "FILE", place / "pictures.json")
    monkeypatch.setattr(eyes, "DESK", place / "desk")
    monkeypatch.setattr(pc, "ASKED", place / "asked.json")
    monkeypatch.setattr(hub.Hub, "online", lambda self: True)
    monkeypatch.setattr(hub, "RESTING", place / "resting.json")


@pytest.fixture(autouse=True)
def locks_of_a_running_jarvis_are_not_touched(monkeypatch, tmp_path_factory):
    import local_commands
    from agent import lending
    local_commands._lending.cache_clear()
    folder = tmp_path_factory.mktemp("lent")  # a new name for every test
    monkeypatch.setattr(lending, "FILE", folder / "lent.json")
    monkeypatch.setattr(lending, "SPACE", f"test-{folder.parent.name}-{folder.name}")

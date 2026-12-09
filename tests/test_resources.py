"""Shipped templates and local state resolve in a checkout and in a wheel."""

import importlib

from hider import elastic, eseval, generator, resources


def test_a_checkout_reads_templates_and_writes_state_in_the_repository():
    assert resources.CHECKOUT
    assert resources.TEMPLATES == resources.PACKAGE.parent / "templates"
    assert resources.OUT == resources.HOME / "out"
    for path in (generator.DEFAULT_TEMPLATES, elastic.EXAMPLE, eseval.TEMPLATES):
        assert path.is_file(), path


def test_hider_home_moves_state_and_never_the_templates(monkeypatch, tmp_path):
    monkeypatch.setenv("HIDER_HOME", str(tmp_path))
    try:
        r = importlib.reload(resources)
        assert r.HOME == tmp_path and r.OUT == tmp_path / "out"
        assert r.template("support_bundle.json").is_file()
    finally:
        monkeypatch.delenv("HIDER_HOME")
        importlib.reload(resources)


def test_an_installed_layout_reads_packaged_templates_and_writes_under_home(monkeypatch, tmp_path):
    monkeypatch.delenv("HIDER_HOME", raising=False)
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    real_is_file = type(resources.PACKAGE).is_file

    def no_pyproject(self):
        return False if self.name == "pyproject.toml" else real_is_file(self)

    monkeypatch.setattr(type(resources.PACKAGE), "is_file", no_pyproject)
    try:
        r = importlib.reload(resources)
        assert not r.CHECKOUT
        assert r.HOME == tmp_path / ".hider"
        assert r.TEMPLATES == r.PACKAGE / "templates"
    finally:
        monkeypatch.undo()
        importlib.reload(resources)

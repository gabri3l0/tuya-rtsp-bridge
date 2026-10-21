"""Homebrew search setup uses GI's loader, not a global environment change."""

from types import SimpleNamespace

from tuya_rtsp_bridge.runtime import native_libraries


def fake_gi():
    calls = []
    repository = SimpleNamespace(
        prepend_library_path=lambda path: calls.append(("library", path)),
        prepend_search_path=lambda path: calls.append(("typelib", path)),
    )
    return SimpleNamespace(
        Repository=SimpleNamespace(get_default=lambda: repository)
    ), calls


def test_macos_configures_installed_libraries_and_typelibs(tmp_path, monkeypatch):
    library = tmp_path / "lib"
    library.mkdir()
    (library / "libgobject-2.0.0.dylib").touch()
    (library / "girepository-1.0").mkdir()
    monkeypatch.setattr(native_libraries.sys, "platform", "darwin")
    monkeypatch.setattr(native_libraries, "homebrew_prefixes", lambda: [tmp_path])
    gi, calls = fake_gi()
    assert native_libraries.configure_gi(gi) == str(library)
    assert calls == [
        ("library", str(library)),
        ("typelib", str(library / "girepository-1.0")),
    ]


def test_missing_libraries_do_not_hide_dependency_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(native_libraries.sys, "platform", "darwin")
    monkeypatch.setattr(native_libraries, "homebrew_prefixes", lambda: [tmp_path])
    gi, calls = fake_gi()
    assert native_libraries.configure_gi(gi) is None
    assert calls == []


def test_linux_does_not_use_homebrew_paths(monkeypatch):
    monkeypatch.setattr(native_libraries.sys, "platform", "linux")
    gi, calls = fake_gi()
    assert native_libraries.configure_gi(gi) is None
    assert calls == []


def test_explicit_homebrew_prefix_takes_priority_and_deduplicates(monkeypatch):
    monkeypatch.setenv("HOMEBREW_PREFIX", "/custom/brew")
    monkeypatch.setattr(
        native_libraries.shutil, "which", lambda name: "/custom/brew/bin/brew"
    )
    assert [str(path) for path in native_libraries.homebrew_prefixes()] == [
        "/custom/brew",
        "/opt/homebrew",
        "/usr/local",
    ]

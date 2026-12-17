"""The app tells the person when a newer Daflingo is out (appupdate.py)."""
import json
import time

from preserved_translations import __version__, appupdate


def test_versions_compare_as_numbers():
    assert appupdate.newer("v0.2.10", "0.2.9")
    assert appupdate.newer("0.3", "0.2.9")
    assert not appupdate.newer("v0.2.3", "0.2.3")
    assert not appupdate.newer("v0.2.2", "0.2.3")
    assert not appupdate.newer("", "0.2.3") and not appupdate.newer("nightly", "0.2.3")


def test_offer_once_a_day_and_not_now(tmp_path, monkeypatch):
    calls = []

    class R:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"tag_name": "v99.0.0", "html_url": "u"}).encode()
    monkeypatch.setattr(appupdate.urllib.request, "urlopen", lambda req, timeout: calls.append(1) or R())
    assert appupdate.to_offer(tmp_path) == "99.0.0"
    assert appupdate.to_offer(tmp_path) == "99.0.0" and len(calls) == 1       # asked once a day
    appupdate.dismiss(tmp_path, "99.0.0")
    assert appupdate.to_offer(tmp_path) is None                                # "Not now"
    kept = json.loads((tmp_path / "app-update.json").read_text())
    kept["checked"] = time.time() - 2 * appupdate.DAY
    (tmp_path / "app-update.json").write_text(json.dumps(kept))
    assert appupdate.to_offer(tmp_path) is None and len(calls) == 2           # still that version


def test_up_to_date_and_offline_say_nothing(tmp_path, monkeypatch):
    def offline(req, timeout):
        raise OSError("no network")
    monkeypatch.setattr(appupdate.urllib.request, "urlopen", offline)
    assert appupdate.to_offer(tmp_path) is None
    (tmp_path / "app-update.json").write_text(json.dumps({"version": __version__, "checked": time.time()}))
    assert appupdate.to_offer(tmp_path) is None


def test_download_link_is_this_computers():
    assert appupdate.download_url().startswith("https://daflingo.com/download/")
    assert appupdate.platform_key() in ("windows-x64", "windows-arm64", "mac-arm64", "mac-intel",
                                        "linux-x64", "linux-arm64")


# --- one-click update (Update now) -----------------------------------------------------
import hashlib  # noqa: E402
import io  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tarfile  # noqa: E402
import zipfile  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _release(body: bytes, name=None):
    name = name or appupdate.asset_name()
    return {"tag_name": "v9.9.9", "assets": [
        {"name": "Daflingo-elsewhere.zip", "browser_download_url": "x", "size": 1, "digest": "sha256:00"},
        {"name": name, "browser_download_url": "https://example/file", "size": len(body),
         "digest": "sha256:" + hashlib.sha256(body).hexdigest()}]}


def test_release_asset_picks_this_computers_file(monkeypatch):
    monkeypatch.setattr(appupdate.urllib.request, "urlopen",
                        lambda req, timeout: _Resp(json.dumps(_release(b"abc")).encode()))
    a = appupdate.release_asset("9.9.9")
    assert a["url"] == "https://example/file" and a["size"] == 3
    assert a["sha256"] == hashlib.sha256(b"abc").hexdigest()
    monkeypatch.setattr(appupdate.urllib.request, "urlopen",
                        lambda req, timeout: _Resp(json.dumps(_release(b"abc", "other.zip")).encode()))
    with pytest.raises(appupdate.UpdateError):
        appupdate.release_asset("9.9.9")


def test_download_is_checked(tmp_path, monkeypatch):
    body = os.urandom(3_000_000)
    good = {"url": "https://example/u", "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}
    monkeypatch.setattr(appupdate.urllib.request, "urlopen", lambda req, timeout: _Resp(body))
    seen = []
    f = appupdate.download(good, tmp_path / "d.zip", progress=lambda d, t: seen.append((d, t)))
    assert f.read_bytes() == body and seen[-1] == (3, 3)
    bad = {**good, "sha256": "0" * 64}
    with pytest.raises(appupdate.UpdateError, match="checksum"):
        appupdate.download(bad, tmp_path / "e.zip")
    assert not (tmp_path / "e.zip").exists()       # a file that does not match is not kept


def _exe_name():
    return appupdate.APP_NAME + (".exe" if sys.platform == "win32" else "")


def test_unpack_zip_and_tar(tmp_path):
    z = tmp_path / "a.zip"
    with zipfile.ZipFile(z, "w") as w:
        w.writestr(f"Daflingo/app/{_exe_name()}", "x")
        w.writestr("Daflingo/START_HERE.txt", "hi")
    assert appupdate.unpack(z, tmp_path / "u1") == (tmp_path / "u1").resolve() / "Daflingo" / "app"
    t = tmp_path / "a.tar.gz"
    src = tmp_path / "src" / "Daflingo" / "app"
    src.mkdir(parents=True)
    (src / _exe_name()).write_text("x")
    with tarfile.open(t, "w:gz") as w:
        w.add(tmp_path / "src" / "Daflingo", arcname="Daflingo")
    assert (appupdate.unpack(t, tmp_path / "u2") / _exe_name()).is_file()


def test_unpack_refuses_escapes_and_empty(tmp_path):
    z = tmp_path / "bad.zip"
    with zipfile.ZipFile(z, "w") as w:
        w.writestr("../evil.txt", "x")
    with pytest.raises(appupdate.UpdateError):
        appupdate.unpack(z, tmp_path / "u")
    assert not (tmp_path / "evil.txt").exists()
    z2 = tmp_path / "empty.zip"
    with zipfile.ZipFile(z2, "w") as w:
        w.writestr("Daflingo/readme.txt", "x")
    with pytest.raises(appupdate.UpdateError, match="no Daflingo program"):
        appupdate.unpack(z2, tmp_path / "u2")


def test_only_the_packaged_app_updates_itself():
    assert appupdate.app_dir() is None and not appupdate.can_update_here()   # tests run from source


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the Linux helper script")
def test_linux_helper_swaps_and_starts_the_new_copy(tmp_path):
    root = tmp_path / "daflingo"
    app = root / "app"
    app.mkdir(parents=True)
    (app / "books-elsewhere.txt").write_text("old")
    marker = tmp_path / "started.txt"
    new = root / appupdate.STAGE / "new" / "Daflingo" / "app"
    new.mkdir(parents=True)
    exe = new / appupdate.APP_NAME
    exe.write_text(f'#!/bin/sh\necho "$0" > "{marker}"\n')
    exe.chmod(0o755)
    gone = subprocess.Popen(["true"])
    gone.wait()                                       # the "app" has already closed
    prep = {"version": "9.9.9", "new": str(new), "app": str(app), "stage": str(root / appupdate.STAGE)}
    appupdate.start_swap(prep, tmp_path)
    helper = root / appupdate.STAGE / "update.sh"
    assert helper.is_file()
    # run it again in the foreground with the finished pid, to see the result here
    subprocess.run(["/bin/sh", str(helper), str(gone.pid), str(new), str(app), str(app / appupdate.APP_NAME),
                    str(tmp_path / appupdate.FAILED)], timeout=30)
    for _ in range(50):
        if marker.exists():
            break
        time.sleep(0.1)
    assert (app / appupdate.APP_NAME).is_file() and not (app / "books-elsewhere.txt").exists()
    assert marker.read_text().strip() == str(app / appupdate.APP_NAME)
    assert not (root / "app.old").exists() and not (tmp_path / appupdate.FAILED).exists()


def test_failed_note_is_shown_once(tmp_path):
    (tmp_path / appupdate.FAILED).write_text("could not")
    assert appupdate.after_start(tmp_path) == "could not"
    assert appupdate.after_start(tmp_path) == ""

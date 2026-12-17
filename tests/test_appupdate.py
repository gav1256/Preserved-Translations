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

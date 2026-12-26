"""The staged launcher requires a fresh, explicit r2 opt-in on each run."""
from pathlib import Path
import importlib.util
import sys
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("warden_shadow_launcher", ROOT / "artifacts/vault-warden-kit/successor-patch/workspace/scripts/playable_demo.py")
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


@pytest.mark.parametrize("enabled, expected", [(False, None), (True, "explicit-local-r2-v1")])
def test_launch_environment_requires_explicit_opt_in(monkeypatch, tmp_path, enabled, expected):
    class StopAtSpawn(Exception):
        pass

    monkeypatch.setenv("MVP_WARDEN_R2_SUCCESSOR", "explicit-local-r2-v1")
    monkeypatch.setattr(launcher, "RUNTIME", tmp_path)
    monkeypatch.setattr(launcher, "start_cluster", lambda receipt: None)
    monkeypatch.setattr(launcher, "ensure_demo_schema", lambda receipt: None)
    monkeypatch.setattr(launcher, "active_launch", lambda: None)
    monkeypatch.setattr(launcher, "port_is_free", lambda port: True)

    def stop(*args, **kwargs):
        assert kwargs["env"].get("MVP_WARDEN_R2_SUCCESSOR") == expected
        raise StopAtSpawn

    monkeypatch.setattr(launcher.subprocess, "Popen", stop)
    args = SimpleNamespace(local_alpha=None, journey_manifest=None, warden_r2_successor=enabled,
        raid_profile="mvp_raid_nonfatal_v1", raid_material_template_id=2,
        reward_profile=None, sponsor_upload=False)
    with pytest.raises(StopAtSpawn):
        launcher.run(args, None)


def test_r2_without_raid_profile_fails_before_cluster_start(monkeypatch):
    monkeypatch.setattr(launcher, "start_cluster", lambda receipt: pytest.fail("started cluster"))
    args = SimpleNamespace(local_alpha=None, journey_manifest=None, warden_r2_successor=True, raid_profile=None)
    with pytest.raises(AssertionError, match="requires the local nonfatal raid profile"):
        launcher.run(args, None)

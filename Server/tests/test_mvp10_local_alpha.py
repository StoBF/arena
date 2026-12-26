"""Temporary-directory launcher contracts; no native app/DB is launched here."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def alpha(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    import local_alpha_profiles as profiles
    import playable_demo as launcher
    runtime = tmp_path / "runtime"
    for module in (profiles, launcher):
        monkeypatch.setattr(module, "ROOT", tmp_path)
        monkeypatch.setattr(module, "RUNTIME", runtime)
    monkeypatch.setattr(profiles, "PROFILES", runtime / "profiles/local-alpha-rc1")
    monkeypatch.setattr(profiles, "TASK", tmp_path / "artifacts/mvp-release/MVP-10")
    monkeypatch.setattr(profiles, "_ignored", lambda path: None)
    return profiles, launcher


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def sources(profiles):
    accepted = profiles.ROOT / "artifacts/mvp-release/MVP-09B/logs/mvp09b-fresh-01"
    save(accepted / "player-result.json", {"passed":True})
    for index, label in enumerate("ab"):
        source = profiles.ROOT / "artifacts/mvp-release/MVP-07/logs/mvp07-raid-01" / ("client-" + label)
        user = source / "appdata/Godot/app_userdata/Alpha fixture"
        user.mkdir(parents=True)
        (user / "pending.cfg").write_bytes(b'pending=["original-key","original-body"]\r\n')
        (source / "localappdata/cache").mkdir(parents=True)
        (source / "localappdata/cache/opaque.bin").write_bytes(bytes(range(32)))
        save(source / "server.json", profiles.ENDPOINT)
        output = accepted / ("client-" + label)
        save(output / "startup.json", {"user_data_dir":str(user),"endpoint":{"base_url":"http://127.0.0.1:8766"}})
        save(output / "outcome.json", {"passed":True,"user_id":index+1})
        save(output / "native-exit.json", {"native_exit_code":0,"process":{"pid":index+100}})


def adopt(profiles):
    sources(profiles)
    profiles.adopt_profiles(profiles.ROOT / "receipt", "Alpha fixture", lambda identity: False)


def arguments(**extra):
    values = dict(local_alpha=None, journey_manifest=None, seed_demo=False, admin_email=None,
        reward_profile=None, raid_profile=None, sponsor_upload=False,
        reward_material_template_id=2, raid_material_template_id=2)
    values.update(extra)
    return SimpleNamespace(**values)


class BeforeNativeStart(Exception):
    pass


def halt(*args):
    raise BeforeNativeStart()


def test_ordinary_default_arguments_remain_unchanged(alpha, monkeypatch):
    _, launcher = alpha
    monkeypatch.setattr(launcher, "start_cluster", halt)
    args = arguments()
    with pytest.raises(BeforeNativeStart): launcher.run(args, Path("unused"))
    assert args.reward_profile is args.raid_profile is None and args.sponsor_upload is False


def test_explicit_alpha_selects_combined_profiles_without_seeding(alpha, monkeypatch):
    profiles, launcher = alpha
    adopt(profiles)
    monkeypatch.setattr(launcher, "start_cluster", halt)
    args = arguments(local_alpha="rc1")
    with pytest.raises(BeforeNativeStart): launcher.run(args, Path("unused"))
    assert args.reward_profile == "mvp_pvp_material_reward_v1"
    assert args.raid_profile == "mvp_raid_nonfatal_v1" and args.sponsor_upload is True
    assert args.seed_demo is False and args.admin_email is None


@pytest.mark.parametrize("field", ["reward_material_template_id", "raid_material_template_id"])
def test_alpha_rejects_a_different_material_before_start(alpha, monkeypatch, field):
    _, launcher = alpha
    monkeypatch.setattr(launcher, "start_cluster", lambda *args: pytest.fail("Native start forbidden"))
    with pytest.raises(AssertionError, match="qualified existing Alloy"):
        launcher.run(arguments(local_alpha="rc1", **{field:3}), Path("unused"))


def test_whole_profile_adoption_is_exact_and_never_overwrites(alpha):
    profiles, _ = alpha
    adopt(profiles)
    before = profiles._tree(profiles.PROFILES)
    for label in "ab":
        original = profiles.ROOT / "artifacts/mvp-release/MVP-07/logs/mvp07-raid-01" / ("client-" + label)
        for name in ("appdata", "localappdata"):
            assert profiles._tree(original / name) == profiles._tree(profiles.profile_directory(label) / name)
    with pytest.raises(AssertionError, match="never overwrite"):
        profiles.adopt_profiles(profiles.ROOT / "second", "Alpha fixture", lambda identity: False)
    assert profiles._tree(profiles.PROFILES) == before


def test_second_bad_origin_rolls_back_the_pair_without_overwrite(alpha):
    profiles, _ = alpha
    sources(profiles)
    path = profiles.ROOT / "artifacts/mvp-release/MVP-07/logs/mvp07-raid-01/client-b/server.json"
    save(path, dict(profiles.ENDPOINT, ip="unowned.example"))
    with pytest.raises(AssertionError, match="endpoint/origin"):
        profiles.adopt_profiles(profiles.ROOT / "receipt", "Alpha fixture", lambda identity: False)
    assert not profiles.PROFILES.exists() and not list(profiles.PROFILES.parent.glob(".rc1-adopt-*"))


def test_profile_path_cannot_escape_its_owned_root(alpha):
    profiles, _ = alpha
    with pytest.raises(AssertionError): profiles._owned(profiles.RUNTIME / "../outside", profiles.RUNTIME)


def journey_spec(profiles):
    script = profiles.TASK / "logs/driver.gd"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("extends SceneTree\n", encoding="utf-8")
    clients = {}
    for label in "ab":
        config = profiles.RUNTIME / "templates" / (label + ".json")
        save(config, {"test_only":True, "pending":{"key":"original","body":{"quantity":1}}})
        clients[label] = str(config)
    manifest = profiles.TASK / "journey.json"
    save(manifest, {"schema_version":1,"profile":profiles.PROFILE,"script":{
        "path":str(script),"sha256":hashlib.sha256(script.read_bytes()).hexdigest()},"clients":clients})
    return manifest


def test_acceptance_driver_hash_change_is_rejected(alpha):
    profiles, _ = alpha
    manifest = journey_spec(profiles)
    script = Path(json.loads(manifest.read_text())["script"]["path"])
    script.write_text("changed", encoding="utf-8")
    with pytest.raises(AssertionError, match="hash changed"): profiles.journey(manifest)


def test_acceptance_hook_requires_explicit_alpha(alpha, monkeypatch):
    _, launcher = alpha
    monkeypatch.setattr(launcher, "start_cluster", lambda *args: pytest.fail("Native start forbidden"))
    with pytest.raises(AssertionError, match="requires explicit"):
        launcher.run(arguments(journey_manifest=Path("unused.json")), Path("unused"))


def fake_clients(launcher, monkeypatch):
    commands = []
    def spawn(args, **kwargs):
        commands.append((args, kwargs["env"]))
        return SimpleNamespace(pid=len(commands)+100, poll=lambda:None)
    monkeypatch.setattr(launcher.subprocess, "Popen", spawn)
    monkeypatch.setattr(launcher.time, "sleep", lambda value: None)
    monkeypatch.setattr(launcher, "owned_process_alive", lambda identity: False)
    monkeypatch.setattr(launcher, "process_identity", lambda pid:{"pid":pid,"creation_filetime":pid,"executable":"fixture-only"})
    monkeypatch.setattr(launcher, "_prepare_client_display", lambda *args:{"fixture_only":True})
    return commands


def test_new_run_logs_reuse_same_whole_profiles_and_owned_hook(alpha, monkeypatch):
    profiles, launcher = alpha
    adopt(profiles)
    spec = profiles.journey(journey_spec(profiles))
    commands = fake_clients(launcher, monkeypatch)
    observed = []
    for number in (1, 2):
        stage = profiles.RUNTIME / "runs" / str(number); stage.mkdir(parents=True)
        launch = {"stage":str(stage),"processes":[],"local_alpha":"rc1","acceptance_journey":spec}
        launcher._start_clients(launch, 2, 1280, 720, "opengl3_angle")
        observed.append(launch)
        for row in launch["processes"]:
            label = row["role"][-1]
            assert row["client_data_directory"] == str(profiles.profile_directory(label))
            assert row["client_log_directory"] == str(stage / ("client-" + label))
    assert len(commands) == 4
    assert commands[0][1]["APPDATA"] == commands[2][1]["APPDATA"]
    assert commands[0][1]["ARENA_DEMO_CONFIG"] == commands[2][1]["ARENA_DEMO_CONFIG"]
    assert commands[0][1]["ARENA_JOURNEY_CONFIG"] != commands[2][1]["ARENA_JOURNEY_CONFIG"]
    assert "--script" in commands[0][0]
    private = json.loads(Path(commands[2][1]["ARENA_JOURNEY_CONFIG"]).read_text())
    assert private["pending"] == {"key":"original","body":{"quantity":1}}
    assert private["output"] == observed[1]["processes"][0]["client_log_directory"]


def test_ordinary_clients_still_use_fresh_per_run_directories(alpha, monkeypatch):
    profiles, launcher = alpha
    commands = fake_clients(launcher, monkeypatch)
    stage = profiles.RUNTIME / "runs/default"; stage.mkdir(parents=True)
    launch = {"stage":str(stage),"processes":[]}
    launcher._start_clients(launch, 2, 1280, 720, "opengl3_angle")
    assert commands[0][1]["APPDATA"] == str(stage / "client-a/appdata")
    assert "--script" not in commands[0][0] and not profiles.PROFILES.exists()


def test_private_hook_cannot_write_outside_owned_stage(alpha):
    profiles, _ = alpha
    adopt(profiles)
    spec = profiles.journey(journey_spec(profiles))
    stage = profiles.RUNTIME / "runs/test"; stage.mkdir(parents=True)
    with pytest.raises(AssertionError):
        profiles.bind_journey(spec, "a", stage, profiles.ROOT / "outside", profiles.profile_directory("a"))

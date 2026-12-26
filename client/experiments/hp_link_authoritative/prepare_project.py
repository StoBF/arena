"""Materialize this isolated experiment with unchanged A1.3/A1.4 and local rigs.

Use an unused --output directory outside client/, then import it with Godot 4.5.
No network, dependencies, public replay registration or source imports are used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re

SOURCE = Path(__file__).resolve().parent
CLIENT = SOURCE.parents[1]
ROOT = CLIENT.parent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists() or output.is_relative_to(CLIENT) or SOURCE.is_relative_to(output):
        parser.error('output must be a new directory outside the client source tree')
    output.mkdir(parents=True, exist_ok=False)
    manifest = {}

    def copy(path: Path, relative: str, category: str) -> None:
        data = path.read_bytes()
        target = output / relative
        if target.exists():
            assert target.read_bytes() == data, 'Conflicting resource destination: ' + relative
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        manifest[relative] = {'source': path.relative_to(ROOT).as_posix(), 'category': category,
                              'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}

    for path in sorted(SOURCE.rglob('*')):
        if path.is_file() and '.godot' not in path.parts and path.suffix not in ('.uid', '.pyc') and '__pycache__' not in path.parts:
            copy(path, path.relative_to(SOURCE).as_posix(), 'a1_5_experiment')
    for name in ('HpLinkFixture.gd', 'HpLinkPlayback.gd'):
        copy(CLIENT / 'experiments/hp_link_viewer' / name, name, 'a1_3_unchanged')
    for name in ('HeroActionDriver.gd', 'HpLinkOverlay.gd', 'ReadOnlyClientSettings.gd'):
        copy(CLIENT / 'experiments/hp_link_hero3d' / name, name, 'a1_4_unchanged')
    dependencies = [
        'core/Palette.gd', 'scenes/presentation/Hero3D.tscn',
        'scripts/combat_replay/ReplayCombatant3D.gd', 'scripts/combat_replay/CombatReplayController.gd',
        'scripts/combat_replay/CombatEventApplier.gd', 'tests/combat_replay/test_replay_compatibility.gd',
        'tests/presentation/test_replay_readability.gd', 'generated/arenas/arena_skirmish_v2.json',
    ]
    seen = set()
    while dependencies:
        relative = dependencies.pop()
        if relative in seen:
            continue
        seen.add(relative)
        path = CLIENT / relative
        if not path.exists():
            raise FileNotFoundError(relative)
        copy(path, relative, 'production_unchanged')
        if path.suffix in ('.gd', '.tscn', '.tres'):
            for referenced in re.findall(r'res://([^"\n]+\.(?:gd|tscn|tres|json))', path.read_text(encoding='utf-8')):
                if (CLIENT / referenced).exists():
                    dependencies.append(referenced)
    for path in sorted((CLIENT / '3d_models/Character').rglob('*.glb')):
        copy(path, path.relative_to(CLIENT).as_posix(), 'existing_local_rig_or_clip')
        sidecar = path.with_name(path.name + '.import')
        if sidecar.exists():
            copy(sidecar, sidecar.relative_to(CLIENT).as_posix(), 'existing_import_configuration')
    copy(CLIENT / 'LICENSE', 'LICENSE', 'repository_license')
    if not (output / 'project.godot').exists():
        raise FileNotFoundError('The experimental project.godot has not been created')
    result = {'project': str(output), 'files': manifest,
              'note': 'Actual local rig reuse; only this materialized project receives import outputs.'}
    (output.parent / (output.name + '-manifest.json')).write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({'project': str(output), 'files': len(manifest)}, indent=2))


if __name__ == '__main__':
    main()

"""Materialize a new isolated Godot project using byte-identical repository inputs.

Run with existing Python: prepare_project.py --output <unused directory>.
Import with the existing Godot 4.5 executable before opening the materialized
project. No dependency installation, network, or edits of the main client occur.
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
    parser.add_argument('--audit-only', action='store_true', help='No main scene, for original production-class reproduction')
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
        if path.is_file() and '.godot' not in path.parts and path.suffix != '.uid':
            if args.audit_only and path.name == 'project.godot':
                continue
            copy(path, path.relative_to(SOURCE).as_posix(), 'a1_4_experiment')
    previous = CLIENT / 'experiments/hp_link_viewer'
    for name in ('HpLinkFixture.gd', 'HpLinkPlayback.gd', 'fixtures/presentation_cases.json'):
        copy(previous / name, name, 'a1_3_unchanged')

    dependencies = [
        'core/Palette.gd',
        'scenes/presentation/Hero3D.tscn', 'scripts/combat_replay/ReplayCombatant3D.gd',
        'scripts/combat_replay/CombatReplayController.gd', 'scripts/combat_replay/CombatEventApplier.gd',
        'tests/combat_replay/test_replay_compatibility.gd', 'tests/presentation/test_replay_readability.gd',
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
    if args.audit_only:
        (output / 'project.godot').write_text(
            'config_version=5\n[application]\nconfig/name="HP Link Hero3D Audit"\n'
            'config/features=PackedStringArray("4.5", "GL Compatibility")\n'
            '[autoload]\nClientSettings="*res://ReadOnlyClientSettings.gd"\n'
            '[rendering]\nrenderer/rendering_method="gl_compatibility"\n', encoding='utf-8')
    elif not (output / 'project.godot').exists():
        raise FileNotFoundError('The experimental project.godot has not been created')
    result = {'project': str(output), 'audit_only': args.audit_only, 'files': manifest,
              'note': 'Original GLBs reused locally; no external assets acquired. Import outputs stay in this disposable project.'}
    (output.parent / (output.name + '-manifest.json')).write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({'project': str(output), 'files': len(manifest), 'audit_only': args.audit_only}, indent=2))


if __name__ == '__main__':
    main()

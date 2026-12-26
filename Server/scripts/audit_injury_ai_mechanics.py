"""AST proof that tactical preferences did not edit combat authority functions."""
import ast
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
FILES={
    "damage_resolution.py":["resolve_direct_damage","_deterministic_roll"],
    "impact_runtime.py":["apply_hit_reaction"],
    "guard_runtime.py":["resolve_defense","can_guard","enter_guard","enter_dodge"],
    "parry_runtime.py":["unavailable_reason","start_parry","try_resolve_parry","advance_parry"],
    "chain_runtime.py":["preview_chain","grant_initiative","record_outcome","advance_momentum"],
    "effect_runtime.py":["can_move","can_basic_attack","current_move_speed_cm_per_tick"],
    "stamina_runtime.py":["spend_stamina","restore_stamina","apply_stamina_regen_for_tick","basic_attack_stamina_cost"],
    "trauma_runtime.py":["apply_trauma","injury_penalty"],
    "trauma_pressure.py":["pressure"],
}


def hashes():
    result={}
    for file,names in FILES.items():
        tree=ast.parse((ROOT/"Server/app/services/combat_v2"/file).read_text())
        functions={node.name:node for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))}
        for name in names:
            result[file+":"+name]=hashlib.sha256(ast.dump(functions[name],include_attributes=False).encode()).hexdigest()
    for file in ("trauma_config.py","hit_location_config.py","chain_config.py","parry_config.py","defense_config.py","stat_formulas.py"):
        result[file]=hashlib.sha256((ROOT/"Server/app/services/combat_v2"/file).read_bytes()).hexdigest()
    return result


if __name__=="__main__":
    import sys
    p=ROOT/"artifacts/injury-ai-baseline/mechanics-hashes.json"
    if "--freeze" in sys.argv:
        assert not p.exists()
        p.write_text(json.dumps(hashes(),indent=2))
        print("Frozen",len(hashes()),"mechanics/config hashes")
    else:
        assert hashes()==json.loads(p.read_text())
        print("PASS unchanged",len(hashes()),"mechanics/config hashes")

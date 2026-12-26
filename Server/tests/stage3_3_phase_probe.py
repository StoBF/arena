"""Child-side phase stamps. Only used by the controlled dispatcher test.

The real training_compute.main still owns stdin/stdout, the sandbox and the
kernel. Never write a payload or credential to the diagnostic stderr channel.
"""
from pathlib import Path
import os
import runpy
import sys
import time


def stamp(phase, generation=0):
    data = (phase, os.getpid(), generation, time.time_ns(),
            time.perf_counter_ns(), time.process_time_ns())
    os.write(2, ("PRESSURE32 %s %d %d %d %d %d\n" % data).encode("ascii"))


if __name__ == "__main__":
    script = Path(__file__).resolve().parents[1] / "app/services/battle_execution/training_compute.py"
    assert Path(sys.argv[-1]).resolve() == script
    main = runpy.run_path(str(script), run_name="arena_practice_probe")["main"]
    core = main.__globals__
    isolate, compute = core["_isolate"], core["compute"]

    def measured_isolation():
        stamp("isolate_begin")
        isolate()
        stamp("isolate_complete")

    def measured_compute(request):
        generation = request["generation"]
        stamp("compute_begin", generation)
        from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
        run = CombatV2SimulationKernel.run_battle
        ticks = []

        def counted(self, *args, **kwargs):
            value = run(self, *args, **kwargs)
            ticks.append(value.total_ticks)
            return value

        CombatV2SimulationKernel.run_battle = counted
        try:
            result = compute(request)
        finally:
            CombatV2SimulationKernel.run_battle = run
        stamp("ticks:%d:%d" % (len(ticks), sum(ticks)), generation)
        stamp("compute_end", generation)
        return result

    core["_isolate"], core["compute"] = measured_isolation, measured_compute
    raise SystemExit(main())

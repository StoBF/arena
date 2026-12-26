---
description: Preserve replay event semantics while profiling presentation work and closing owned asynchronous requests.
applyTo: 'client/**/*.gd'
---

Batch presentation redraws such as HP and labels once per playback frame, while keeping logical actor-clock and event-state updates immediate. `AnimationPlayer.advance(0)` still evaluates the skeletal pose; memoize only unchanged clock and visual state, invalidate on new action/model/movement/control/traversal, and verify same-time changes and reverse seek. Cache model players weakly and validate their ownership after replacement.

An async UI method awaiting an autoload request can retain a GDScriptFunctionState after its node is freed. Use the existing weak-recipient callback path with session/epoch checks for disposable bindings. Keep request owners alive during exit, stop new periodic producers, drain nested HTTP nodes and request/retry bookkeeping through quiet frames, and route normal exit through the shared quit coordinator without cancelling or retrying pending writes.

Optional advertising uses root-owned PresentationHttpRequest transports and weak view callbacks. A threaded HTTPRequest owned by a disposable view can both strand its await and block view removal while native cancellation joins the request thread. Fence each response by its own flight/generation/signature so an old reply cannot clear a newer busy state; verify detach, reply while outside the tree, readd and overlapping requests with real delayed HTTP handshakes. Preserve anonymous delivery where supported.

Keep pending PNG decode tasks under the root-owned collector after their view disappears; poll completion and join finished tasks instead of waiting in the view's exit callback. Include presentation_decode_jobs in the quit drain. Shutdown disables shell processing, so a decode poller inside the shell is not a reliable completion owner. Preserve native HTTP deadline timers and timers with live awaiters when stopping periodic producers.

Profile the same recording, renderer, resolution, speed and camera before editing; capture CPU/process/draw attribution for the slowest frames. Keep all raw runs and disclose concurrent load. A headless microbenchmark does not replace matched graphical repetitions, exact event-order/final-state parity, or a fresh PCK check; test production window-close and QA-controlled exit separately and reject ObjectDB warnings.

For matched release timings, use one immutable external frame observer against the actual old/new PCKs with the same profiling flags. Equal flag names alone do not make runs comparable when one implementation adds phase counters or the observer reads extra per-frame fields. Keep such instrumented runs as causal diagnostics, then repeat uninstrumented graphical cohorts.

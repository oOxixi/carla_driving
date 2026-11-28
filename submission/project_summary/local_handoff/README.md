# Local Challenge Cup handoff archive

The [project evidence summary](../README.md) and the [current technical solution](../../current/technical_solution.md) remain the entry points for the final results. These documents preserve earlier measurements and planning decisions in their original experimental context.

- [Planning](planning/): the sprint plan, work split, and decisions about release gates. Branch names, owners, and milestones describe the historical plan.
- [Voice evaluation](voice/): cascade and server audio measurements, Windows reproduction notes, text regressions, and the historical voice interface contract. The [current voice evidence](../voice/) takes precedence for final measurements.
- [Layer diagnostic](../../../challenge/benchmark/LAYER_DIAGNOSTIC_20261111.md): offline comparison of Teacher output, Student heads, and the adapter. The original helper and its unit tests are in the benchmark directory.
- [Contract audit](../../../challenge/hil/CONTRACT_FIX_20261111.md) and [live trace](../../../challenge/hil/LIVE_CONTRACT_TRACE_20261111.md): trace correlation and evidence limits. These helper modules have no production call sites in this import.
- [Control and scenario interfaces](controls/): historical lateral control, safety arbitration, and scenario runner handoff notes.

# Continuous sowing runtime regression

`ContinuousSowing.cs` is a trusted external adapter for
[RimWorldTestFramework](https://github.com/ZadesSC/RimWorldTestFramework).
It runs actual vanilla work-giver queries and sowing jobs in the game on both
supported engines. It is not included in the distributed mod.

Use the framework's installed `docs/extensions.md` and `docs/fixtures.md` to
configure legal standalone game references, the authorized launcher, a disposable
workspace, Harmony and the candidate HDH mod in that order. Set an
`extensionReferences` entry to the candidate engine's `HighDensityHydro.dll`.
Use `fixtureMode: "scenario"` and copy the `HdhSowingFixture.Contract` declaration
into `fixtureContract` (JSON uses camelCase property names).

If an existing Mods entry already exposes another HDH installation, preserve it.
Stage the candidate's runtime files under a distinct temporary package ID and
set `parameters.package` to that ID. Record the metadata change and verify that
the staged DLL hashes match the candidate. Do not enable the old and candidate
HDH packages together.

```sh
rwtf --config /absolute/local.json doctor --prepare-catalog-policy
rwtf --config /absolute/local.json build --version 1.6 --adapter /absolute/ContinuousSowing.cs
rwtf --config /absolute/local.json run --version 1.6 --case hdh.sowing --ticks 1200 --timeout 300 --tag sow16
rwtf --config /absolute/local.json validate /absolute/workspace/runs/sow16
```

Repeat with 1.7 and its matching assembly reference. Each run includes checkpoint
save/reload during an unfinished sowing job. Preserve original logs, events,
integrity/cleanup records and failed attempts outside Git.

Checks cover:

- Eight successive jobs on the same surface tile within 250 ticks, with storage
  updated in the completion tick and vanilla Plants experience/records retained.
- An incomplete plant cannot be stored; interrupting its job gives no credit.
- Two pre-created jobs competing for the final slot cannot produce excess plants
  or extra completed-sowing credit; Growing begins immediately.
- Rare-tick recovery and duplicate-transfer rejection.
- Crop changes while sowing.
- Ordinary hydroponics receives no HDH completion toil and keeps its physical plant.
- An unfinished saved job restores the extra toil and completes exactly once.
- Reducing Quantum density with two active sowing plants clears excess surface
  plants and stops their jobs when the remaining storage slot fills (issue #20).
- With VEF enabled, Quantum accepts all five extra sow tags while the basic bay
  retains its original categories. Installed oxyalgae and aquatic crops are also
  checked for selection eligibility; these checks do not assert special growth effects.

The fixture explicitly forces bay power and temporarily accelerates human
PlantWorkSpeed, restoring the original stat definition in `finally`. Human needs
remain enabled. These are focused assigned-job checks, not power-network tests,
a compatibility matrix, normal-duration labor measurements or a performance benchmark.

## Power readout regression

`PowerReadout.cs` provides case `hdh.power-readout` with
`PowerReadoutFixture.Contract` (`hdh-power-readout`). Use the same standalone
configuration procedure above, replacing the fixture contract and adapter path.
It uses a charged native battery, conduits, a Quantum bay, a disconnected Quantum
bay and a vanilla standing-lamp control. PowerOn is never forced.

The case checks that the inspector retains exactly one vanilla `PowerNeeded`
line, including while off, without substituting `PowerConsumptionMode`. It also
checks the translated active-power requirement label, pending/completed flicks,
measured battery drain, density and built-in sunlamp changes, disconnection and
checkpoint reload. The native completed flick action is invoked directly in a
zero-pawn fixture; this does not test a colonist walking to the switch. Repeat on
1.6 and 1.7 with their matching assembly references.

# Continuous harvest runtime regression

`ContinuousHarvest.cs` is the matching adapter for HDH harvesting. Configure it
exactly as above, using `HdhHarvestFixture.Contract` for `fixtureContract`, and run
case `hdh.harvest`:

```sh
rwtf --config /absolute/local.json build --version 1.6 --adapter /absolute/ContinuousHarvest.cs
rwtf --config /absolute/local.json run --version 1.6 --case hdh.harvest --ticks 600 --timeout 500 --tag harv16
rwtf --config /absolute/local.json validate /absolute/workspace/runs/harv16
```

Checks cover:

- Each collected surface tile is refilled from storage in the same tick.
- One vanilla harvest job keeps collecting refilled plants up to vanilla's 2400-work
  batch (twelve rice), and a later job gets its own batch even though vanilla pools jobs.
- Every stored rice plant is collected once; the bay returns to Sowing immediately.
- A regrowing crop (`Plant_Berry`) is buffered on collection and returns to Growing
  with all sixteen plants at its cut-back growth.
- A rare-tick final wave stays in Harvest until those plants are collected.
- Ordinary hydroponics harvesting is unaffected.
- An unfinished harvest job with an HDH-queued replacement survives checkpoint reload.

The same interventions as the sowing fixture apply, plus a forced Harvest stage.

# Rim Plant Species Xeno harvest regression

`ContinuousHarvestXeno.cs` covers plants from Rim Plant Species Xeno
(`RedstonePanda.PlantSpeciesXeno`), whose `XenoPlant.Plant_MultiHarvest` overrides
`PlantCollected` without calling base for regrowing harvests. Load Harmony, Rim Plant
Species Xeno and the staged candidate in that order, use
`HdhXenoHarvestFixture.Contract` for `fixtureContract`, and run case `hdh.harvest-xeno`:

```sh
rwtf --config /absolute/local.json build --version 1.6 --adapter /absolute/ContinuousHarvestXeno.cs
rwtf --config /absolute/local.json run --version 1.6 --case hdh.harvest-xeno --ticks 600 --timeout 900 --tag xeno16
```

Checks cover:

- `XP_PlantSpeciesR` uses `Plant_MultiHarvest`, and its override carries the HDH prefix
  and postfix owned by `highdensityhydro.xenoplant.patch`.
- With the shipped def (harvestWork 500) every collected tile is refilled in the same
  tick, each job collects vanilla's batch (four plants already fill 2400 work), every
  stored plant is collected once, the bay returns to Growing at 0.30 growth with every
  plant and `XP_RPlantMeat` is placed.
- With harvestWork temporarily set to 200 the first job continues onto refilled tiles
  (twelve plants). The expected count is derived from the job's initial queue.
- A destroying variant (harvestAfterGrowth temporarily 0) takes the override's base
  call. The first job still gets the full batch, so the collection is not counted twice,
  and the bay resets to Sowing with no plants left.
- An unfinished Xeno harvest job survives checkpoint reload. Issue #28 logs a
  "Could not resolve reference" error on that reload, which makes the framework mark
  the run invalid even when every check passes.

Case `hdh.harvest-xeno-absent` in the same file runs without Xeno and checks that no
method is patched by `highdensityhydro.xenoplant.patch`. The def overrides are restored
in `finally`. Against an HDH build without the override patch, the refill and
continuation checks fail.

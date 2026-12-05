# Rim Plant Species Xeno harvest validation

Rim Plant Species Xeno (`RedstonePanda.PlantSpeciesXeno`) gives its plants the class
`XenoPlant.Plant_MultiHarvest`. That class overrides `Plant.PlantCollected`, and for a
regrowing plant collected in a harvest or cut job it does not call base. HDH's
`HarvestContinuationPatch` only patches `Plant.PlantCollected`, so for these plants the
same-tick tile refill and harvest-job continuation never ran. The bay's rare tick still
buffered and refilled them, so regrowth worked, but the tile stayed empty for up to 250
ticks and the harvest job ended after each wave.

`XenoPlantHarvestPatch` runs only when that mod is active. It applies the existing
prefix and postfix to the declared override. It never falls back to `Plant.PlantCollected`
and logs a warning if the override is missing. The override still calls base for
destroying harvests and non-job collection. For those nested calls, the vanilla prefix
skips instances of the patched type, so the job's batch counter is not charged twice.

## Executed checks, 2026-12-05

Both projects built through the shared packaging recipe with zero warnings/errors. The
unit test project builds, but its net48 runner needs Mono, which is not installed here.

All runs used RimWorldTestFramework remote mode on the Miyuki Linux test server
(1.6.4871 rev598, 1.7.5021 rev1365), because the Mac's game lease was held by another
agent. Rim Plant Species Xeno was the Workshop copy of 2026-12-05. Harmony was the
Workshop copy on 1.6 and the 3.0.1.0 snapshot on 1.7. Runtime evidence is functional
only, not performance.

`hdh.harvest-xeno` (`Tests/Rwtf/ContinuousHarvestXeno.cs`) passed all 55 checks on
1.6 (`xeno16-c`, `xeno16-r`) and 1.7 (`xeno17-a`, `xeno17-r`):

- The override carries prefix and postfix owned by `highdensityhydro.xenoplant.patch`.
- Shipped def (harvestWork 500): every collected tile was refilled in the same tick.
  Jobs collected 4, 4, 4 and 4 plants (four plants already fill the 2400-work batch).
  The bay returned to Growing with 16 plants at 0.30 growth.
- harvestWork 200: the first job continued onto refilled tiles and collected 12, then 4.
- Destroying variant (harvestAfterGrowth 0, which takes the override's base call): the
  first job still collected 12, not a halved batch. Surface never exceeded four plants,
  and the bay reset to Sowing with no plants left.
- An unfinished Xeno harvest job survived checkpoint reload and kept refilling.

The framework marks every run with a reload invalid because of a logged "Could not
resolve reference ... XP_PlantSpeciesR ... curParent=...:Harvest" message. This is the
known issue #28 (a reservation left on buffered cut-back plants). This change does not
fix it, and it is the only log error in these runs.

Negative control: the same case against the origin/master DLLs (`neg16-a`, `neg17-a`)
found no override patch. On both engines the refill checks failed (301 and 181 gap
ticks on 1.6, 76 and 106 on 1.7). The harvestWork 200 first job stopped at 3 (1.6) or 4
(1.7) plants instead of 12. Each regrowing cycle ended after one job because cut-back
plants stayed on their tiles until the rare tick. The destroying variant passed on 1.7, because
the old vanilla patch already sees the override's base call. It failed on 1.6, but that
run inherited the unfinished earlier cycle, so it shows nothing either way. The framework then stopped at the
fixture preflight, as intended for failed setup checks.

Without Xeno, `hdh.harvest` passed on 1.6 (`harv16-nox-a`) and 1.7 (`harv17-nox-b`), 40
checks each, framework-valid. The first 1.7 attempt (`harv17-nox-a`) was blocked before
any HDH code ran, because a fixture pawn spawn cell was not standable on that map. `hdh.harvest-xeno-absent`
found no method patched by the Xeno patch and the guard unset (`absent16-a`,
`absent17-a`, valid). No Xeno warning was logged.

The fixture forces bay power and the Harvest stage, accelerates PlantWorkSpeed and
temporarily changes the plant def, restoring it afterwards.

using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using HighDensityHydro;
using RimWorld;
using RimWorld.Planet;
using Rwtf;
using Verse;
using Verse.AI;
using Verse.AI.Group;

// Trusted external adapter for RimWorldTestFramework; never shipped as a gameplay mod.
// Requires Rim Plant Species Xeno (RedstonePanda.PlantSpeciesXeno): XP_PlantSpeciesR uses
// XenoPlant.Plant_MultiHarvest, whose PlantCollected override skips base for regrowing harvests.
public sealed class HdhXenoHarvestFixture : FixtureProvider
{
    public override FixtureContract Contract => new FixtureContract
    {
        Id = "hdh-xeno-harvest",
        Intent = "Rim Plant Species Xeno multi-harvest plants: harvest continuation through the override patch",
        HorizonTicks = 40000,
        Capabilities = new[] { "generated-map", "named-subjects", "save-reload" },
        Interventions = new[] { "storyteller-disabled", "random-diseases-disabled",
            "random-mental-states-disabled", "fixed-weather-temperature", "ambient-wildlife-disabled",
            "setup-pawn-world-retirement", "forced-bay-power", "forced-harvest-stage", "assigned-jobs",
            "accelerated-plant-work", "temporary-plant-def-overrides" },
        Invariants = new Dictionary<string, double> { { "population", 2 }, { "mapSize", 100 }, { "outdoorC", 21 } }
    };

    public override void Setup(Context c)
    {
        new MapRecipe { Seed = 43210, Size = 100, Biome = "Desert", Weather = "Clear", Temperature = 21 }.Generate(c);
        c.ConfigureEnvironment(new EnvironmentPolicy { Weather = "Clear", OutdoorC = 21, Storyteller = false,
            RandomDiseases = false, RandomMentalStates = false, SuppressWildlife = true });
        foreach (Pawn pawn in c.Map.mapPawns.AllPawnsSpawned.ToList())
        {
            pawn.GetLord()?.Notify_PawnLost(pawn, PawnLostCondition.ExitedMap);
            pawn.ownership?.UnclaimAll();
            pawn.jobs?.StopAll();
            pawn.DeSpawn();
            Find.WorldPawns.PassToWorld(pawn, PawnDiscardDecideMode.KeepForever);
        }

        foreach (IntVec3 cell in CellRect.CenteredOn(c.Map.Center, 15))
        {
            // Everything but pawns: chunks and other pass-through things also make cells unstandable.
            foreach (Thing thing in cell.GetThingList(c.Map).ToList())
                if (!(thing is Pawn))
                {
                    if (thing.def.destroyable) thing.Destroy();
                    else thing.DeSpawn();
                }
            c.Map.terrainGrid.SetTerrain(cell, TerrainDefOf.Concrete);
        }
        for (int i = 0; i < 2; i++)
        {
            Pawn pawn = c.SpawnPawn("grower" + i, "Colonist", c.Map.Center + new IntVec3(-3, 0, i), Faction.OfPlayer);
            pawn.skills.GetSkill(SkillDefOf.Plants).Level = 20;
            foreach (WorkTypeDef work in DefDatabase<WorkTypeDef>.AllDefsListForReading)
                pawn.workSettings.SetPriority(work, 0);
        }
    }

    public override void Validate(Context c, string stage)
    {
        bool passed = c.Map.Size.x == 100 && c.Map.Size.z == 100 && c.Actors.Count == 2 &&
            c.Actors.All(p => !p.Dead && !p.Downed) && Math.Abs(c.Map.mapTemperature.OutdoorTemp - 21) < .01;
        c.Check("fixture invariants " + stage, passed);
        c.Event("fixture-validation", new { stage, supported = true, passed, invariants = Contract.Invariants });
    }
}

public sealed class ContinuousHarvestXeno : Rwtf.Scenario
{
    const BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;
    const string Species = "XP_PlantSpeciesR", Produce = "XP_RPlantMeat", PatchOwner = "highdensityhydro.xenoplant.patch";
    const float Budget = 2400f;
    int reloadTotal;
    public override string Id => "hdh.harvest-xeno";
    public override string Intent => "Rim Plant Species Xeno Plant_MultiHarvest in an HDH mini bay: override patch present, same-tick refill, job continuation within the vanilla batch, regrowth buffering, destroying-variant guard and active-job reload";
    public override string EvidenceLevel => "assigned-job";
    public override string[] RequiredPackages => new[] { Environment.GetEnvironmentVariable("RWTF_PARAMETER_package") ?? "mapleapple.highdensityhydroponics.fixed.zouhb.zades", "redstonepanda.plantspeciesxeno" };
    public override string[] RequiredDefs => new[] { "HDH_Hydroponics_mini", Species, Produce };
    public override FixtureProvider Fixture => new HdhXenoHarvestFixture();

    static FieldInfo Field(string name) => typeof(Building_HighDensityHydro).GetField(name, Private);
    static object Get(Building_HighDensityHydro bay, string name) => Field(name).GetValue(bay);
    static void Call(Building_HighDensityHydro bay, string name, params object[] args) =>
        typeof(Building_HighDensityHydro).GetMethod(name, Private).Invoke(bay, args);
    static string Stage(Building_HighDensityHydro bay) => Get(bay, "_bayStage").ToString();
    static int Buffer(Building_HighDensityHydro bay) => (int)Get(bay, "_numStoredPlantsBuffer");
    static int Surface(Building_HighDensityHydro bay) => bay.PlantsOnMe.Count();
    static int MatureSurface(Building_HighDensityHydro bay) => bay.PlantsOnMe.Count(p => p.Growth >= .999f);
    static int Remaining(Building_HighDensityHydro bay) => bay.StoredPlantCount + Surface(bay);
    static void Power(Building_PlantGrower bay) => bay.GetComp<CompPowerTrader>().PowerOn = true;
    static int Items(Context c, ThingDef def) => c.Map.listerThings.ThingsOfDef(def).Sum(t => t.stackCount);
    static int Harvested(Pawn pawn) => (int)pawn.records.GetValue(RecordDefOf.PlantsHarvested);

    // Harmony is read by reflection so the adapter needs no Harmony compile reference.
    static string[] PatchOwners(MethodBase method, string kind)
    {
        Type harmony = GenTypes.GetTypeInAnyAssembly("HarmonyLib.Harmony");
        object info = harmony?.GetMethod("GetPatchInfo", BindingFlags.Public | BindingFlags.Static)?.Invoke(null, new object[] { method });
        if (info == null) return new string[0];
        var patches = (IEnumerable)(info.GetType().GetProperty(kind)?.GetValue(info) ?? info.GetType().GetField(kind)?.GetValue(info));
        if (patches == null) return new string[0];
        return patches.Cast<object>().Select(p => (string)p.GetType().GetField("owner")?.GetValue(p)).ToArray();
    }

    // Fill storage with mature plants and spawn the first wave exactly as the rare tick does.
    static void Ready(Building_HighDensityHydro bay, ThingDef crop)
    {
        ((IPlantToGrowSettable)bay).SetPlantDefToGrow(crop);
        Call(bay, "ResetPlantStateForSowing", true);
        Call(bay, "ForceHarvestReadyForDev");
        Call(bay, "HandleHarvest");
    }

    // Expected plants in one job: vanilla's initial queue, then HarvestContinuationPatch's rule
    // (collected + queued + next <= 2400) for each same-tick replacement from storage.
    static int ExpectedJob(int initial, int stored, float work)
    {
        int queued = initial, total = 0;
        float collected = 0f;
        while (queued > 0)
        {
            queued--; total++; collected += work;
            if (stored > 0)
            {
                stored--;
                if (collected + queued * work + work <= Budget) queued++;
            }
        }
        return total;
    }

    static bool ended;
    // Plants in vanilla's job before the driver takes its first target.
    static int initialTargets;

    static Job AssignHarvest(Context c, Pawn pawn, IntVec3 cell)
    {
        typeof(WorkGiver_Grower).GetField("wantedPlantDef", BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public).SetValue(null, null);
        var giver = new WorkGiver_GrowerHarvest { def = c.Def<WorkGiverDef>("GrowerHarvest") };
        if (!giver.HasJobOnCell(pawn, cell))
            throw new Unsupported("Vanilla rejected harvest cell " + cell + ": plant=" + cell.GetPlant(c.Map));
        Job job = giver.JobOnCell(pawn, cell);
        job.playerForced = true;
        initialTargets = job.targetQueueA?.Count ?? 0;
        ended = false;
        pawn.jobs.StartJob(job, JobCondition.InterruptForced);
        if (pawn.CurJob == job)
            pawn.jobs.curDriver.AddFinishAction(condition =>
            {
                ended = true;
                c.Event("assigned-harvest-ended", new { condition = condition.ToString(), tick = c.Tick });
            });
        else
            ended = true;
        c.Event("assigned-harvest", new { tick = c.Tick, started = pawn.CurJob == job, initialTargets, queue = job.targetQueueA?.Count ?? 0,
            targetA = job.targetA.ToString(), pawnAt = pawn.Position.ToString() });
        return job;
    }

    sealed class JobResult { public int Initial; public int Expected; public int Collected; public int Gaps; public int Violations; public int MaxSurface; }

    // Runs one harvest job. A gap is a tick in Harvest with stock left but fewer mature surface plants
    // than tiles: without the override patch a collected Xeno plant stays cut back on its tile until the rare tick.
    JobResult RunJob(Context c, Building_HighDensityHydro bay, Pawn pawn, string label, bool destroys, int harvestedBefore)
    {
        int cells = bay.def.size.x * bay.def.size.z, capacity = bay.MaxPlantCapacity;
        var result = new JobResult();
        int records = Harvested(pawn), storedAtStart = bay.StoredPlantCount;
        Plant target = bay.PlantsOnMe.FirstOrDefault(p => p.Growth >= .999f) ?? bay.PlantsOnMe.First();
        AssignHarvest(c, pawn, target.Position);
        result.Initial = initialTargets;
        result.Expected = ExpectedJob(result.Initial, storedAtStart, target.def.plant.harvestWork);
        int start = c.Tick;
        c.Wait(() =>
        {
            result.MaxSurface = Math.Max(result.MaxSurface, Surface(bay));
            if (Stage(bay) == "Harvest")
            {
                if (bay.StoredPlantCount > 0 && MatureSurface(bay) < cells) result.Gaps++;
                int collectedSoFar = harvestedBefore + Harvested(pawn) - records;
                int accounted = bay.StoredPlantCount + Surface(bay) + (destroys ? collectedSoFar : Buffer(bay));
                if (accounted != capacity) result.Violations++;
            }
            if ((c.Tick - start) % 25 == 0)
                c.Event("harvest-progress", new { label, tick = c.Tick, stored = bay.StoredPlantCount, surface = Surface(bay),
                    mature = MatureSurface(bay), buffer = Buffer(bay), job = pawn.CurJobDef?.defName, queue = pawn.CurJob?.targetQueueA?.Count ?? -1 });
            return ended;
        }, 3000, 90, label + " job did not finish");
        result.Collected = Harvested(pawn) - records;
        c.Event("harvest-job", new { label, initial = result.Initial, expected = result.Expected, collected = result.Collected,
            gaps = result.Gaps, violations = result.Violations, maxSurface = result.MaxSurface,
            stored = bay.StoredPlantCount, surface = Surface(bay), buffer = Buffer(bay), stage = Stage(bay), tick = c.Tick });
        return result;
    }

    // Harvests a ready bay to completion with successive vanilla jobs and checks the outcome.
    void HarvestCycle(Context c, Building_HighDensityHydro bay, Pawn pawn, ThingDef crop, string label, bool expectContinuation)
    {
        int capacity = bay.MaxPlantCapacity, cells = bay.def.size.x * bay.def.size.z;
        bool destroys = crop.plant.HarvestDestroys;
        ThingDef produce = c.Def<ThingDef>(Produce);
        int items = Items(c, produce);
        c.Check(label + ": rare-tick first wave", Stage(bay) == "Harvest" && Surface(bay) == cells && bay.StoredPlantCount == capacity - cells,
            new { stage = Stage(bay), surface = Surface(bay), stored = bay.StoredPlantCount, capacity });
        var jobs = new List<JobResult>();
        int harvested = 0;
        for (int i = 0; i < 12 && Stage(bay) == "Harvest" && bay.PlantsOnMe.Any(p => p.Growth >= .999f); i++)
        {
            JobResult job = RunJob(c, bay, pawn, label + " job " + i, destroys, harvested);
            harvested += job.Collected;
            jobs.Add(job);
        }
        int collected = jobs.Sum(j => j.Collected), yield = Items(c, produce) - items;
        JobResult first = jobs.FirstOrDefault();
        c.Event("harvest-cycle", new { label, harvestWork = crop.plant.harvestWork, crop.plant.harvestAfterGrowth, destroys,
            jobs = jobs.Select(j => j.Collected).ToArray(), expectedFirst = first?.Expected, initialFirst = first?.Initial,
            collected, yield, stage = Stage(bay), stored = bay.StoredPlantCount, buffer = Buffer(bay), surface = Surface(bay),
            growth = bay.PlantGrowth, capacity });
        c.Check(label + ": first job collects the vanilla 2400-work batch (calibrated from harvestWork and the initial queue)",
            first != null && first.Collected == first.Expected, new { first = first?.Collected, expected = first?.Expected, initial = first?.Initial });
        if (expectContinuation)
            c.Check(label + ": first job continues past the initial surface wave", first != null && first.Collected > first.Initial,
                new { first = first?.Collected, initial = first?.Initial });
        c.Check(label + ": every collected tile refilled in the same tick", jobs.Count > 0 && jobs.All(j => j.Gaps == 0), new { gaps = jobs.Sum(j => j.Gaps) });
        c.Check(label + ": plants conserved (stored + surface + " + (destroys ? "collected" : "buffer") + " = capacity)",
            jobs.All(j => j.Violations == 0), new { violations = jobs.Sum(j => j.Violations) });
        c.Check(label + ": surface never exceeds the tile count", jobs.All(j => j.MaxSurface <= cells), new { max = jobs.Select(j => j.MaxSurface).DefaultIfEmpty(0).Max(), cells });
        c.Check(label + ": every stored plant collected exactly once", collected == capacity, new { collected, capacity, jobs = jobs.Count });
        c.Check(label + ": " + Produce + " placed", yield > 0, new { yield });
        if (destroys)
        {
            c.Check(label + ": resets to Sowing with no plants left", Stage(bay) == "Sowing" && bay.StoredPlantCount == 0 && Buffer(bay) == 0 &&
                Surface(bay) == 0 && c.Map.listerThings.ThingsOfDef(crop).Count == 0,
                new { stage = Stage(bay), stored = bay.StoredPlantCount, buffer = Buffer(bay), surface = Surface(bay), onMap = c.Map.listerThings.ThingsOfDef(crop).Count });
        }
        else
        {
            c.Check(label + ": returns to Growing with every plant", Stage(bay) == "Growing" &&
                bay.StoredPlantCount == capacity && Buffer(bay) == 0 && Surface(bay) == 0,
                new { stage = Stage(bay), stored = bay.StoredPlantCount, buffer = Buffer(bay), surface = Surface(bay) });
            c.Check(label + ": regrowth starts from cut-back growth", Math.Abs(bay.PlantGrowth - crop.plant.harvestAfterGrowth) < .01f,
                new { growth = bay.PlantGrowth, crop.plant.harvestAfterGrowth });
        }
    }

    public override void Setup(Context c)
    {
        ThingDef species = c.Def<ThingDef>(Species);
        Type plantType = species.thingClass;
        MethodInfo overrideMethod = plantType.GetMethod(nameof(Plant.PlantCollected), BindingFlags.Instance | BindingFlags.Public | BindingFlags.DeclaredOnly,
            null, new[] { typeof(Pawn), typeof(PlantDestructionMode) }, null);
        MethodInfo vanillaMethod = typeof(Plant).GetMethod(nameof(Plant.PlantCollected), new[] { typeof(Pawn), typeof(PlantDestructionMode) });
        string[] prefixes = overrideMethod == null ? new string[0] : PatchOwners(overrideMethod, "Prefixes");
        string[] postfixes = overrideMethod == null ? new string[0] : PatchOwners(overrideMethod, "Postfixes");
        Type continuation = typeof(Building_HighDensityHydro).Assembly.GetType("HighDensityHydro.HarvestContinuationPatch");
        object guardType = continuation?.GetField("OverridePatchedPlantType", BindingFlags.Static | BindingFlags.NonPublic)?.GetValue(null);
        c.Event("xeno-def", new { thingClass = plantType?.FullName, species.plant.harvestWork, species.plant.harvestAfterGrowth,
            species.plant.growDays, species.plant.harvestYield, sowTags = species.plant.sowTags?.ToArray(),
            overridePrefixes = prefixes, overridePostfixes = postfixes,
            vanillaPrefixes = PatchOwners(vanillaMethod, "Prefixes"), vanillaPostfixes = PatchOwners(vanillaMethod, "Postfixes"),
            guardType = (guardType as Type)?.FullName,
            mods = LoadedModManager.RunningModsListForReading.Select(m => m.PackageId + " @ " + m.RootDir).ToArray() });
        c.Check("XP_PlantSpeciesR uses XenoPlant.Plant_MultiHarvest with a declared PlantCollected override",
            plantType?.FullName == "XenoPlant.Plant_MultiHarvest" && overrideMethod != null, new { thingClass = plantType?.FullName });
        c.Check("override has HDH prefix and postfix owned by " + PatchOwner, prefixes.Contains(PatchOwner) && postfixes.Contains(PatchOwner),
            new { prefixes, postfixes });
        c.Check("nested base-call guard is bound to the patched override type", ReferenceEquals(guardType, plantType));
        c.Check("XP_PlantSpeciesR is a regrowing crop", species.plant.harvestAfterGrowth > 0f && !species.plant.HarvestDestroys);

        var bay = (Building_HighDensityHydro)c.Spawn("bay", "HDH_Hydroponics_mini", c.Map.Center, faction: Faction.OfPlayer);
        Power(bay);
        c.Check("mini bay accepts XP_PlantSpeciesR (Hydroponic sow tag)", PlantUtility.CanSowOnGrower(species, bay), new { sowTag = bay.def.building.sowTag });
        Pawn first = c.Subject<Pawn>("grower0");

        List<StatModifier> original = first.def.statBases;
        float work = species.plant.harvestWork, after = species.plant.harvestAfterGrowth;
        first.def.statBases = new List<StatModifier>(original ?? new List<StatModifier>());
        first.def.statBases.RemoveAll(s => s.stat == StatDefOf.PlantWorkSpeed);
        first.def.statBases.Add(new StatModifier { stat = StatDefOf.PlantWorkSpeed, value = 100f });
        try
        {
            // Shipped def (harvestWork 500): four plants already fill the 2400 batch, so no continuation fits.
            Ready(bay, species);
            HarvestCycle(c, bay, first, species, "shipped def", false);

            // Lighter harvest work (200, rice-like) so continuation onto refilled tiles is observable.
            species.plant.harvestWork = 200f;
            Ready(bay, species);
            HarvestCycle(c, bay, first, species, "harvestWork 200", true);

            // Destroying variant: the override calls base, so both patches see the same collection.
            // The nested-call guard must keep the batch at the full budget and the refill single.
            species.plant.harvestAfterGrowth = 0f;
            c.Check("destroying variant takes the override's base-call branch", species.plant.HarvestDestroys);
            Ready(bay, species);
            HarvestCycle(c, bay, first, species, "destroying variant", true);
        }
        finally
        {
            species.plant.harvestWork = work;
            species.plant.harvestAfterGrowth = after;
            first.def.statBases = original;
        }
        c.Event("xeno-checks-complete", new { tick = c.Tick, scope = "assigned vanilla harvest jobs with accelerated work stat and temporary def overrides; no performance claim" });
    }

    public override void Assert(Context c)
    {
        var bay = c.Subject<Building_HighDensityHydro>("bay");
        Pawn pawn = c.Subject<Pawn>("grower0");
        Power(bay);
        Ready(bay, c.Def<ThingDef>(Species));
        reloadTotal = Remaining(bay);
        AssignHarvest(c, pawn, bay.PlantsOnMe.First().Position);
        Job job = pawn.CurJob;
        int start = c.Tick;
        c.Wait(() =>
        {
            if ((c.Tick - start) % 100 == 0)
                c.Event("reload-progress", new { tick = c.Tick, job = pawn.CurJobDef?.defName, toil = pawn.jobs.curDriver?.CurToilString,
                    pos = pawn.Position.ToString(), stored = bay.StoredPlantCount, surface = Surface(bay), buffer = Buffer(bay) });
            return Remaining(bay) < reloadTotal;
        }, 4000, 90, "reload harvest did not collect");
        c.Check("checkpoint contains unfinished Xeno harvest job with the tile refilled", pawn.CurJob == job && MatureSurface(bay) == 4 &&
            Remaining(bay) == reloadTotal - 1 && Buffer(bay) == 1, new { surface = Surface(bay), mature = MatureSurface(bay), remaining = Remaining(bay), buffer = Buffer(bay) });
        reloadTotal = Remaining(bay);
    }

    public override void AfterReload(Context c)
    {
        var bay = c.Subject<Building_HighDensityHydro>("bay");
        Pawn pawn = c.Subject<Pawn>("grower0");
        Power(bay);
        c.Event("restored-harvest-state", new { tick = c.Tick, job = pawn.CurJobDef?.defName, stored = bay.StoredPlantCount,
            surface = Surface(bay), stage = Stage(bay), buffer = Buffer(bay), queue = pawn.CurJob?.targetQueueA?.Count ?? -1 });
        c.Check("restored state accounts for every Xeno plant", pawn.CurJobDef == JobDefOf.Harvest && Remaining(bay) == reloadTotal &&
            Buffer(bay) == 1 && bay.CurrentPlantedDef?.defName == Species);
        c.Wait(() => Remaining(bay) < reloadTotal, 3000, 60, "restored harvest job did not continue");
        c.Check("restored job keeps refilling and buffering", (MatureSurface(bay) == 4 || bay.StoredPlantCount == 0) && Buffer(bay) >= 2,
            new { surface = Surface(bay), mature = MatureSurface(bay), buffer = Buffer(bay) });
        // With `run --rendered` the runner captures a frame at the map center; zoom in on the bay for it.
        if (Environment.GetEnvironmentVariable("RWTF_RENDERED") == "1")
        {
            MethodInfo setRoot = Find.CameraDriver.GetType().GetMethod("SetRootPosAndSize", BindingFlags.Instance | BindingFlags.Public);
            setRoot?.Invoke(Find.CameraDriver, new object[] { bay.TrueCenter(), 11f });
            c.Event("render-camera", new { zoomed = setRoot != null, surface = Surface(bay), buffer = Buffer(bay), stored = bay.StoredPlantCount });
        }
    }
}

// Run without Rim Plant Species Xeno: the optional patch must stay inactive and leave no Harmony patches.
public sealed class XenoPatchInactive : Rwtf.Scenario
{
    public override string Id => "hdh.harvest-xeno-absent";
    public override string Intent => "without Rim Plant Species Xeno the optional override patch applies nothing";
    public override string EvidenceLevel => "direct-api";
    public override string[] RequiredPackages => new[] { Environment.GetEnvironmentVariable("RWTF_PARAMETER_package") ?? "mapleapple.highdensityhydroponics.fixed.zouhb.zades" };
    public override string[] RequiredDefs => new[] { "HDH_Hydroponics_mini" };
    public override FixtureProvider Fixture => new HdhXenoHarvestFixture();

    public override void Setup(Context c)
    {
        Type harmony = GenTypes.GetTypeInAnyAssembly("HarmonyLib.Harmony");
        var patched = ((IEnumerable)harmony.GetMethod("GetAllPatchedMethods", BindingFlags.Public | BindingFlags.Static).Invoke(null, null)).Cast<MethodBase>().ToList();
        MethodInfo getInfo = harmony.GetMethod("GetPatchInfo", BindingFlags.Public | BindingFlags.Static);
        var xenoOwned = new List<string>();
        foreach (MethodBase method in patched)
        {
            object info = getInfo.Invoke(null, new object[] { method });
            var owners = (IEnumerable)(info.GetType().GetProperty("Owners")?.GetValue(info) ?? info.GetType().GetField("Owners")?.GetValue(info));
            if (owners != null && owners.Cast<string>().Contains("highdensityhydro.xenoplant.patch"))
                xenoOwned.Add(method.DeclaringType?.FullName + "." + method.Name);
        }
        Type continuation = typeof(Building_HighDensityHydro).Assembly.GetType("HighDensityHydro.HarvestContinuationPatch");
        object guardType = continuation?.GetField("OverridePatchedPlantType", BindingFlags.Static | BindingFlags.NonPublic)?.GetValue(null);
        bool xenoActive = ModsConfig.ActiveModsInLoadOrder.Any(m => m.SamePackageId("RedstonePanda.PlantSpeciesXeno", true));
        c.Event("xeno-absent", new { patchedMethods = patched.Count, xenoOwned, guard = (guardType as Type)?.FullName, xenoActive,
            xenoType = GenTypes.GetTypeInAnyAssembly("XenoPlant.Plant_MultiHarvest")?.FullName });
        c.Check("Rim Plant Species Xeno is not active", !xenoActive);
        c.Check("no methods patched by highdensityhydro.xenoplant.patch", xenoOwned.Count == 0, new { xenoOwned });
        c.Check("nested base-call guard stays unset", continuation != null && guardType == null);
    }

    public override void Assert(Context c) { }
}

using System;
using System.Diagnostics.CodeAnalysis;
using System.Linq;
using System.Reflection;
using HarmonyLib;
using RimWorld;
using Verse;

namespace HighDensityHydro
{
    // Rim Plant Species Xeno's Plant_MultiHarvest overrides PlantCollected and skips base for
    // regrowing plants, so the vanilla HarvestContinuationPatch never sees those harvests.
    // Apply the same prefix/postfix to that override, only when the mod is active.
    [ExcludeFromCodeCoverage]
    [StaticConstructorOnStartup]
    public static class XenoPlantHarvestPatch
    {
        private const string XenoPackageId = "RedstonePanda.PlantSpeciesXeno";

        static XenoPlantHarvestPatch()
        {
            try
            {
                // ignorePostfix: a Workshop copy duplicated by a local one gets a "_steam" suffix.
                if (!ModsConfig.ActiveModsInLoadOrder.Any(m => m.SamePackageId(XenoPackageId, ignorePostfix: true)))
                    return;

                Type plantType = AccessTools.TypeByName("XenoPlant.Plant_MultiHarvest");
                // DeclaredMethod: never fall back to re-patching Plant.PlantCollected.
                MethodInfo original = plantType == null
                    ? null
                    : AccessTools.DeclaredMethod(plantType, nameof(Plant.PlantCollected),
                        new[] { typeof(Pawn), typeof(PlantDestructionMode) });
                if (original == null || !typeof(Plant).IsAssignableFrom(plantType))
                {
                    Log.Warning("[HDH] Rim Plant Species Xeno is active but Plant_MultiHarvest.PlantCollected was not found; continuous harvest is disabled for its plants.");
                    return;
                }

                new Harmony("highdensityhydro.xenoplant.patch").Patch(original,
                    prefix: new HarmonyMethod(typeof(HarvestContinuationPatch), nameof(HarvestContinuationPatch.Prefix)),
                    postfix: new HarmonyMethod(typeof(HarvestContinuationPatch), nameof(HarvestContinuationPatch.Postfix)));
                HarvestContinuationPatch.OverridePatchedPlantType = plantType;
            }
            catch (Exception ex)
            {
                Log.Warning($"[HDH] Could not patch Rim Plant Species Xeno harvest: {ex}");
            }
        }
    }
}

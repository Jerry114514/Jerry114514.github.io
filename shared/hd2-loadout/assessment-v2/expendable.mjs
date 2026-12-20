import {stratagemTableValue} from './strategic.mjs';
import {isExpendableSupport} from './resources.mjs';

// Launchers delivered per call, from the drop descriptions on each equipment
// page. This is logistics throughput. The second launcher is never carried
// as reserve ammunition in the physical encounter.
const launchersPerDrop = {
  support_eat_17_expendable_anti_tank: 2,
  support_eat_411_leveller: 1,
  support_eat_700_incendiary: 2,
  support_mls_4x_commando: 1,
  support_ms_11_missile_silo: 1,
};

// Use a field-specific observed upgrade when there is no aggregate row.
// Record which variant supplied each value rather than inferring ship bonuses.
export function expendableProfile(item, row, scenario) {
  if (!isExpendableSupport(row)) return null;
  const cooldown = stratagemTableValue(item, 'cooldown', ['With All Upgrades', 'With Morale Augmentation', 'Standard']);
  const arrival = stratagemTableValue(item, 'call_in_time', ['With All Upgrades', 'Upgraded', 'Standard']);
  const count = launchersPerDrop[item.id] ?? null;
  const cycle = cooldown?.value > 0 && arrival?.value >= 0 ? cooldown.value + arrival.value : null;
  return {launchers_per_drop:count, cooldown_s:cooldown?.value ?? null, call_in_s:arrival?.value ?? null,
    cooldown_variant:cooldown?.variant ?? null, call_in_variant:arrival?.variant ?? null, cycle_s:cycle,
    window_s:scenario.heavy_seconds, source_url:item.source_url, source_ref:row.facts.source_ref};
}

// The additive heavy reference is a pair per window. Count the contribution
// of a single kill as well. For the lower stock trial only one round per whole
// drop is unavailable; each extra launcher still has its own original stock.
function heavyDropFraction(heavy, count, required) {
  const samples = (heavy.cases ?? []).flatMap(c => {
    const trial = c.best?.scoring.initial;
    const full = trial?.full_stock?.kills_in_window, short = trial?.one_round_short?.kills_in_window;
    if (!Number.isFinite(full) || !Number.isFinite(short)) return [];
    return [(Math.min(required, count * full) + Math.min(required, (count - 1) * full + short)) / (2 * required)];
  });
  return samples.length ? samples.reduce((a,b) => a+b, 0) / samples.length : null;
}

export function applyExpendableScores(row, profile, scenario) {
  if (!profile) return;
  const {cycle_s:cycle, window_s:window, launchers_per_drop:count} = profile;
  const known = cycle > 0 && window > 0 && count > 0;
  const availability = known ? Math.min(1, count * window / cycle) : null;
  const heavyFraction = known ? heavyDropFraction(row.heavy_assessment, count, scenario.heavy_count) : null;
  const scale = scenario.score_scale;
  const roles = {...row.dimensions, anti_heavy:row.heavy_assessment, endurance:row.endurance, demolition:row.demolition_assessment};
  for (const [role, value] of Object.entries(roles)) {
    const burst = 'burst_score' in value ? value.burst_score : value.score;
    const key = value.score_origin === 'MANUAL_CALIBRATED' ? 'calculated_score' : 'score';
    value.burst_score = burst;
    value.contribution_kind = 'AUXILIARY_ADDITION';
    if (burst === 0) {
      value[key] = 0;
      continue;
    }
    if (role === 'anti_heavy') {
      // A full reference delivery per window earns the ordinary pass score.
      // Use the per-drop fraction here; a two-launcher pod was counted above.
      value[key] = heavyFraction === null ? null
        : (scale?.previous_pass ?? 60) * heavyFraction * Math.min(1, window / cycle);
    } else {
      value[key] = Number.isFinite(burst) && known ? burst * availability : null;
    }
  }
  row.expendable_profile = {...profile, launcher_window_share:availability, heavy_pair_fraction_per_drop:heavyFraction,
    timing_basis:'ENGINEERING_REFERENCE_WINDOW_OVER_COOLDOWN_PLUS_ARRIVAL',
    heavy_basis:'MEAN_FULL_DROP_AND_ONE_ROUND_SHORT; FINITE_PERSONAL_STOCK_FOR_ENCOUNTER'};
}

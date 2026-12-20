import {equipmentIDs} from '../engine/common.mjs';
import {propose} from '../engine/sampling.mjs';
import {uniformInt} from '../engine/rng.mjs';

export const RECENT_LOADOUT_LIMIT = 4;

export function recentItemCounts(history, fixed) {
  const counts = new Map();
  if (!Array.isArray(history)) return counts;
  const locked = new Set(fixed);
  for (const kit of history.slice(-RECENT_LOADOUT_LIMIT)) {
    if (!kit || !Array.isArray(kit.stratagems) || kit.stratagems.length !== 4) continue;
    for (const id of new Set(equipmentIDs(kit))) {
      if (typeof id === 'string' && !locked.has(id)) counts.set(id, (counts.get(id) ?? 0) + 1);
    }
  }
  return counts;
}

// A bounded choice between random proposals. A necessary repeat stays eligible.
export function proposeWithVariety(prepared, rng, recent) {
  let chosen = propose(prepared, rng);
  if (!recent.size) return chosen;
  const overlap = kit => equipmentIDs(kit).reduce((sum, id) => sum + (recent.get(id) ?? 0), 0);
  let best = overlap(chosen);
  for (let n = 1; n < 3 && best > 0; n++) {
    const alternative = propose(prepared, rng);
    const cost = overlap(alternative);
    if (cost < best) { chosen = alternative; best = cost; }
  }
  return chosen;
}

export function repairSampleIndex(ids, rng, recent, hint) {
  if (!recent.size && !hint) return uniformInt(ids.length, rng);
  const weights = ids.map(id => (hint ? hint(id) : 1) / (1 + 3 * (recent.get(id) ?? 0)));
  let target = rng() / 0x100000000 * weights.reduce((sum, w) => sum + w, 0);
  for (let i = 0; i < weights.length - 1; i++) {
    target -= weights[i];
    if (target < 0) return i;
  }
  return weights.length - 1;
}

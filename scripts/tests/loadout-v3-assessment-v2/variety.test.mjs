import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {seeded} from '../../../shared/hd2-loadout/engine/rng.mjs';
import {pools,propose} from '../../../shared/hd2-loadout/engine/sampling.mjs';
import {equipmentIDs} from '../../../shared/hd2-loadout/engine/common.mjs';
import {beginAssessmentDraw,stepAssessmentDraw} from '../../../shared/hd2-loadout/assessment-v2/draw.mjs';
import {recentItemCounts,proposeWithVariety,repairSampleIndex} from '../../../shared/hd2-loadout/assessment-v2/variety.mjs';

const read = name => JSON.parse(readFileSync(new URL('../../../shared/hd2-loadout/'+name,import.meta.url)));
const catalog = read('data/catalog.json'), model = read('assessment-v2/equipment.json');
const kit = {primary:'plas_1_scorcher',secondary:'gp_20_ultimatum',grenade:'g_48_giga_grenade',
  stratagems:['support_spear','backpack_b_1_supply_pack','deployable_gas_mines','deployable_flame_sentry']};

test('only four recent whole kits count and locked equipment is neutral', () => {
  const recent = recentItemCounts([{...kit,primary:'expired'},kit,kit,kit,kit],[kit.secondary]);
  assert.equal(recent.get(kit.primary),4);
  assert.equal(recent.has('expired'),false);
  assert.equal(recent.has(kit.secondary),false);
  assert.equal(recentItemCounts([null,{}],[]).size,0);
});

test('bounded proposals reduce repeats while still permitting them', () => {
  const prepared = pools(catalog), history = recentItemCounts([kit],[]);
  let original = 0, adjusted = 0;
  const overlaps = l => equipmentIDs(l).filter(id => history.has(id)).length;
  for (let seed=0;seed<1200;seed++) {
    const uniform = propose(prepared,seeded(seed));
    assert.deepEqual(proposeWithVariety(prepared,seeded(seed),new Map()),uniform);
    original += overlaps(uniform);
    adjusted += overlaps(proposeWithVariety(prepared,seeded(seed),history));
  }
  assert.ok(adjusted > 0 && adjusted < original/2);
  // A single legal replacement is still selectable even if recently seen.
  assert.equal(repairSampleIndex([kit.primary],seeded(1),history,()=>4),0);
});

test('history has no effect on seeded pure draws or a fully locked balanced kit', () => {
  const finish = options => {
    const task = beginAssessmentDraw(model,catalog,options);
    let result; do result=stepAssessmentDraw(task); while(result.status==='SEARCHING');
    return result;
  };
  for (const options of [{mode:'pure',seed:80},{mode:'assessment',seed:4,constraints:{locks:kit}}]) {
    assert.deepEqual(finish({...options,recent_loadouts:[kit,kit,kit,kit]}),finish(options));
  }
});

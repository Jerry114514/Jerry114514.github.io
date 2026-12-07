import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {applyExpendableScores, expendableProfile} from '../../../shared/hd2-loadout/assessment-v2/expendable.mjs';
import {contributionKind, SCORE_ROLES} from '../../../shared/hd2-loadout/assessment-v2/manual-scores.mjs';
import {evaluateAssessment, previewAssessment} from '../../../shared/hd2-loadout/assessment-v2/evaluate.mjs';
import {contributionScore} from '../../../shared/hd2-loadout/assessment-v2/score-scale.mjs';

const read = path => JSON.parse(readFileSync(new URL('../../../shared/hd2-loadout/'+path, import.meta.url)));
const model = read('assessment-v2/equipment.json'), catalog = read('data/catalog.json');
const row = id => model.equipment.find(r => r.equipment_id === id);
const commando = row('support_mls_4x_commando'), eat = row('support_eat_17_expendable_anti_tank');
const kit = {primary:'ar_23a_liberator_carbine', secondary:'gp_31_grenade_pistol', grenade:'g_6_frag',
  stratagems:[commando.equipment_id,'backpack_b_1_supply_pack','eagle_airstrike','orbital_gas_strike']};
const values = r => ({...r.dimensions, anti_heavy:r.heavy_assessment, endurance:r.endurance, demolition:r.demolition_assessment});

test('five expendable call-ins contribute once per role and remain outside the routine gun pool', () => {
  const expendables = model.equipment.filter(r => r.expendable_profile);
  assert.equal(expendables.length, 5);
  assert.equal(row('support_mgx_42_bullet_storm').expendable_profile, undefined);
  for (const r of expendables) {
    assert.equal(r.facts.refill.public, 0);
    assert.equal(r.facts.refill.portable, 0);
    for (const role of SCORE_ROLES) assert.equal(contributionKind(r, role), 'AUXILIARY_ADDITION');
    const equipped = {...kit, stratagems:[r.equipment_id, ...kit.stratagems.slice(1)]};
    const full = evaluateAssessment(equipped, model, catalog), quick = previewAssessment(equipped, model, catalog);
    assert.ok(!full.endurance_assessment.items.some(i => i.equipment_id === r.equipment_id));
    assert.ok(!full.medium_routes.witnesses.some(w => w.equipment_id === r.equipment_id));
    assert.ok(!full.gates.shared_resources.first_wave_actions?.some(s => s.weapon_id === r.equipment_id));
    for (const role of SCORE_ROLES) {
      const value = values(r)[role], expected = contributionScore(value.score, value.score_origin, model.scenario.score_scale);
      for (const evaluation of [full, quick]) {
        const d = evaluation.dimensions[role];
        assert.notEqual(d.selected_ordinary, r.equipment_id);
        const additions = d.contributions.filter(c => c.equipment_id === r.equipment_id);
        assert.equal(additions.length, expected === null ? 0 : 1, r.equipment_id+' '+role);
        if (additions.length) {
          assert.equal(additions[0].value, expected);
          assert.equal(additions[0].source, 'EXPENDABLE_CALL_IN_ADDITION');
        }
      }
    }
    assert.equal(full.dimensions.endurance.score, 100);
  }
});

test('the pair budget belongs to the whole drop and a slower call reduces automatic bonuses', () => {
  for (const [r, units, cd, arrival] of [[commando,1,114,4.75], [eat,2,66.5,3.75]]) {
    const p = r.expendable_profile;
    assert.equal(p.launchers_per_drop, units);
    assert.equal(p.cooldown_s, cd);
    assert.equal(p.call_in_s, arrival);
    assert.equal(p.heavy_pair_fraction_per_drop, 0.75);
    const heavy = contributionScore(r.heavy_assessment.score, undefined, model.scenario.score_scale);
    assert.ok(Math.abs(heavy - 60 * 0.75 * 20 / (cd + arrival)) < 1e-9);
    const slower = structuredClone(r);
    applyExpendableScores(slower, p, model.scenario);
    assert.deepEqual(values(slower), values(r));
    applyExpendableScores(slower, {...p, cycle_s:p.cycle_s*2}, model.scenario);
    for (const role of SCORE_ROLES) {
      const original = values(r)[role].score;
      assert.equal(values(slower)[role].score, original === null ? null : original / 2);
    }
  }
  assert.equal(eat.facts.inventory.total, 1);
  assert.ok(eat.heavy_assessment.score > commando.heavy_assessment.score);
  assert.equal(row('support_eat_411_leveller').heavy_assessment.score, 20);
  assert.equal(row('support_ms_11_missile_silo').heavy_assessment.score, 20);
  assert.equal(row('support_eat_700_incendiary').heavy_assessment.score, null);
});

test('an unavailable timing row leaves an automatic addition unresolved', () => {
  const profile = expendableProfile({id:commando.equipment_id,tables:[]}, commando, model.scenario);
  assert.equal(profile.cycle_s, null);
  const r = structuredClone(commando);
  applyExpendableScores(r, profile, model.scenario);
  assert.equal(r.heavy_assessment.score, null);
  assert.equal(r.dimensions.anti_medium.score, null);
});

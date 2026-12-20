// ---- the transcription model choices in settings (contract 3.3 asr.model and second_pass.model, 10.12, 10.13). Spliced into the harness like ui_inbox_scenarios.js.
async function openAsrSettings({lang, settings, locked = []}) {
  const w = await boot({lang, screen: 'settings', first: BODIES.current});
  w.saved = {...settings};
  const answer = () => reply(200, {effective: w.saved, file: {}, environment_keys: locked, restart_required: false});
  routes['GET /api/settings'] = answer;
  routes['PUT /api/settings'] = (call) => {
    if (w.fail) { const fail = w.fail; w.fail = null; return reply(fail.status, fail.body); }
    w.saved = {...w.saved, ...call.body};
    return answer();
  };
  routes['GET /api/providers'] = () => reply(200, {items: []});
  routes['GET /api/status'] = () => reply(200, {engine_version: '1.0', installation_method: 'cli', last_updated_at: null, sync: {state: 'connected', extra: []}});
  routes['GET /api/notes/migration'] = () => reply(200, {preview: {entries: [], conflicts: []}, migrated: false, task: null});
  await (await load('screens/settings.js')).mount(w.shell);
  await settle();
  return w;
}

Object.assign(scenarios, {
  async beamSize({lang, settings}) {
    await openAsrSettings({lang, settings});
    const field = () => q('[data-key="asr.beam_size"]');
    const input = () => field().querySelector('input');
    const initial = input().value, label = text(field().querySelector('label'));
    typeInto(input(), '9');
    await save();
    const error = text(field().querySelector('.err-text'));
    typeInto(input(), '1');
    await save();
    return {initial, label, error, saved: savedBodies()};
  },
  async asrModel({lang, settings}) {
    const w = await openAsrSettings({lang, settings});
    const field = q('[data-key="asr.model"]');
    const radios = () => qa('[data-key="asr.model"] input[type="radio"]').map((r) => ({value: r.value, checked: !!r.checked, label: text(r.parentNode)}));
    const seen = {nav: qa('nav a.chip').map(text), section: text(q('#s-asr h2')), label: text(field.querySelector('label')), help: text(field.querySelector('.help')),
      tags: text(field.querySelector('.tags')), explain: text(q('#s-asr .stack')), initial: radios(), bar: barText()};
    qa('[data-key="asr.model"] input[type="radio"]').find((r) => r.value === 'cohere-2').dispatchEvent({type: 'change'});
    seen.chosen = {bar: barText()};
    await save();
    seen.saved = {bodies: savedBodies(), saveOff: saveButton().disabled};
    w.fail = {status: 400, body: {field: 'second_pass.model', error: 'second_pass.model: Cohere 2 cannot be used for both passes'}};
    qa('[data-key="second_pass.model"] input[type="radio"]').find((r) => r.value === 'cohere-2').dispatchEvent({type: 'change'});
    await save();
    seen.refused = {field: text(q('[data-key="second_pass.model"] .err-text')), saves: savedBodies().length};
    return seen;
  },
  async secondPassModel({lang, settings}) {
    const w = await openAsrSettings({lang, settings});
    const field = q('[data-key="second_pass.model"]');
    const radios = () => qa('[data-key="second_pass.model"] input[type="radio"]').map((r) => ({value: r.value, checked: !!r.checked, label: text(r.parentNode)}));
    const seen = {label: text(field.querySelector('label')), help: text(field.querySelector('.help')), tags: text(field.querySelector('.tags')),
      explain: text(q('#s-asr .stack')), initial: radios(), bar: barText()};
    qa('[data-key="second_pass.model"] input[type="radio"]').find((r) => r.value === 'cohere-2').dispatchEvent({type: 'change'});
    seen.chosen = {bar: barText()};
    await save();
    seen.saved = {bodies: savedBodies(), saveOff: saveButton().disabled};
    w.fail = {status: 400, body: {field: 'second_pass.model', error: 'expected off, cohere-2 or whisper'}};
    qa('[data-key="second_pass.model"] input[type="radio"]').find((r) => r.value === 'off').dispatchEvent({type: 'change'});
    await save();
    seen.refused = {banner: text(q('.banner.err')), saves: savedBodies().length};
    return seen;
  },
});

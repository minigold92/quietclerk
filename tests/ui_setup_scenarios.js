// ---- the four-step setup wizard, the engine connect card, speed and accuracy, and the Settings tabs (design: docs/ui/redesign-0.0.17.html).
// Spliced into the harness like ui_inbox_scenarios.js: the real modules run against the fake DOM and every answer the engine gives is made up here.
const pause = (ms) => new Promise((resolve) => realSetTimeout(resolve, ms));
const reads = (path) => calls.filter((c) => c.method === 'GET' && c.path === path).length;
const attrOf = (el, name) => (el ? el.getAttribute(name) : null);
const classesOf = (el) => (attrOf(el, 'class') || '').split(/\s+/).filter(Boolean);
const mini = (b) => ({text: text(b), act: b.dataset.act || null, href: attrOf(b, 'href'), disabled: !!b.disabled});

// The engine as these screens see it: the settings (a PUT merges into them) and the engine list, both of which a scenario may change while
// it runs. The polls that take 3 s and 2 s in the browser take 15 ms here.
async function openWorld({lang, screen = 'setup', step = 0, settings, providers = [], locked = []}) {
  const w = await boot({lang, screen, wizardStep: step, first: BODIES.current});
  Object.assign(w, {saved: {...settings}, providers, nav: []});
  location.assign = (url) => { w.nav.push(url); };
  const answer = () => reply(200, {effective: w.saved, file: {}, environment_keys: locked, restart_required: false});
  routes['GET /api/settings'] = answer;
  routes['PUT /api/settings'] = (call) => { w.saved = {...w.saved, ...call.body}; return answer(); };
  routes['GET /api/providers'] = () => reply(200, {items: w.providers});
  routes['GET /api/notes/migration'] = () => reply(200, {preview: {entries: [], conflicts: []}, migrated: false, task: null});
  routes['GET /api/status'] = () => reply(200, {engine: 'ready', paused: false, counts: {}, current_job: null, providers: [], sync: {state: 'connected'},
    engine_version: '1.0', installation_method: 'cli', last_updated_at: null});
  Object.assign((await load('lib/poll.js')).timing, {pollMs: 15, modelMs: 15});
  return w;
}

// The model routes (GET /api/setup/models, POST .../download) with a download that moves a third further at every read.
// `missing`: the bytes not downloaded yet (only while `asr.model` is `only`, if that is given).
// A scenario that does not call this has an engine without the routes: they answer 404.
function modelRoutes(w, {missing, total, disk = null, state = 'idle', only = null}) {
  w.dl = {state, done: 0};
  w.starts = 0;
  routes['GET /api/setup/models'] = () => {
    if (w.dl.state === 'running') {
      w.dl.done = Math.min(total, w.dl.done + total / 3);
      if (w.dl.done >= total) w.dl.state = 'done';
    }
    const have = w.dl.state === 'done';
    const need = only && w.saved['asr.model'] !== only ? 0 : missing;
    return reply(200, {items: [{role: 'diarize', repo: 'org/diarize', present: have, bytes: total}], missing_bytes: have ? 0 : need,
      download: {state: w.dl.state, done_bytes: w.dl.done, total_bytes: total, error: null}});
  };
  routes['POST /api/setup/models/download'] = () => {
    w.starts += 1;
    if (disk) return reply(409, {error: 'not enough disk space', reason: 'disk_low', need_bytes: disk.need, free_bytes: disk.free});
    w.dl.state = 'running';
    return reply(202, {state: 'running'});
  };
}

const footerButtons = (w) => w.shell.footer.querySelectorAll('.btn').map(mini);
const nextButton = (w) => w.shell.footer.querySelectorAll('.btn').find((b) => classesOf(b).includes('primary'));
const downloadPosts = () => calls.filter((c) => c.method === 'POST' && c.path === '/api/setup/models/download').length;
const modelBlock = (w) => w.shell.content.children.at(-1);

// ---- the engine connect card
const cardSection = () => q('.engine-card section[aria-label]');
const inFold = (node, top) => { for (let n = node.parentNode; n && n !== top; n = n.parentNode) if (n.localName === 'details') return true; return false; };   // the install help is folded
const cardView = () => {
  const section = cardSection();
  if (!section) return {title: null, summary: text(q('.engine-card'))};
  const box = section.querySelector('input[data-act="consent"]');
  return {title: text(section.querySelector('h2')), body: text(section), buttons: section.querySelectorAll('button, a').map(mini), banner: (() => { const b = section.querySelector('.banner'); return b ? text(b.children[1]) : null; })(),
    consent: box ? {checked: !!box.checked, disabled: !!box.disabled} : null, waiting: !!section.querySelector('.chip.run'), code: text(section.querySelectorAll('code').find((c) => !inFold(c, section))),
    why: text(section.querySelector('.why'))};
};
const tickConsent = (on = true) => {
  const box = q('.engine-card input[data-act="consent"]');
  box.checked = on;
  box.dispatchEvent({type: 'change'});
};
const mountEngineStep = async (w) => { await (await load('screens/setup-engines.js')).mount(w.shell); await settle(); };
const requestsSince = (mark) => calls.slice(mark).map((c) => ({method: c.method, path: c.path, body: c.body}));

Object.assign(scenarios, {
  // The progress bar of the wizard: four steps, those before the current one done.
  async stepper({lang, step}) {
    await boot({lang, screen: 'setup', wizardStep: step, first: BODIES.current});
    return {steps: qa('.stepper li').map((li) => ({cls: classesOf(li).join(' '), current: attrOf(li, 'aria-current'), text: text(li)})), label: attrOf(q('.stepper'), 'aria-label')};
  },

  // Which engine the card is about, for each list of installed engines (the order the design fixes: codex, claude, omp).
  async recommend({cases}) {
    const {describeEngines} = await load('lib/engine-model.js');
    return cases.map(({providers, effective, chosen}) => {
      const view = describeEngines(providers, effective || {}, chosen || null);
      return {kind: view.kind, name: view.name, others: view.others.map((p) => p.name)};
    });
  },

  // Found -> one consent and one button -> saved settings -> the check -> connected, or why not.
  // `check`: what POST .../check answers ({status, body}, or 'network'); `after`: the engines once the check ran; `refuse`: a PUT /api/settings that fails.
  async connect({lang, settings, providers, check, after = null, refuse = null, relang = null, double = false}) {
    const w = await openWorld({lang, step: 2, settings, providers});
    if (refuse) routes['PUT /api/settings'] = () => reply(refuse.status, refuse.body);
    routes['POST /api/providers/codex/check'] = () => {
      if (check === 'network') throw new TypeError('network down');
      if (after) w.providers = after;
      return reply(check.status, check.body);
    };
    await mountEngineStep(w);
    const seen = {first: cardView(), bubble: text(q('.say .bubble')), writes: calls.filter((c) => c.method !== 'GET').length};
    tickConsent(true);
    seen.ticked = cardView();
    const mark = calls.length;
    click('.engine-card [data-act="connect"]');
    seen.during = cardView();
    if (double) click('.engine-card [data-act="connect"]');   // lands on the disabled button drawn since
    await settle();
    seen.after = cardView();
    seen.bubbleAfter = text(q('.say .bubble'));
    seen.requests = requestsSince(mark);
    seen.announced = announced();
    if (relang) {
      w.i18n.setLang(relang);
      seen.relang = cardView();
    }
    return seen;
  },

  // Signed out -> the button opens the login in Terminal -> the card reads the sign-in state until it flips -> found.
  // `answer`: what POST .../login says ({status, body}, or 'network'); `flip`: the person signs in while the card waits.
  async login({lang, settings, providers, answer, flip = true, name = 'codex', pick = null}) {
    const w = await openWorld({lang, step: 2, settings, providers});
    routes[`POST /api/providers/${name}/login`] = () => {
      if (answer === 'network') throw new TypeError('network down');
      return reply(answer.status, answer.body);
    };
    await mountEngineStep(w);
    const seen = {initial: cardView()};
    if (pick) {   // another engine than the one the card is about, from "other engines"
      click(`.engine-card [data-act="pick:${pick}"]`);
      await settle();
    }
    seen.first = cardView();
    const mark = calls.length;
    click('.engine-card [data-act="open-login"]');
    seen.opening = cardView();
    click('.engine-card [data-act="open-login"]');   // a second press while it opens does nothing
    await settle();
    seen.waiting = cardView();
    seen.posts = requestsSince(mark).filter((c) => c.method === 'POST').map((c) => c.path);
    const before = reads('/api/providers');
    await pause(80);
    seen.polled = reads('/api/providers') - before;
    if (flip) {
      w.providers = [{...w.providers[0], logged_in: true}, ...w.providers.slice(1)];
      await pause(80);
      seen.signedIn = cardView();
      const settled = reads('/api/providers');
      await pause(80);
      seen.moreReadsAfterwards = reads('/api/providers') - settled;
    }
    return seen;
  },

  // The poll belongs to the screen: it stops when the screen is left, and gives up after `limit` reads.
  async loginLeaves({lang, settings, providers, limit = null, leave = true}) {
    const w = await openWorld({lang, step: 2, settings, providers});
    routes['POST /api/providers/codex/login'] = () => reply(202, {opened: true, command: 'codex login'});
    if (limit) (await load('lib/poll.js')).timing.pollLimit = limit;
    await mountEngineStep(w);
    click('.engine-card [data-act="open-login"]');
    await settle();
    const start = reads('/api/providers');
    await pause(100);
    const seen = {whileShown: reads('/api/providers') - start};
    if (limit) {
      seen.gaveUp = cardView();
      const total = reads('/api/providers');
      await pause(100);
      seen.moreAfterGivingUp = reads('/api/providers') - total;
    }
    if (leave) {
      w.shell.content.remove();   // another screen is shown
      const at = reads('/api/providers');
      await pause(100);
      seen.afterLeaving = reads('/api/providers') - at;
    }
    return seen;
  },

  // The same in Settings: the engine card sits in the Basic tab, so opening Advanced hides it and the poll pauses until it is back.
  async loginTabs({lang, settings, providers}) {
    const w = await openWorld({lang, screen: 'settings', settings, providers});
    routes['POST /api/providers/codex/login'] = () => reply(202, {opened: true, command: 'codex login'});
    globalThis.localStorage = {getItem: () => null, setItem() {}};
    await (await load('screens/settings.js')).mount(w.shell);
    await settle();
    click('.engine-card [data-act="open-login"]');
    await settle();
    const rate = async () => { const at = reads('/api/providers'); await pause(100); return reads('/api/providers') - at; };
    const seen = {shown: await rate()};
    click('#tab-advanced');
    await settle();
    seen.hidden = await rate();
    click('#tab-basic');
    seen.back = await rate();
    w.providers = [{...w.providers[0], logged_in: true}];
    await pause(80);
    seen.signedIn = cardView();
    return seen;
  },

  // ---- Settings -> Basic: speed and accuracy
  // `pick`: the step chosen; `models`: the model routes (see modelRoutes), none = an engine without them.
  async speed({lang, settings, pick = null, models = null, after = null}) {
    const w = await openWorld({lang, screen: 'settings', settings, providers: []});
    if (models) modelRoutes(w, models);
    await (await load('screens/settings.js')).mount(w.shell);
    await settle();
    const view = () => ({checked: qa('input[name="b-preset"]').filter((r) => r.checked).map((r) => r.value),
      custom: (() => { const c = q('#b-speed .chip.line'); return c ? c.childNodes.at(-1).textContent : null; })(),
      customText: text(qa('#b-speed p.small').find((p) => p.querySelector('.chip.line'))), help: text(q('#b-speed .help')),
      options: qa('#b-speed label.option').map(text), notice: text(q('#b-speed .banner')), hint: text(q('#b-speed p.muted')),
      strip: qa('#b-speed [data-act="models-start"]').map(mini)});
    const seen = {first: view()};
    if (pick) {
      const mark = calls.length;
      const radio = qa('input[name="b-preset"]').find((r) => r.value === pick);
      radio.checked = true;
      radio.dispatchEvent({type: 'change'});
      await settle();
      seen.puts = requestsSince(mark).filter((c) => c.method === 'PUT').map((c) => c.body);
      seen.after = view();
      seen.saved = {...w.saved};
      if (after === 'download') {
        click('#b-speed [data-act="models-start"]');
        await settle();
        seen.download = {posts: downloadPosts(), bar: !!q('#b-speed [role="progressbar"]')};
      }
    }
    return seen;
  },

  // The steps as the page's own table: what each one sets, and which step a given set of settings counts as.
  async presetTable({states}) {
    const m = await load('lib/speed-accuracy.js');
    return {steps: m.PRESETS.map(({id}) => ({id, body: m.bodyOf(id)})), keys: m.KEYS, states: states.map((effective) => m.presetOf(effective))};
  },

  // ---- Settings tabs
  async tabs({lang, settings, stored = null, hash = '', pickAdvanced = false}) {
    const memory = new Map(stored ? [['qc.settings.tab', stored]] : []);
    globalThis.localStorage = {getItem: (k) => (memory.has(k) ? memory.get(k) : null), setItem: (k, v) => memory.set(k, String(v))};
    location.hash = hash;
    const w = await openWorld({lang, screen: 'settings', settings, providers: []});
    await (await load('screens/settings.js')).mount(w.shell);
    await settle();
    const view = () => ({selected: qa('[role="tab"]').filter((t) => attrOf(t, 'aria-selected') === 'true').map((t) => t.getAttribute('id')),
      hidden: ['basic', 'advanced'].filter((name) => document.getElementById(`panel-${name}`).hidden), stored: memory.has('qc.settings.tab') ? memory.get('qc.settings.tab') : null,
      tabs: qa('[role="tab"]').map(text)});
    const seen = {first: view()};
    const advanced = document.getElementById('panel-advanced');
    seen.advancedSections = ['s-out', 's-rec', 's-lang', 's-asr', 's-vocab', 's-sum', 'providers', 'retention', 's-ui', 's-version', 's-upd', 'consent']
      .filter((id) => !document.getElementById(id) || !advanced.contains(document.getElementById(id)));
    seen.basicRows = qa('#panel-basic .field').map((row) => row.getAttribute('id'));
    if (pickAdvanced) {
      click('#tab-advanced');
      seen.advanced = view();
      click('#tab-basic');
      seen.basic = view();
    }
    return seen;
  },

  // ---- Home: the card is there while no engine works, and only then
  async homeCard({lang, settings, providers, status}) {
    const w = await openWorld({lang, screen: 'home', settings, providers});
    routes['GET /api/status'] = () => reply(200, status);
    routes['GET /api/jobs?limit=200'] = () => reply(200, {items: [], next_cursor: null});
    routes['GET /api/setup/checks'] = () => reply(200, {supported: true, chip: 'Apple M2', memory_bytes: 17179869184, disk_free_bytes: 63e9,
      ffmpeg: {installed: true, remedy: 'brew install ffmpeg'}, uv: {installed: true, remedy: 'brew install uv'}});
    await (await load('lib/live.js')).refreshStatus();
    await (await load('screens/home.js')).mount(w.shell);
    await settle();
    return {card: !!q('.engine-card'), view: q('.engine-card') ? cardView() : null, tile: text(qa('.tile').find((t) => /요약 엔진|Summary engine/.test(text(t))))};
  },

  // ---- Setup step 1: this Mac's check, the notes folder, the models
  async start({lang, settings, checks, vaults = [], models = null, fix = null, relang = null}) {
    const w = await openWorld({lang, step: 1, settings});
    w.checks = checks;
    routes['GET /api/setup/checks'] = () => reply(200, w.checks);
    routes['GET /api/setup/vaults'] = () => reply(200, {items: vaults});
    if (models) modelRoutes(w, models);
    await (await load('screens/setup.js')).mount({...w.shell, step: 1});
    await settle();
    const view = () => {
      const pass = qa('details').find((d) => d.querySelector('summary .chip.ok'));
      const next = nextButton(w);
      return {bubble: text(q('.say .bubble')), pass: pass ? {text: text(pass.querySelector('summary')), open: !!pass.open, rows: pass.querySelectorAll('li').length} : null,
        red: qa('ul.stages li.fail').map(text), alert: text(q('.banner.err')), models: text(modelBlock(w)), bar: !!q('[role="progressbar"]'),
        next: next ? mini(next) : null, why: text(w.shell.footer.querySelector('.why')), posts: downloadPosts(), modelsHidden: !!modelBlock(w).hidden, modelReads: reads('/api/setup/models'),
        radios: qa('input[name="nf-vault"]').map((r) => ({checked: !!r.checked, disabled: !!r.disabled})), example: text(q('#nf-example')), buttons: qa('[data-act="models-start"]').map(mini)};
    };
    const seen = {first: view()};
    if (models) {
      await pause(100);
      seen.later = view();
      const reads0 = reads('/api/setup/models');
      await pause(60);
      seen.moreModelReadsAfterDone = reads('/api/setup/models') - reads0;
    }
    if (fix) {   // what was red is fixed and the checks are read again
      w.checks = fix;
      click('[data-act="recheck"]');
      await settle();
      seen.afterFix = view();
    }
    if (relang) {
      w.i18n.setLang(relang);
      await settle();
      seen.relang = view();
    }
    return seen;
  },

  // The models of a screen that is left: nothing is asked about them any more.
  async modelsLeave({lang, settings, checks, models}) {
    const w = await openWorld({lang, step: 1, settings});
    routes['GET /api/setup/checks'] = () => reply(200, checks);
    routes['GET /api/setup/vaults'] = () => reply(200, {items: []});
    modelRoutes(w, {...models, state: 'running'});
    await (await load('screens/setup.js')).mount({...w.shell, step: 1});
    w.shell.content.remove();
    const at = reads('/api/setup/models');
    await pause(100);
    return {readsAfterLeaving: reads('/api/setup/models') - at, posts: downloadPosts()};
  },

  // Next on step 1: the folder is saved first, and a folder the engine refuses keeps the person here with its reason.
  async startNext({lang, settings, checks, vaults, refuse = null}) {
    const w = await openWorld({lang, step: 1, settings});
    routes['GET /api/setup/checks'] = () => reply(200, checks);
    routes['GET /api/setup/vaults'] = () => reply(200, {items: vaults});
    if (refuse) routes['PUT /api/settings'] = () => reply(refuse.status, refuse.body);
    await (await load('screens/setup.js')).mount({...w.shell, step: 1});
    await settle();
    const seen = {example: text(q('#nf-example')), enabled: !nextButton(w).disabled};
    const mark = calls.length;
    nextButton(w).click();
    await settle();
    seen.puts = requestsSince(mark).filter((c) => c.method === 'PUT').map((c) => c.body);
    seen.nav = w.nav;
    seen.error = text(q('#nf-err'));
    return seen;
  },

  // ---- Setup step 2 and the bar of the models over it
  async engineStepBar({lang, settings, providers, models = null}) {
    const w = await openWorld({lang, step: 2, settings, providers});
    if (models) modelRoutes(w, models);
    await mountEngineStep(w);
    const bar = () => ({text: text(w.shell.content.children[0]), progress: !!q('[role="progressbar"]')});
    const seen = {first: bar(), count: reads('/api/setup/models')};
    if (models) {
      await pause(30);
      seen.running = bar();
      await pause(100);
      seen.done = bar();
    }
    return seen;
  },

  // ---- Setup step 3: the three parts of the phone connection, one after the other
  async phone({lang, pairingFails = false}) {
    const w = await openWorld({lang, step: 3, settings: {}});
    const DEVICE = 'AAAAAAA-BBBBBBB-CCCCCCC-DDDDDDD-EEEEEEE-FFFFFFF-GGGGGGG-HHHHHHH';
    w.sync = {state: 'not_shared', pending: []};
    const served = {};   // the last body of each route, so the test can hold it against the API schema
    routes['GET /api/sync/pairing'] = () => {
      if (pairingFails) return reply(503, {error: 'syncthing unavailable'});
      served.pairing = {device_id: DEVICE, qr_data: DEVICE, pending: w.sync.pending};
      return reply(200, served.pairing);
    };
    routes['GET /api/sync/folder'] = () => {
      served.folder = {state: w.sync.state, folder_id: 'quietclerk', phone_recordings: null, count_reason: 'remote_inventory_unavailable', extra: []};
      return reply(200, served.folder);
    };
    routes['POST /api/sync/pairing/approve'] = () => { w.sync.pending = []; w.sync.state = 'awaiting_acceptance'; return reply(200, {approved: true}); };
    await (await load('screens/setup-phone.js')).mount({...w.shell, step: 3});
    await settle();
    const view = () => ({parts: qa('section.part').map((p) => ({kind: classesOf(p).find((c) => ['now', 'done', 'locked'].includes(c)), mark: text(p.querySelector('.no')), title: text(p.querySelector('h2')),
      folds: p.querySelectorAll('details').filter((d) => !inFold(d, p)).map((d) => ({summary: text(d.querySelector('summary')), open: !!d.open})), waiting: text(p.querySelector('.chip.run')) !== null,
      note: text(p.querySelector('.small.muted'))})), qr: !!q('.qr svg'), phones: qa('figure.ph').length, approve: qa('button').filter((b) => (b.dataset.act || '').startsWith('approve:')).map(mini),
      footer: footerButtons(w), why: text(w.shell.footer.querySelector('.why')), devid: text(q('#devid')), approval: text(q('.hl-card'))});
    const seen = {first: view()};
    if (pairingFails) { seen.alert = text(q('.card.alert')); return seen; }
    w.sync.pending = [{device_id: 'BBBBBBB-CCCCCCC-DDDDDDD-EEEEEEE-FFFFFFF-GGGGGGG-HHHHHHH-AAAAAAA', name: 'SM-S938N'}];
    await pause(80);
    seen.request = view();
    const mark = calls.length;
    qa('button').find((b) => (b.dataset.act || '').startsWith('approve:')).click();
    await settle();
    seen.approvedPosts = requestsSince(mark).filter((c) => c.method === 'POST');
    seen.approved = view();
    w.sync.state = 'connected';
    await pause(80);
    seen.connected = view();
    const at = reads('/api/sync/folder');
    w.shell.content.remove();
    await pause(100);
    seen.readsAfterLeaving = reads('/api/sync/folder') - at;
    seen.served = served;
    return seen;
  },
});

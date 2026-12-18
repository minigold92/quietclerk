// Setup wizard, four steps (design: docs/ui/redesign-0.0.17.html ①): 1 Start (this Mac's check, the notes folder, the model
// download) lives here; 2 Summary engine in setup-engines.js; 3 Phone and 4 Test recording in setup-phone.js.
// (The old addresses /setup/5 and /setup/6 are sent to 3 and 4 by the server.)
// Step 1: GET /api/setup/checks, GET /api/setup/vaults, GET/PUT /api/settings (output), and the model routes
// GET /api/setup/models + POST .../download (lib/setup-models.js): the download starts as the screen opens and nobody waits for it.
import {h, replace} from '../lib/dom.js';
import {L, onLang} from '../lib/i18n.js';
import {get, put} from '../lib/api.js';
import {btn, chip, banner, say} from '../lib/ui.js';
import {gigabytes} from '../lib/fmt.js';
import {setTitle, syncEngineControls} from '../lib/shell.js';
import {subscribe} from '../lib/live.js';
import {problemBanner} from '../lib/cards.js';
import {notesFolder} from '../lib/notes-folder.js';
import {modelWatch, modelCard, modelStrip} from '../lib/setup-models.js';

export const TITLES = [
  ['설정 1/4 · 시작', 'Setup 1/4 · Start'], ['설정 2/4 · 요약 엔진', 'Setup 2/4 · Summary engine'],
  ['설정 3/4 · 폰 연결', 'Setup 3/4 · Phone'], ['설정 4/4 · 시험 녹음', 'Setup 4/4 · Test run'],
];

// Footer: back link, spacer, optional ghost link, next control (link or button), reason line.
export function footerBar(footer, {step, next, nextHref, nextOn, nextDisabled, nextLabel, why, later, finish}) {
  const back = step > 1 ? btn({href: `/setup/${step - 1}`, label: L('이전', 'Back')}) : null;
  const forward = nextHref && !nextDisabled
    ? btn({kind: 'primary', href: nextHref, label: nextLabel})
    : btn({kind: 'primary', engine: !nextDisabled && !!nextOn, disabled: nextDisabled, describedby: why ? `why-${step}` : null, label: nextLabel,
      on: !nextDisabled && nextOn ? {click: nextOn} : null});
  replace(footer, back, h('span', {class: 'spacer'}), later, finish || null, next === false ? null : forward,
    why ? h('p', {class: 'why', id: `why-${step}`}, why) : null);
  syncEngineControls(footer);
}

// Steps 2-4: the model download started in step 1, as a small bar over the step while it runs. `load()` reads where it is.
export function modelBar() {
  const watch = modelWatch();
  return {el: modelStrip(watch), load: () => watch.load(), watch};
}

// Default set (diarization, whisper for language detection, Cohere Nano: about 2.4 GB of models, the second pass is off)
// plus the engine's 2 GB working floor; Cohere 2 as the second pass (+2.6 GB) or Qwen3 as the first transcription
// (+3.2 GB) need more, which Settings says.
const NEED_BYTES = 4.5 * 1024 ** 3;
const tile = (cls, mark, name, text, value) => h('li', {class: cls},
  h('span', {class: 'mk'}, mark), h('span', null, h('span', {class: 'nm'}, name), h('br'), h('span', {class: 'muted'}, text)),
  h('span', {class: 'tm stage-time'}, value));

// ---- step 1
async function step1({content, footer}) {
  const state = {checks: null, error: null, loading: true, settings: null, vaults: [], folderError: null, folderLoaded: false};
  const watch = modelWatch();
  let picker = null;
  const hosts = {bubble: h('div', {class: 'slot'}), checks: h('div', {class: 'slot'}), folder: h('div', {class: 'slot'})};
  const models = modelCard(watch);

  const failing = () => {
    const c = state.checks;
    return c ? [!c.supported, c.disk_free_bytes < NEED_BYTES, !c.ffmpeg.installed, !c.uv.installed].filter(Boolean).length : 0;
  };
  const ready = () => !!state.checks && !state.loading && failing() === 0;

  async function check() {
    state.loading = true;
    paintChecks();
    try {
      state.checks = await get('/api/setup/checks');
      state.error = null;
    } catch (error) {
      state.error = error;
    }
    state.loading = false;
    paintChecks();
    paintBubble();
    paintFooter();
    maybeStart();
  }

  // The models start downloading as soon as this Mac can run them (once: a download that stopped is not restarted on its own).
  let started = false;
  function maybeStart() {
    const c = state.checks, s = watch.s;
    if (started || !c || !c.supported || c.disk_free_bytes < NEED_BYTES || s.api !== 'ok' || s.download.state !== 'idle' || s.missing <= 0) return;
    started = true;
    watch.start();
  }

  async function loadFolder() {
    try {
      state.vaults = (await get('/api/setup/vaults')).items;
    } catch (_) { /* no candidates: a plain folder works */ }
    try {
      state.settings = await get('/api/settings');
    } catch (error) {
      state.folderError = error;
    }
    if (state.settings) {
      const locked = state.settings.environment_keys.includes('output');
      picker = notesFolder({vaults: state.vaults, output: state.settings.effective.output, fresh: !('output' in state.settings.file), locked, prefix: 'nf-', onChange: () => { paintFooter(); }});
    }
    state.folderLoaded = true;
    paintFolder();
    paintFooter();
  }

  function rows(onlyFailing) {
    const c = state.checks;
    if (state.loading || !c) {
      const wait = [L('칩', 'Chip'), L('메모리', 'Memory'), L('저장 공간', 'Disk'), 'ffmpeg', 'uv'];
      return wait.map((name, i) => tile(i === 0 ? 'now' : 'todo', i === 0 ? '' : '', name, i === 0 ? '…' : L('기다리는 중', 'Waiting'), i === 0 ? L('확인 중', 'Checking') : '—'));
    }
    const out = [];
    const add = (bad, node) => { if (!onlyFailing || bad) out.push(node); };
    add(!c.supported, c.supported
      ? tile('done', '✓', L('칩', 'Chip'), L('Apple Silicon이라 받아쓰기 모델(MLX)을 돌릴 수 있어요.', 'Apple Silicon can run the transcription models (MLX).'), c.chip)
      : tile('fail', '✕', L('칩', 'Chip'), L('받아쓰기 모델(MLX)은 Apple Silicon에서만 돌아요. 이 Mac에서는 처리할 수 없어요.', 'The transcription models (MLX) run only on Apple Silicon. This Mac can\'t process recordings.'), c.chip));
    add(false, c.memory_bytes
      ? tile('done', '✓', L('메모리', 'Memory'), L('확인했어요. 로컬 요약(Ollama)은 품질·메모리를 아직 재 보지 않아 ‘실험적’으로 표시해요.', 'Noted. Local summaries (Ollama) are marked experimental: quality and memory aren\'t measured yet.'), gigabytes(c.memory_bytes))
      : tile('todo', '', L('메모리', 'Memory'), L('메모리 크기를 읽지 못했어요.', 'Couldn\'t read the memory size.'), '—'));
    const enough = c.disk_free_bytes >= NEED_BYTES;
    add(!enough, enough
      ? tile('done', '✓', L('저장 공간', 'Disk'), L('기본 모델 약 2.4GB와 작업 공간이 들어가요. 다른 모델을 고르면 받기 전에 공간을 다시 점검해요.', 'There is space for the default models (about 2.4 GB) and working files. Other models get a separate check before downloading.'), L(`여유 ${gigabytes(c.disk_free_bytes)}`, `${gigabytes(c.disk_free_bytes)} free`))
      : tile('fail', '✕', L('저장 공간', 'Disk'), L('모델 약 2.4GB를 받고도 2GB가 남아야 해요. 공간을 비운 뒤 다시 점검해 주세요.', 'You need room for the models (about 2.4 GB) plus 2 GB left. Free up space, then check again.'), L(`여유 ${gigabytes(c.disk_free_bytes)}`, `${gigabytes(c.disk_free_bytes)} free`)));
    for (const [name, tool, why] of [['ffmpeg', c.ffmpeg, L('녹음을 변환하는 데 필요해요.', 'Needed to convert recordings.')], ['uv', c.uv, L('파이썬 환경을 만드는 데 필요해요.', 'Needed to create the Python environment.')]]) {
      add(!tool.installed, tool.installed
        ? tile('done', '✓', name, L('설치돼 있어요.', 'Installed.'), L('설치됨', 'Installed'))
        : h('li', {class: 'fail'}, h('span', {class: 'mk'}, '✕'), h('span', null, h('span', {class: 'nm'}, name), h('br'),
          h('span', {class: 'muted'}, why, ' ', L('터미널에서 ', 'Install it in Terminal with '), h('code', null, tool.remedy), L('로 설치한 뒤 다시 점검해 주세요.', ', then check again.'))),
        h('span', {class: 'tm stage-time'}, L('없음', 'Missing'))));
    }
    return out;
  }

  const recheck = () => btn({small: true, icon: 'refresh', engine: true, act: 'recheck', label: L('다시 점검', 'Check again'), on: {click: check}});

  // This Mac's check: one line when everything passed (the five rows are behind "details"), only the red rows when not.
  function paintChecks() {
    const c = state.checks;
    models.hidden = !!c && !c.supported;   // models for a Mac that cannot run them are not offered
    if (state.loading || !c) {
      replace(hosts.checks, h('ul', {class: 'stages', 'aria-label': L('점검 결과', 'Check results'), 'aria-live': 'polite'}, rows(false)),
        state.error ? banner('err', '!', [h('b', null, L('점검하지 못했어요.', 'Couldn\'t run the checks.'))], [recheck()]) : null);
      syncEngineControls(hosts.checks);
      return;
    }
    const bad = failing();
    if (bad) {
      replace(hosts.checks,
        h('ul', {class: 'stages', 'aria-label': L('고쳐야 할 점검 결과', 'Checks to fix'), 'aria-live': 'polite'}, rows(true)),
        banner('err', '!', [h('b', null, L('이 Mac에서는 아직 시작할 수 없어요.', 'This Mac can\'t start yet.')), ' ',
          L(`빨간 항목 ${bad}개를 해결해야 해요. ffmpeg·uv는 설치하면 되지만, Intel Mac은 지원하지 않아요.`, `Fix the ${bad} red item(s). ffmpeg and uv can be installed; Intel Macs aren't supported.`)], [recheck()]));
    } else {
      const brief = [c.supported ? 'Apple Silicon' : c.chip, c.memory_bytes ? L(`메모리 ${gigabytes(c.memory_bytes)}`, `${gigabytes(c.memory_bytes)} memory`) : null,
        L(`여유 ${gigabytes(c.disk_free_bytes)}`, `${gigabytes(c.disk_free_bytes)} free`), 'ffmpeg', 'uv'].filter(Boolean).join(' · ');
      replace(hosts.checks, h('details', {class: 'card tight'},
        h('summary', {class: 'summary-strong'}, chip('ok', '✓', L('이 Mac 점검 통과', 'This Mac passed the check')), ' ', h('span', {class: 'small muted'}, brief), ' ', h('span', {class: 'summary-link small'}, L('자세히', 'Details'))),
        h('ul', {class: 'stages top-gap', 'aria-label': L('점검 결과', 'Check results')}, rows(false))));
    }
    syncEngineControls(hosts.checks);
  }

  function paintBubble() {
    const c = state.checks;
    replace(hosts.bubble, state.error ? say('worry', L('점검하지 못했어요.', 'I couldn\'t run the checks.'))
      : state.loading || !c ? say('ok', L('먼저 이 Mac이 받아쓰기를 돌릴 수 있는지 볼게요. 누를 건 없어요.', 'First, a quick check that this Mac can run transcription. Nothing to press.'))
        : failing() ? say('worry', L('이 Mac에서는 아직 시작할 수 없어요.', 'This Mac can\'t start yet.'), L('빨간 항목을 고쳐 주세요.', 'Please fix the red items.'))
          : say('ok', L('이 Mac은 준비됐어요. 회의록을 둘 폴더만 골라 주세요.', 'This Mac is ready. Just pick the folder for your minutes.'), L('폴더를 고르면 받아쓰기 모델은 뒤에서 받아 둬요.', 'The transcription models download in the background.')));
  }

  function paintFolder() {
    if (!state.folderLoaded) {
      replace(hosts.folder, h('section', {class: 'card'}, h('p', {class: 'small muted', role: 'status'}, L('회의록 폴더를 불러오는 중이에요…', 'Loading the notes folder…'))));
      return;
    }
    replace(hosts.folder, h('section', {class: 'card hero', 'aria-labelledby': 'nf-h'}, h('h2', {id: 'nf-h'}, L('회의록을 둘 폴더', 'Where the minutes go')),
      state.folderError ? problemBanner(state.folderError) : null,
      picker ? [picker.el, h('p', {class: 'small muted'}, L('이전 형식 회의록이 볼트에 있는지는 노트 옮기기 화면에서 확인해요. 옮기기 전까지는 볼트에 새 회의록을 쓰지 않고 따로 보관해요.', 'Whether the vault has old-format notes is checked on the convert screen. Until they are converted, new minutes are kept aside instead of written to the vault.'), ' ',
        h('a', {href: '/migrate'}, L('미리보기', 'Preview')))] : null));
  }

  async function next() {
    if (picker && !picker.locked && !picker.same()) {
      picker.setError(null);
      try {
        await put('/api/settings', {output: picker.target()});
      } catch (error) {
        picker.setError(error);
        return;
      }
    }
    location.assign('/setup/2');
  }

  function paintFooter() {
    const checked = ready();
    const noFolder = !picker || !picker.valid();
    footerBar(footer, {step: 1, nextOn: next, nextDisabled: !checked || noFolder, nextLabel: L('다음: 요약 엔진', 'Next: summary engine'),
      why: !checked ? (state.checks && !state.loading && failing() ? L('빨간 항목을 해결하면 다음으로 갈 수 있어요.', 'Fix the red items to continue.') : null)
        : noFolder && state.folderLoaded ? L('폴더를 고르거나 경로를 적으면 다음으로 갈 수 있어요.', 'Pick a folder or type a path to continue.') : null});
  }

  function frame() {
    replace(content, h('h1', null, L('1. 시작', '1. Start')), hosts.bubble, hosts.checks, hosts.folder, models);
  }

  onLang(() => { frame(); paintBubble(); paintChecks(); paintFolder(); paintFooter(); });
  subscribe(() => syncEngineControls(content));
  frame();
  paintBubble();
  paintChecks();
  paintFolder();
  paintFooter();
  await Promise.all([check(), loadFolder(), watch.load()]);
  maybeStart();
}

export async function mount(ctx) {
  const {step} = ctx;
  setTitle(...TITLES[step - 1].map((text) => `${text} · QuietClerk`));
  if (step === 1) return step1(ctx);
  if (step === 2) return (await import('./setup-engines.js')).mount(ctx);
  return (await import('./setup-phone.js')).mount(ctx);
}

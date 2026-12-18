// The model download of setup step 1 and the small bar that follows it on steps 2-4 (design: docs/ui/redesign-0.0.17.html ①:
// "the models start downloading in the background as the screen opens; nobody has to wait for them").
// Data: GET /api/setup/models -> {items: [{role, repo, present, bytes}], missing_bytes, download: {state: idle | running | done |
// failed, done_bytes, total_bytes, error}} (only the models the current settings need), and POST /api/setup/models/download
// -> 202 {state: 'running'} (409 {reason: 'disk_low', need_bytes, free_bytes}). An engine without these routes answers 404:
// the screen then says the terminal command, as it did before the routes existed, and shows no bar.
import {h, replace} from './dom.js';
import {L, onLang} from './i18n.js';
import {get, post} from './api.js';
import {btn, chip, banner, meter, announce} from './ui.js';
import {gigabytes} from './fmt.js';
import {isShown, timing} from './poll.js';

export const PREFETCH = 'python -m quietclerk.models prefetch';
const ROLE = {
  diarize: ['화자 분리', 'Speaker separation'], whisper: ['언어 감지(Whisper)', 'Language detection (Whisper)'],
  cohere_nano: ['받아쓰기(Cohere Nano)', 'Transcription (Cohere Nano)'], asr: ['받아쓰기(Qwen3)', 'Transcription (Qwen3)'],
  aligner: ['시각 맞추기(Qwen3)', 'Word timing (Qwen3)'], cohere_2: ['받아쓰기(Cohere 2)', 'Transcription (Cohere 2)'],
};
const oneDecimal = (bytes) => (Math.max(0, Number(bytes) || 0) / 1024 ** 3).toFixed(1);

const download = (d) => {
  const x = d && typeof d === 'object' ? d : {};
  return {state: ['idle', 'running', 'done', 'failed'].includes(x.state) ? x.state : 'idle', done: Math.max(0, Number(x.done_bytes) || 0),
    total: Math.max(0, Number(x.total_bytes) || 0), error: typeof x.error === 'string' ? x.error : null};
};

// What the engine says about the models, read now and then while a download runs, and the ways to start one.
export function modelWatch() {
  const s = {api: null, items: [], missing: 0, download: download(null), disk: null, startFailed: false};
  const subs = new Set();
  const emit = () => { for (const fn of [...subs]) fn(s); };
  let timer = null, host = null;

  function schedule() {
    clearTimeout(timer);
    timer = null;
    if (s.api === 'ok' && s.download.state === 'running') timer = setTimeout(poll, timing.modelMs);
  }

  // The timer's read: if the screen is gone (or its panel hidden) nothing more is asked until it is shown again (resume).
  async function poll() {
    timer = null;
    if (host && !isShown(host)) return;
    await load();
  }

  async function load() {
    try {
      const body = await get('/api/setup/models');
      s.api = 'ok';
      s.items = Array.isArray(body.items) ? body.items.filter((item) => item && typeof item === 'object') : [];
      s.missing = Math.max(0, Number(body.missing_bytes) || 0);
      const before = s.download.state;
      s.download = download(body.download);
      if (before === 'running' && s.download.state === 'done') announce(L('모델을 다 받았어요.', 'The models are downloaded.'));
    } catch (error) {
      s.api = error.status === 404 || error.status === 405 || error.status === 501 ? 'missing' : 'down';
    }
    emit();
    schedule();
  }

  async function start() {
    s.disk = null;
    s.startFailed = false;
    try {
      await post('/api/setup/models/download');
      s.download = {...s.download, state: 'running', error: null};
    } catch (error) {
      if (error.status === 409 && error.body && error.body.reason === 'disk_low') s.disk = {need: Number(error.body.need_bytes) || 0, free: Number(error.body.free_bytes) || 0};
      else if (error.status === 404) s.api = 'missing';
      else s.startFailed = true;
    }
    emit();
    await load();   // the real numbers right away, and the poll
  }

  return {s, load, start, subscribe: (fn) => { subs.add(fn); return () => subs.delete(fn); },
    attach: (el) => { host = el; },
    resume: () => { if (!timer && s.api === 'ok' && s.download.state === 'running') schedule(); },
    stop: () => { clearTimeout(timer); timer = null; }};
}

const progress = (d) => (d.total ? Math.min(1, d.done / d.total) : null);
const amount = (d) => (d.total ? `${oneDecimal(d.done)} / ${gigabytes(d.total)}` : '');

function bar(d, label) {
  const value = progress(d);
  return value === null ? h('div', {class: 'meter busy', role: 'progressbar', 'aria-label': label}, h('i')) : meter(value, '', label);
}

// ---- the card of step 1: the download itself, with what to do when it cannot run
export function modelCard(watch) {
  const host = h('div', {class: 'slot'});
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(PREFETCH);
      announce(L('복사했어요', 'Copied'));
    } catch (_) { /* clipboard blocked */ }
  };

  function nodes() {
    const {s} = watch;
    if (s.api === null) return h('section', {class: 'card tight'}, h('p', {class: 'small muted', role: 'status'}, L('받아쓰기 모델을 확인하는 중이에요…', 'Checking the transcription models…')));
    if (s.api === 'missing') {
      // No download routes: the screen cannot download or follow it, so it says how to do it in Terminal.
      return h('section', {class: 'card tight', 'aria-labelledby': 'mh'}, h('h2', {id: 'mh'}, L('받아쓰기 모델', 'Transcription models')),
        h('p', {class: 'small'}, L('이 화면에서 모델을 받을 수 없어요. 지금 설정에 필요한 모델을 터미널에서 받아 주세요:', 'This screen can\'t download models. Download the ones your settings need in Terminal:')),
        h('div', {class: 'row'}, h('code', {class: 'grow'}, PREFETCH), btn({small: true, icon: 'copy', label: L('복사', 'Copy'), on: {click: copy}})),
        h('p', {class: 'small muted'}, L('모델 받기가 끝날 때까지 기다리지 않고 다음 단계로 넘어갈 수 있어요.',
          'You can continue to the next step before the download finishes.')),
        h('p', {class: 'small muted'}, L('Hugging Face에서 받고, 녹음은 보내지 않아요.', 'Downloads come from Hugging Face; no recordings are sent.')));
    }
    if (s.api === 'down') {
      return banner('warn', '!', [h('b', null, L('받아쓰기 모델 상태를 읽지 못했어요.', 'Couldn\'t read the state of the transcription models.')), ' ', L('엔진에 닿지 못했어요.', 'Couldn\'t reach the engine.')],
        [btn({small: true, icon: 'refresh', act: 'models-retry', label: L('다시 읽기', 'Read again'), on: {click: () => watch.load()}})]);
    }
    const d = s.download;
    if (d.state === 'running') {
      return h('section', {class: 'card tight', 'aria-labelledby': 'mh'},
        h('div', {class: 'row'}, h('h2', {id: 'mh', class: 'grow'}, L('받아쓰기 모델 받는 중', 'Downloading the transcription models')), h('span', {class: 'small muted num'}, amount(d))),
        bar(d, L('받아쓰기 모델 받는 중', 'Downloading the transcription models')),
        h('p', {class: 'small muted'}, L('기다리지 않아도 돼요. 받는 동안 다음 단계를 진행하세요. 끊겨도 받은 데까지는 남아 있어서 이어받아요.', 'No need to wait. Carry on with the next steps while it downloads. If it drops, it resumes from where it stopped.')));
    }
    if (s.disk) {
      return banner('warn', '!', [h('b', null, L('저장 공간이 모자라요.', 'Not enough disk space.')), ' ',
        L(`모델을 받으려면 ${gigabytes(s.disk.need)}가 필요한데 지금 ${gigabytes(s.disk.free)}만 남았어요. 공간을 비운 뒤 다시 받아 주세요.`, `The models need ${gigabytes(s.disk.need)} and only ${gigabytes(s.disk.free)} is free. Free up space, then download again.`)],
      [btn({small: true, icon: 'refresh', engine: true, act: 'models-start', label: L('다시 받기', 'Download again'), on: {click: () => watch.start()}})]);
    }
    if (d.state === 'failed' || s.startFailed) {
      return banner('err', '!', [h('b', null, L('모델을 다 받지 못했어요.', 'The models did not finish downloading.')), ' ',
        L('인터넷 연결을 확인하고 다시 받아 주세요. 받은 데까지는 남아 있어서 이어받아요.', 'Check your connection and download again. What was downloaded is kept, so it resumes.')],
      [btn({small: true, icon: 'refresh', engine: true, act: 'models-start', label: L('다시 받기', 'Download again'), on: {click: () => watch.start()}})]);
    }
    if (s.missing > 0) {
      return h('section', {class: 'card tight', 'aria-labelledby': 'mh'}, h('h2', {id: 'mh'}, L('받아쓰기 모델', 'Transcription models')),
        h('p', {class: 'small'}, L(`아직 받지 않은 모델이 ${gigabytes(s.missing)} 있어요. 한 번 받아 두면 처리할 때 인터넷이 필요 없어요.`, `${gigabytes(s.missing)} of models are not downloaded yet. Once downloaded, processing works offline.`)),
        h('div', {class: 'actions'}, btn({small: true, kind: 'primary', engine: true, act: 'models-start', label: L('지금 받기', 'Download now'), on: {click: () => watch.start()}})));
    }
    const names = s.items.map((item) => (ROLE[item.role] ? L(ROLE[item.role][0], ROLE[item.role][1]) : String(item.role || ''))).filter(Boolean);
    return h('section', {class: 'card tight', 'aria-labelledby': 'mh'}, h('div', {class: 'row'}, chip('ok', '✓', L('받아쓰기 모델이 준비돼 있어요', 'Transcription models are ready')),
      names.length ? h('span', {class: 'small muted'}, names.join(' · ')) : null, h('h2', {id: 'mh', class: 'sr-only'}, L('받아쓰기 모델', 'Transcription models'))));
  }

  const paint = () => replace(host, nodes());
  watch.subscribe(paint);
  onLang(paint);
  watch.attach(host);
  paint();
  return host;
}

// ---- the bar over steps 2-4: only while a download runs (or after it stopped), so the page is otherwise unchanged.
// `need`: also say when models the current settings need are missing, with the button to get them (Settings → Basic);
// `hint()`: what to say when this engine has no download routes (a node, or null).
export function modelStrip(watch, {need = false, hint = null} = {}) {
  const host = h('div', {class: 'slot'});
  const again = () => btn({small: true, icon: 'refresh', engine: true, act: 'models-start', label: L('다시 받기', 'Download again'), on: {click: () => watch.start()}});

  function nodes() {
    const {s} = watch;
    if (s.api === 'missing') return need && hint ? hint() : null;
    if (s.api !== 'ok') return null;
    const d = s.download;
    if (d.state === 'running') {
      return h('section', {class: 'card tight', 'aria-label': L('받아쓰기 모델 받기', 'Transcription model download')},
        h('div', {class: 'row'}, h('b', {class: 'ink grow'}, L('받아쓰기 모델 받는 중', 'Downloading the transcription models')), h('span', {class: 'small muted num'}, amount(d))),
        bar(d, L('받아쓰기 모델 받는 중', 'Downloading the transcription models')),
        h('p', {class: 'small muted'}, need ? L('다 받기 전에는 새 설정으로 녹음을 처리하지 못해요.', 'Recordings can\'t be processed with the new setting until it is done.')
          : L('다 받기 전에는 녹음을 처리하지 못해요. 받는 동안 이 단계를 계속해도 돼요.', 'Recordings can\'t be processed until it is done. You can carry on with this step meanwhile.')));
    }
    if (d.state === 'failed') {
      return banner('warn', '!', [h('b', null, L('모델 받기가 멈췄어요.', 'The model download stopped.')), ' ', L('다시 받으면 받은 데부터 이어받아요.', 'Downloading again resumes from where it stopped.')], [again()]);
    }
    if (need && s.disk) {
      return banner('warn', '!', [h('b', null, L('저장 공간이 모자라요.', 'Not enough disk space.')), ' ',
        L(`모델을 받으려면 ${gigabytes(s.disk.need)}가 필요한데 지금 ${gigabytes(s.disk.free)}만 남았어요.`, `The models need ${gigabytes(s.disk.need)} and only ${gigabytes(s.disk.free)} is free.`)], [again()]);
    }
    if (need && s.missing > 0) {
      return banner('info', 'i', [h('b', null, L('모델을 더 받아야 해요.', 'More models are needed.')), ' ',
        L(`지금 설정에 필요한 모델 ${gigabytes(s.missing)}를 아직 받지 않았어요. 받기 전에는 녹음을 처리하지 못해요.`, `${gigabytes(s.missing)} of the models this setting needs are not downloaded yet. Recordings can't be processed until they are.`)],
      [btn({small: true, kind: 'primary', engine: true, act: 'models-start', label: L('지금 받기', 'Download now'), on: {click: () => watch.start()}})]);
    }
    return null;
  }

  const paint = () => replace(host, nodes());
  watch.subscribe(paint);
  onLang(paint);
  watch.attach(host);
  paint();
  return host;
}

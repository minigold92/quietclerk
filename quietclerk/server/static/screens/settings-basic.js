// Settings → Basic (design: docs/ui/redesign-0.0.17.html ④): the six things people change, each saved as soon as it is chosen
// (no save bar here): the notes folder, the languages, the summary engine (the same card as setup step 2), speed and accuracy
// (three presets), the phone, and updates. Everything else is under Advanced.
// Data: PUT /api/settings (output, notes.output_language, and the keys of lib/speed-accuracy.js), GET /api/setup/vaults,
// GET /api/status (phone sync state and engine version), the engine card (lib/engine-connect.js), the model routes
// (lib/setup-models.js: a new setting may need models that are not downloaded yet) and the update controls (lib/update.js).
import {h, replace} from '../lib/dom.js';
import {L} from '../lib/i18n.js';
import {get, put} from '../lib/api.js';
import {btn, chip} from '../lib/ui.js';
import {langSwitch} from '../lib/shell.js';
import {live} from '../lib/live.js';
import {shortEpoch} from '../lib/fmt.js';
import {updateCheckControl} from '../lib/update.js';
import {notesFolder} from '../lib/notes-folder.js';
import {modelWatch, modelStrip, PREFETCH} from '../lib/setup-models.js';
import {PRESETS, presetOf, bodyOf} from '../lib/speed-accuracy.js';

const PRESET_TEXT = {
  fast: () => [L('빠르게', 'Fast'), L('Cohere Nano · Codex 빠르게 (Codex 구독 사용량 2.5배)', 'Cohere Nano · Codex fast (2.5x of your Codex plan usage)')],
  balanced: () => [L('균형 (기본)', 'Balanced (default)'), L('Cohere Nano · 교정 조각 3개를 동시에', 'Cohere Nano · 3 correction pieces at once')],
  accurate: () => [L('정확하게', 'Accurate'), L('Cohere 2로 받아쓰기 (모델 2.6GB, 1시간 회의당 약 1~2분 더)', 'Cohere 2 transcription (2.6 GB model, about 1–2 minutes more per hour of audio)')],
};
const ASR = {'cohere-nano': 'Cohere Nano', 'cohere-2': 'Cohere 2', qwen3: 'Qwen3'};
const PASS = {off: () => L('2차 받아쓰기 끔', '2nd pass off'), 'cohere-2': () => L('2차에 Cohere 2', 'Cohere 2 second pass'),
  whisper: () => L('2차에 Whisper', 'Whisper second pass')};
const trim = (path) => String(path).replace(/\/+$/, '');

// `apply(response, keys)`: a save went through (the screen takes the new settings); `fail(error)`: one was refused.
export function basicPanel({apply, fail, engine}) {
  const el = h('div', {class: 'stack'});
  const ui = {folder: false, vaults: [], vaultsRead: false, picker: null, save: null};
  const watch = modelWatch();
  let last = {server: null, identity: null};
  const note = modelStrip(watch, {need: true, hint: () => {
    const effective = last.server?.effective;
    const cohere = effective?.['asr.model'] === 'cohere-2' || effective?.['second_pass.model'] === 'cohere-2';
    return cohere ? h('p', {class: 'small muted'}, L('Cohere 2 모델은 약 2.6GB예요. 이 Mac에 없으면 터미널에서 ', 'The Cohere 2 model is about 2.6 GB. If it isn\'t on this Mac, download it in Terminal with '), h('code', null, PREFETCH), L('로 받아 주세요.', '.')) : null;
  }});

  const repaint = () => { if (last.server) paint(last.server, last.identity); };

  async function commit(changes) {
    try {
      apply(await put('/api/settings', changes), Object.keys(changes));
      return true;
    } catch (error) {
      fail(error);
      return false;
    }
  }

  const row = (id, label, help, kids, wide) => h('div', {class: 'field' + (wide ? ' wide' : ''), id},
    h('div', {class: 'lab'}, h('span', {class: 'label'}, label), help ? h('span', {class: 'help'}, help) : null), h('div', {class: 'ctl'}, kids));

  // ---- the notes folder: where it is now, and "Change" opens the same chooser as setup step 1
  function where(output) {
    const vault = ui.vaults.find((v) => v.exists && (output === v.path || output.startsWith(trim(v.path) + '/')));
    if (!vault) return null;
    const name = vault.path.split('/').filter(Boolean).pop() || vault.path;
    const inside = output.slice(trim(vault.path).length + 1);
    return inside ? L(`${name} 볼트 / ${inside}`, `${name} vault / ${inside}`) : L(`${name} 볼트`, `${name} vault`);
  }

  async function openFolder(server) {
    ui.folder = true;
    if (!ui.vaultsRead) {
      try {
        ui.vaults = (await get('/api/setup/vaults')).items;
      } catch (_) { /* no candidates: a plain folder works */ }
      ui.vaultsRead = true;
    }
    const sync = () => { if (ui.save) { ui.save.disabled = !ui.picker.valid() || ui.picker.same(); if (ui.save.disabled) ui.save.setAttribute('aria-disabled', 'true'); else ui.save.removeAttribute('aria-disabled'); } };
    ui.picker = notesFolder({vaults: ui.vaults, output: server.effective.output, fresh: false, locked: server.environment_keys.includes('output'), prefix: 'bf-', onChange: sync});
    repaint();
  }

  async function saveFolder() {
    ui.picker.setError(null);
    let response;
    try {
      response = await put('/api/settings', {output: ui.picker.target()});
    } catch (error) {
      ui.picker.setError(error);   // the engine's own sentence, beside the box
      return;
    }
    ui.folder = false;
    ui.picker = null;
    ui.save = null;
    apply(response, ['output']);
  }

  function folderRow(server) {
    const output = server.effective.output;
    const locked = server.environment_keys.includes('output');
    if (ui.folder && ui.picker) {
      ui.save = btn({small: true, kind: 'primary', engine: true, act: 'folder-save', label: L('저장', 'Save'), disabled: ui.picker.same() || !ui.picker.valid(), on: {click: saveFolder}});
      return row('b-folder', L('회의록 폴더', 'Notes folder'), null, h('div', {class: 'stack'}, ui.picker.el,
        h('div', {class: 'actions'}, ui.save, btn({small: true, act: 'folder-cancel', label: L('취소', 'Cancel'), on: {click: () => { ui.folder = false; ui.picker = null; ui.save = null; repaint(); }}}))), true);
    }
    const title = where(output);
    return row('b-folder', L('회의록 폴더', 'Notes folder'), null, h('div', {class: 'row'},
      h('div', {class: 'grow'}, title ? h('b', {class: 'ink'}, title) : null, h('div', {class: 'small muted mono-sm'}, output)),
      locked ? chip('lock', '⊘', L('잠김', 'Locked')) : btn({small: true, engine: true, act: 'folder-change', label: L('바꾸기', 'Change'), on: {click: () => openFolder(server)}})),
    false);
  }

  // ---- languages: the screen's (saved by the switch itself) and the minutes'
  function languageRow(server) {
    const now = server.effective['notes.output_language'];
    return row('b-language', L('언어', 'Language'), null, h('div', {class: 'stack tight'},
      h('div', {class: 'row'}, h('span', {class: 'small muted'}, L('화면', 'Screen')), langSwitch()),
      h('div', {class: 'row'}, h('span', {class: 'small muted'}, L('회의록', 'Minutes')),
        h('div', {class: 'seg', role: 'radiogroup', 'aria-label': L('회의록 언어', 'Minutes language')},
          [['same', L('녹음대로', 'As recorded')], ['ko', L('항상 한국어', 'Always Korean')], ['en', L('항상 영어', 'Always English')]].map(([value, text]) => h('label', null,
            h('input', {type: 'radio', name: 'b-notes-lang', value, checked: now === value, 'data-engine': '', on: {change: () => commit({'notes.output_language': value})}}), h('span', null, text)))))));
  }

  // ---- speed and accuracy: one choice, four settings
  const choose = (id) => commit(bodyOf(id));

  function speedRow(server) {
    const effective = server.effective;
    const now = presetOf(effective);
    const asr = ASR[effective['asr.model']] ?? effective['asr.model'];
    const pass = PASS[effective['second_pass.model']]?.() ?? effective['second_pass.model'];
    return row('b-speed', L('빠르기와 정확도', 'Speed and accuracy'), L('세 프리셋 모두 2차 받아쓰기를 꺼요.', 'All three presets turn off the second pass.'), h('div', {class: 'stack'},
      h('div', {class: 'grid g3', role: 'radiogroup', 'aria-label': L('빠르기와 정확도', 'Speed and accuracy')},
        PRESETS.map(({id}) => h('label', {class: 'option'},
          h('input', {type: 'radio', name: 'b-preset', value: id, checked: now === id, 'data-engine': '', on: {change: () => choose(id)}}),
          h('span', null, h('b', null, PRESET_TEXT[id]()[0]), h('span', {class: 'help'}, PRESET_TEXT[id]()[1]))))),
      now === 'custom' ? h('p', {class: 'small'}, chip('line', '✎', L('직접 설정', 'Custom')), ' ',
        L(`고급 설정: ${asr} · ${pass} · Codex ${effective['providers.codex.speed'] === 'fast' ? '빠르게' : '보통'} · 교정 조각 ${effective['providers.parallel']}개 동시.`,
          `Advanced settings: ${asr} · ${pass} · Codex ${effective['providers.codex.speed'] === 'fast' ? 'fast' : 'standard'} · ${effective['providers.parallel']} correction pieces at once.`)) : null,
      note), true);
  }

  // ---- the phone: the state Syncthing reports, and the way back into the pairing steps
  function phoneRow(identity) {
    const sync = (identity && identity.sync) || (live.status && live.status.sync) || null;
    const state = sync && sync.state;
    const extra = sync && Array.isArray(sync.extra) ? sync.extra.length : 0;
    return row('b-phone', L('폰', 'Phone'), null, h('div', {class: 'row'},
      state === 'connected' ? chip('ok', '✓', L('연결됨', 'Connected')) : state === 'awaiting_acceptance' ? chip('warn', '!', L('수락 대기', 'Waiting'))
        : state === 'disconnected' ? chip('idle', '…', L(`끊김 · 마지막 연결 ${shortEpoch(sync.last_seen)}`, `Offline · last connected ${shortEpoch(sync.last_seen)}`))
        : state === 'not_shared' ? chip('idle', '—', L('연결 안 됨', 'Not connected')) : chip('idle', '?', L('확인 못 함', 'Unknown')),
      h('span', {class: 'small grow'}, L('녹음 폴더', 'Recordings folder'), extra ? L(` · 추가 받는 폴더 ${extra}개`, ` · ${extra} extra inbox${extra === 1 ? '' : 'es'}`) : null),
      btn({small: true, href: '/setup/3', label: L('폰 연결 다시 하기', 'Set up the phone again')})));
  }

  function updateRow(identity) {
    return row('b-update', L('업데이트', 'Updates'), null, h('div', {class: 'stack tight'},
      h('span', {class: 'small'}, L('엔진 ', 'Engine '), identity && identity.engine_version ? h('code', null, identity.engine_version) : L('버전을 확인할 수 없어요', 'version unavailable')),
      updateCheckControl('b-ucheck')));
  }

  // The panel for these settings (and what /api/status said). The engine card is the one the screen keeps; it is only placed here.
  function paint(server, identity) {
    const previous = last.server?.effective;
    last = {server, identity};
    if (['asr.model', 'second_pass.model'].some((key) => previous?.[key] !== server.effective[key])) watch.load();
    replace(el, h('section', {class: 'card', 'aria-label': L('기본 설정', 'Basic settings')},
      folderRow(server), languageRow(server), row('s-engine', L('요약 엔진', 'Summary engine'), null, engine.el, true), speedRow(server), phoneRow(identity), updateRow(identity)));
  }

  // The panel was hidden (the Advanced tab was open) and is shown again: the polls that paused go on.
  const resume = () => { watch.resume(); engine.resume(); };

  return {el, paint, watch, resume};
}

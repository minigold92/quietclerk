// A preset saves the first model, second pass and correction settings with one PUT /api/settings.
export const KEYS = ['asr.model', 'second_pass.model', 'providers.codex.speed', 'providers.parallel'];
export const PRESETS = [
  {id: 'fast', values: {'asr.model': 'cohere-nano', 'second_pass.model': 'off', 'providers.codex.speed': 'fast', 'providers.parallel': 3}},
  {id: 'balanced', values: {'asr.model': 'cohere-nano', 'second_pass.model': 'off', 'providers.codex.speed': 'standard', 'providers.parallel': 3}},
  {id: 'accurate', values: {'asr.model': 'cohere-2', 'second_pass.model': 'off', 'providers.codex.speed': 'standard', 'providers.parallel': 3}},
];

// 'fast' | 'balanced' | 'accurate' | 'custom' for the settings the engine reports (effective values).
export function presetOf(effective) {
  const hit = PRESETS.find((preset) => KEYS.every((key) => effective[key] === preset.values[key]));
  return hit ? hit.id : 'custom';
}

// The body of the one PUT that applies a step.
export const bodyOf = (id) => ({...PRESETS.find((preset) => preset.id === id).values});

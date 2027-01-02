import assert from 'node:assert/strict';

import { TRANSCRIPTION_STATES, hasTranscriptionHealth, transcriptionSummary } from '../portal/static/js/transcription-health.js';

const base = {
  window_seconds: 300,
  transcribed_seconds: 0,
  dropped_seconds: 0,
  chunk_seconds_p50: null,
  chunk_seconds_p95: null,
  complete: true,
};

assert.equal(transcriptionSummary({ ...base, state: 'idle' }), 'No speech transcribed in the last 5 minutes.');

assert.equal(
  transcriptionSummary({ ...base, state: 'healthy', transcribed_seconds: 240, chunk_seconds_p50: 1.1 }),
  '240 s of speech transcribed in the last 5 minutes.',
);

assert.equal(
  transcriptionSummary({
    ...base,
    state: 'lagging',
    transcribed_seconds: 279,
    dropped_seconds: 21,
    chunk_seconds_p50: 1.5,
    chunk_seconds_p95: 4,
  }),
  '21 s of speech dropped, 279 s of speech transcribed in the last 5 minutes. Most chunks take 1.5 s to transcribe, the slowest 4 s or more.',
);

assert.equal(
  transcriptionSummary({ ...base, state: 'lagging', transcribed_seconds: 216, dropped_seconds: 24, chunk_seconds_p50: 4 }),
  '24 s of speech dropped, 216 s of speech transcribed in the last 5 minutes. Most chunks take 4 s to transcribe.',
);

assert.equal(
  transcriptionSummary({ ...base, state: 'lagging', transcribed_seconds: 0, dropped_seconds: 18 }),
  '18 s of speech dropped, 0 s of speech transcribed in the last 5 minutes.',
);

assert.match(
  transcriptionSummary({ ...base, state: 'idle', complete: false }),
  /^No speech transcribed in the last 5 minutes\. The server is very busy, so only its latest audio is counted\.$/,
);

assert.equal(
  transcriptionSummary({ state: 'healthy', transcribed_seconds: 30, dropped_seconds: 0 }),
  '30 s of speech transcribed in the last 5 minutes.',
);

assert.deepEqual(Object.keys(TRANSCRIPTION_STATES).sort(), ['healthy', 'idle', 'lagging']);

// A room with nothing counted (nobody spoke yet, or a streaming provider) doesn't get the line.
assert.equal(hasTranscriptionHealth({ ...base, state: 'idle' }), false);
assert.equal(hasTranscriptionHealth({ ...base, state: 'healthy', transcribed_seconds: 30 }), true);
assert.equal(hasTranscriptionHealth({ ...base, state: 'lagging', dropped_seconds: 6 }), true);
assert.equal(hasTranscriptionHealth(undefined), false);

console.log('transcription health summary tests passed');

export const TRANSCRIPTION_STATES = {
  idle: ['Idle', 'is-off'],
  healthy: ['Keeping up', 'is-on'],
  lagging: ['Dropping speech', 'is-problem'],
};

// Only providers that transcribe in chunks (local Whisper, Atlas Cloud) are counted. A room on a streaming
// provider stays idle for ever, so the line is shown only once a room has something to report.
export function hasTranscriptionHealth(data) {
  return Boolean(data) && data.state !== 'idle';
}

export function transcriptionSummary(data) {
  const minutes = Math.round((data.window_seconds || 300) / 60);
  const partial = data.complete === false ? ' The server is very busy, so only its latest audio is counted.' : '';
  if (data.state === 'idle') return `No speech transcribed in the last ${minutes} minutes.${partial}`;
  const heard = `${data.transcribed_seconds} s of speech transcribed`;
  if (!data.dropped_seconds) return `${heard} in the last ${minutes} minutes.${partial}`;
  const slowest = data.chunk_seconds_p95 ? `, the slowest ${data.chunk_seconds_p95} s or more` : '';
  const pace = data.chunk_seconds_p50 ? ` Most chunks take ${data.chunk_seconds_p50} s to transcribe${slowest}.` : '';
  return `${data.dropped_seconds} s of speech dropped, ${heard} in the last ${minutes} minutes.${pace}${partial}`;
}

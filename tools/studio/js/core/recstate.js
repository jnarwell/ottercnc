// Whether the status bar shows REC: only when the server says camera frames are being kept
// (/api/status camera.rec.recording, tools/recorder.py health). No recorder ({off: true}: the
// simulator, --no-record), a stopped writer, images paused for disk or no frame lately: no REC.
export function recordingOn(rec) {
  return !!(rec && !rec.off && rec.recording === true);
}

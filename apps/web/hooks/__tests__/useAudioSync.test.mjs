import test from "node:test";
import assert from "node:assert/strict";
import { findActiveTurnIndex, formatAudioTime } from "../../lib/audioSync.mjs";

const SAMPLE_TURNS = [
  { start_sec: 0.0, end_sec: 4.0 },
  { start_sec: 3.95, end_sec: 8.5 },   // 50ms crossfade overlap with turn 0
  { start_sec: 8.45, end_sec: 14.0 },  // 50ms crossfade overlap with turn 1
  { start_sec: 13.95, end_sec: 20.0 },
];

test("findActiveTurnIndex handles empty and negative times", () => {
  assert.equal(findActiveTurnIndex([], 1.0), -1);
  assert.equal(findActiveTurnIndex(SAMPLE_TURNS, -0.5), -1);
  assert.equal(findActiveTurnIndex(SAMPLE_TURNS, Number.NaN), -1);
});

test("findActiveTurnIndex tracks turns via binary search and resolves crossfade overlaps", () => {
  assert.equal(findActiveTurnIndex(SAMPLE_TURNS, 0.0), 0);
  assert.equal(findActiveTurnIndex(SAMPLE_TURNS, 2.5), 0);
  // At 3.95 (incoming speaker crossfade start), highlight advances cleanly to turn 1
  assert.equal(findActiveTurnIndex(SAMPLE_TURNS, 3.95), 1);
  assert.equal(findActiveTurnIndex(SAMPLE_TURNS, 6.2), 1);
  // At 8.45, highlight advances cleanly to turn 2
  assert.equal(findActiveTurnIndex(SAMPLE_TURNS, 8.45), 2);
  // Final turn active right up to end_sec
  assert.equal(findActiveTurnIndex(SAMPLE_TURNS, 19.8), 3);
});

test("findActiveTurnIndex clamps cleanly past end of final turn", () => {
  assert.equal(findActiveTurnIndex(SAMPLE_TURNS, 20.0), 3);
  assert.equal(findActiveTurnIndex(SAMPLE_TURNS, 21.0), -1);
});

test("formatAudioTime formats MM:SS cleanly", () => {
  assert.equal(formatAudioTime(0), "00:00");
  assert.equal(formatAudioTime(65.9), "01:05");
  assert.equal(formatAudioTime(240), "04:00");
  assert.equal(formatAudioTime(-5), "00:00");
});

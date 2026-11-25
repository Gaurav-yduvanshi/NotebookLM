/**
 * Pure binary-search turn lookup & formatting utilities for synchronized podcast playback.
 * Kept as ES module so both Next.js/TypeScript and `node --test` exercise the exact implementation.
 */

/**
 * Find the active turn index for `currentTime` in O(log N) via binary search.
 *
 * Returns the LAST turn whose `start_sec <= currentTime` (so across a 50ms
 * crossfade overlap where turn[k+1].start_sec < turn[k].end_sec, the highlight
 * advances smoothly to the incoming speaker without flickering).
 *
 * Returns -1 when `turns` is empty, `currentTime < turns[0].start_sec`, or
 * playback has progressed well past the final turn (`currentTime > last.end_sec + 0.5`).
 */
export function findActiveTurnIndex(turns, currentTime) {
  if (!Array.isArray(turns) || turns.length === 0 || !Number.isFinite(currentTime)) {
    return -1;
  }

  const firstStart = Number(turns[0]?.start_sec ?? 0);
  if (currentTime < firstStart) {
    return -1;
  }

  const lastTurn = turns[turns.length - 1];
  const lastEnd = Number(lastTurn?.end_sec ?? 0);
  if (lastEnd > 0 && currentTime > lastEnd + 0.5) {
    return -1;
  }

  let lo = 0;
  let hi = turns.length - 1;
  let best = 0;

  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const startSec = Number(turns[mid]?.start_sec ?? 0);
    if (startSec <= currentTime) {
      best = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }

  return best;
}

export function formatAudioTime(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "00:00";
  const total = Math.floor(seconds);
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${mins.toString().padStart(2, "0")}:${secs.toString().padStart(2, "0")}`;
}

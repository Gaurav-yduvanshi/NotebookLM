export interface TimedTurn {
  start_sec: number;
  end_sec: number;
}

export function findActiveTurnIndex(turns: readonly TimedTurn[], currentTime: number): number;
export function formatAudioTime(seconds: number): string;

/**
 * Formats a timestamp in seconds to HH:MM:SS.cs (centiseconds)
 */
export function formatTimecode(seconds: number): string {
  if (isNaN(seconds) || seconds < 0) {
    return "00:00:00.00";
  }
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  const cs = Math.floor((seconds % 1) * 100);

  const pad = (n: number, z = 2) => String(n).padStart(z, "0");
  return `${pad(h)}:${pad(m)}:${pad(s)}.${pad(cs)}`;
}

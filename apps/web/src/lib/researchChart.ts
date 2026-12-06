/** Downsample by time bucket while preserving local extrema and both endpoints. */
export function seriesPoints(
  rows: { ts_us: number; value: number }[], buckets = 160,
): string {
  if (!rows.length) return "";
  const first = rows[0].ts_us;
  const duration = rows[rows.length - 1].ts_us - first || 1;
  let low = rows[0].value;
  let high = rows[0].value;
  const ranges = new Map<number, { min: number; max: number }>();
  rows.forEach((row, index) => {
    low = Math.min(low, row.value);
    high = Math.max(high, row.value);
    const bucket = Math.floor((row.ts_us - first) / duration * buckets);
    const current = ranges.get(bucket);
    if (!current) ranges.set(bucket, { min: index, max: index });
    else {
      if (row.value < rows[current.min].value) current.min = index;
      if (row.value > rows[current.max].value) current.max = index;
    }
  });
  const indices = [...new Set([0, ...Array.from(ranges.values(), ({ min, max }) =>
    [Math.min(min, max), Math.max(min, max)]).flat(), rows.length - 1])];
  return indices.map((index) => {
    const row = rows[index];
    const x = 8 + 584 * (row.ts_us - first) / duration;
    const y = high === low ? 70 : 8 + 124 * (high - row.value) / (high - low);
    return `${x.toFixed(2)},${y.toFixed(2)}`;
  }).join(" ");
}

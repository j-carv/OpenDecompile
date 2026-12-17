export interface DiffLine {
  type: "same" | "add" | "del";
  oldLine?: number;
  newLine?: number;
  text: string;
}

/**
 * Lightweight LCS line diff for comparing original vs reconstructed source code.
 * Falls back cleanly if either file exceeds 800 lines to keep the UI instant.
 */
export function computeLineDiff(before: string, after: string): DiffLine[] {
  const a = (before || "").split("\n");
  const b = (after || "").split("\n");
  const n = a.length;
  const m = b.length;

  if (n * m > 400_000) {
    const out: DiffLine[] = [];
    for (let i = 0; i < n; i++) out.push({ type: "del", oldLine: i + 1, text: a[i] });
    for (let j = 0; j < m; j++) out.push({ type: "add", newLine: j + 1, text: b[j] });
    return out;
  }

  const dp: Uint32Array[] = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) {
    const row = dp[i];
    const nextRow = dp[i + 1];
    for (let j = m - 1; j >= 0; j--) {
      if (a[i] === b[j]) {
        row[j] = nextRow[j + 1] + 1;
      } else {
        row[j] = nextRow[j] >= row[j + 1] ? nextRow[j] : row[j + 1];
      }
    }
  }

  const result: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      result.push({ type: "same", oldLine: i + 1, newLine: j + 1, text: a[i] });
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      result.push({ type: "del", oldLine: i + 1, text: a[i] });
      i++;
    } else {
      result.push({ type: "add", newLine: j + 1, text: b[j] });
      j++;
    }
  }
  while (i < n) {
    result.push({ type: "del", oldLine: i + 1, text: a[i] });
    i++;
  }
  while (j < m) {
    result.push({ type: "add", newLine: j + 1, text: b[j] });
    j++;
  }
  return result;
}

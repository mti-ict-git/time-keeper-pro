/**
 * The error recorded for a child process that exited with a non-zero code.
 *
 * The attendance script prints why it failed as its last stderr line, for
 * example `Orange push failed: ...` with exit code 2, and a Python traceback
 * ends with the exception. Without that line the runner status, the run log,
 * and the `run_end` log entry only said `Exited with code N`.
 */
export function describeFailedExit(code: number | null, stderr: string, maxReasonLength = 500): string {
  const base = `Exited with code ${String(code)}`;
  const lines = stderr
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0);
  const reason = lines[lines.length - 1];
  if (!reason) return base;
  const clipped = reason.length > maxReasonLength ? `${reason.slice(0, maxReasonLength)}…` : reason;
  return `${base}: ${clipped}`;
}

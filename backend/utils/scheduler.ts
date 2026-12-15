/**
 * Keeps the in-process schedulers (MTIUsers sync, OrangeScheduleDaily prefetch,
 * attendance runner) alive when a run fails.
 *
 * Neither a timer callback nor an Express 4 route handler catches a rejected
 * promise, and Node exits on an unhandled rejection. On 2026-12-09 a database
 * write that failed at the end of an attendance run escaped that way and took
 * the whole API down; ingest and the Orange push then stopped for six days.
 */

export function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/**
 * Runs one scheduled tick, then arms the next one whatever the tick did. Every
 * scheduler timer goes through here, so a failed run is reported instead of
 * ending its loop or the process. Never rejects.
 */
export async function runThenReschedule(
  label: string,
  run: () => Promise<void>,
  scheduleNext: () => void,
): Promise<void> {
  try {
    await run();
  } catch (err) {
    console.error(`${label} Scheduled run failed:`, errorMessage(err));
  }
  try {
    scheduleNext();
  } catch (err) {
    console.error(`${label} Could not schedule the next run:`, errorMessage(err));
  }
}

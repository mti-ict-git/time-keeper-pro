import type { Router } from "express";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/**
 * Reproduces the 2026-12-09 production outage. The database became unreachable
 * while a scheduler was running, a log write threw inside the timer callback,
 * and Node exited on the unhandled rejection. Each loop must instead report the
 * failure and arm its next run.
 */

const sim = vi.hoisted(() => {
  const state = { dbDown: false };
  const outage = () => new Error("Failed to connect to 10.60.10.47:1433 - Could not connect (sequence)");
  const makePool = () => ({
    request() {
      const req = {
        input: () => req,
        query: async () => {
          if (state.dbDown) throw outage();
          return { recordset: [], rowsAffected: [0] };
        },
      };
      return req;
    },
  });
  const getPool = async () => {
    if (state.dbDown) throw outage();
    return makePool();
  };
  return { state, getPool };
});

vi.mock("../db", () => ({ getPool: sim.getPool }));
vi.mock("../dataDb", () => ({ getDataDbPool: sim.getPool }));
vi.mock("../orangeDb", () => ({ getOrangePool: sim.getPool }));
vi.mock("../sync", () => ({
  runScheduleSync: async () => {
    throw new Error("Orange unreachable");
  },
}));
// The attendance Python script, finishing successfully straight away.
vi.mock("node:child_process", async () => {
  const { EventEmitter } = await import("node:events");
  return {
    spawn: () => {
      const child = Object.assign(new EventEmitter(), {
        stdout: new EventEmitter(),
        stderr: new EventEmitter(),
        kill: () => true,
      });
      queueMicrotask(() => child.emit("close", 0));
      return child;
    },
  };
});

type RouteHandler = (req: unknown, res: unknown, next: () => void) => unknown;
type RouterLayer = {
  route?: { path: string; methods: Record<string, boolean>; stack: Array<{ handle: RouteHandler }> };
};

/** Calls a synchronous GET status route and returns the JSON it sends. */
function getStatus(router: Router, routePath: string): Record<string, unknown> {
  const layer = (router as unknown as { stack: RouterLayer[] }).stack.find(
    (l) => l.route?.path === routePath && l.route.methods.get,
  );
  if (!layer?.route) throw new Error(`GET ${routePath} not found`);
  let body: Record<string, unknown> = {};
  const res = {
    json(payload: Record<string, unknown>) {
      body = payload;
      return res;
    },
  };
  layer.route.stack[0].handle({ query: {}, body: {} }, res, () => undefined);
  return body;
}

function nextRunTime(status: Record<string, unknown>): number {
  const value = status.nextRunAt;
  if (value instanceof Date) return value.getTime();
  return value ? new Date(String(value)).getTime() : Number.NaN;
}

/** Real event-loop turns, in which pending work finishes and Node reports unhandled rejections. */
async function settle(): Promise<void> {
  for (let i = 0; i < 3; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

let unhandled: unknown[] = [];
const recordUnhandled = (reason: unknown): void => {
  unhandled.push(reason);
};

beforeEach(() => {
  vi.resetModules();
  unhandled = [];
  sim.state.dbDown = false;
  process.on("unhandledRejection", recordUnhandled);
  // setImmediate stays real so settle() can give Node a real turn.
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
  vi.spyOn(console, "log").mockImplementation(() => undefined);
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  vi.spyOn(console, "error").mockImplementation(() => undefined);
});

afterEach(() => {
  process.off("unhandledRejection", recordUnhandled);
  vi.useRealTimers();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("scheduler loops when the database goes down", () => {
  it("attendance runner: a run log that cannot be saved neither crashes nor stops the loop", async () => {
    vi.stubEnv("ATTENDANCE_ENABLED", "true");
    vi.stubEnv("ATTENDANCE_USE_DB_SETTINGS", "false");
    vi.stubEnv("ATTENDANCE_INTERVAL_MINUTES", "10");
    const { attendanceRouter } = await import("./attendance");
    await settle();
    expect(nextRunTime(getStatus(attendanceRouter, "/runner/status"))).toBeGreaterThan(Date.now());

    sim.state.dbDown = true;
    await vi.advanceTimersByTimeAsync(10 * 60 * 1000);
    const tickedAt = Date.now();
    await settle();

    const status = getStatus(attendanceRouter, "/runner/status");
    expect(unhandled).toEqual([]);
    expect(status.running).toBe(false);
    expect((status.lastRun as { success: boolean }).success).toBe(true);
    expect(nextRunTime(status)).toBe(tickedAt + 10 * 60 * 1000);
  });

  it("MTIUsers sync: a failed sync whose log also fails is retried instead of crashing", async () => {
    vi.stubEnv("SYNC_INTERVAL_MINUTES", "5");
    vi.stubEnv("SYNC_RETRY_BASE_MS", "30000");
    const { syncRouter } = await import("./sync");
    await settle();
    expect(nextRunTime(getStatus(syncRouter, "/status"))).toBeGreaterThan(Date.now());

    sim.state.dbDown = true;
    await vi.advanceTimersByTimeAsync(5 * 60 * 1000);
    const tickedAt = Date.now();
    await settle();

    const status = getStatus(syncRouter, "/status");
    expect(unhandled).toEqual([]);
    expect(status.running).toBe(false);
    expect(status.retrying).toBe(true);
    expect(nextRunTime(status)).toBe(tickedAt + 30000);
  });

  it("OrangeScheduleDaily prefetch: neither the startup sweep nor a timed run crashes when its log cannot be saved", async () => {
    vi.stubEnv("ORANGE_SCHEDULE_PREFETCH_INTERVAL_MINUTES", "30");
    const { schedulingRouter } = await import("./scheduling");
    await settle();

    sim.state.dbDown = true;
    await vi.advanceTimersByTimeAsync(15_000); // startup sweep
    await settle();
    expect(unhandled).toEqual([]);

    await vi.advanceTimersByTimeAsync(30 * 60 * 1000 - 15_000); // first timed run
    const tickedAt = Date.now();
    await settle();

    const status = getStatus(schedulingRouter, "/by-date/prefetch/status");
    expect(unhandled).toEqual([]);
    expect(status.running).toBe(false);
    expect((status.lastRun as { success: boolean }).success).toBe(false);
    expect(nextRunTime(status)).toBe(tickedAt + 30 * 60 * 1000);
  });
});

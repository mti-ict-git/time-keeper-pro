import { describe, expect, it } from "vitest";
import { describeFailedExit } from "./processExit";

describe("describeFailedExit", () => {
  it("adds the last stderr line, where the attendance script prints why it failed", () => {
    const stderr = [
      "Orange push: ID 941809 (MTI240629 at 2026-12-11 06:35:21) left pending. error 2628: String or binary data would be truncated",
      "Orange push failed: 1 rows failed and stay pending; first: ID 941809",
      "",
    ].join("\r\n");
    expect(describeFailedExit(2, stderr)).toBe(
      "Exited with code 2: Orange push failed: 1 rows failed and stay pending; first: ID 941809",
    );
  });

  it("ends with the exception of a Python traceback", () => {
    const stderr = [
      "Traceback (most recent call last):",
      '  File "backend/attendance_report_modv8_1.py", line 1988, in <module>',
      "pymssql.exceptions.OperationalError: (20009, b'DB-Lib error message 20009, severity 9')",
    ].join("\n");
    expect(describeFailedExit(1, stderr)).toBe(
      "Exited with code 1: pymssql.exceptions.OperationalError: (20009, b'DB-Lib error message 20009, severity 9')",
    );
  });

  it("keeps the bare exit code when stderr is empty", () => {
    expect(describeFailedExit(1, " \n\n")).toBe("Exited with code 1");
    expect(describeFailedExit(null, "")).toBe("Exited with code null");
  });

  it("clips a very long reason", () => {
    expect(describeFailedExit(2, "x".repeat(600), 500)).toBe(`Exited with code 2: ${"x".repeat(500)}…`);
  });
});

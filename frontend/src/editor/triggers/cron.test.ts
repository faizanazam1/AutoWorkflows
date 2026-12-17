import { describe, expect, it } from "vitest";
import {
  CronParseError,
  describeCron,
  isKnownTimezone,
  nextFires,
  parseCron,
} from "./cron";

describe("describeCron", () => {
  it.each([
    ["* * * * *", "Every minute"],
    ["*/5 * * * *", "Every 5 minutes"],
    ["0 * * * *", "Every hour, on the hour"],
    ["30 * * * *", "Every hour, at minute 30"],
    ["0 9 * * *", "At 09:00"],
    ["0 9 * * 1-5", "At 09:00, on Monday to Friday"],
    ["30 8,17 * * 1,3", "At 08:30 and 17:30, on Monday and Wednesday"],
    ["0 0 1 * *", "At 00:00, on day 1 of the month"],
    ["0 12 * 6-8 *", "At 12:00, in June to August"],
    ["0 9 * * 7", "At 09:00, on Sunday"],
  ])("reads %s as %s", (expression, words) => {
    expect(describeCron(parseCron(expression))).toBe(words);
  });
});

describe("parseCron", () => {
  it("names the field that is wrong", () => {
    expect(() => parseCron("61 * * * *")).toThrow(
      /minute field is out of range/,
    );
    expect(() => parseCron("* * *")).toThrow(/five fields/);
    expect(() => parseCron("5/2 * * * *")).toThrow(CronParseError);
    expect(() => parseCron("9-5 * * * *")).toThrow(/runs backwards/);
  });
});

describe("nextFires", () => {
  it("lists the next fires in the given zone", () => {
    // 2026-12-16 10:00 UTC is 11:00 in Berlin (UTC+1), so the next 09:00 is tomorrow.
    const fires = nextFires(
      parseCron("0 9 * * *"),
      "Europe/Berlin",
      new Date("2026-12-16T10:00:00Z"),
      3,
    );
    expect(fires.map((fire) => fire.toISOString())).toEqual([
      "2026-12-17T08:00:00.000Z",
      "2026-12-18T08:00:00.000Z",
      "2026-12-19T08:00:00.000Z",
    ]);
  });

  it("skips weekends for a weekday schedule", () => {
    // 2026-12-18 is a Friday.
    const fires = nextFires(
      parseCron("0 9 * * 1-5"),
      "UTC",
      new Date("2026-12-18T10:00:00Z"),
      2,
    );
    expect(fires.map((fire) => fire.toISOString())).toEqual([
      "2026-12-21T09:00:00.000Z",
      "2026-12-22T09:00:00.000Z",
    ]);
  });

  it("never fires at a wall-clock time that does not exist", () => {
    // New York springs forward on 2026-03-08: 02:30 does not exist that day.
    const fires = nextFires(
      parseCron("30 2 * * *"),
      "America/New_York",
      new Date("2026-03-07T12:00:00Z"),
      2,
    );
    expect(fires.map((fire) => fire.toISOString())).toEqual([
      "2026-03-09T06:30:00.000Z",
      "2026-03-10T06:30:00.000Z",
    ]);
  });
});

describe("isKnownTimezone", () => {
  it("accepts IANA names and refuses nonsense", () => {
    expect(isKnownTimezone("Europe/Berlin")).toBe(true);
    expect(isKnownTimezone("Mars/Olympus")).toBe(false);
  });
});

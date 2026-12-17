/**
 * A browser-side reading of a five-field cron expression, for the schedule editor's preview: the
 * plain-words sentence and the next fire times. It follows the server's syntax (domain/cron.py):
 * comma lists of a star, N, A-B, a star with a step, and A-B with a step; day of week 0-7 with 0 and 7 both Sunday; when
 * both day fields are restricted a day matches if either does. The server stays the judge: it also
 * refuses a too-frequent schedule, and its message is what the editor shows when saving fails.
 */

export class CronParseError extends Error {}

export interface ParsedCron {
  minutes: number[];
  hours: number[];
  daysOfMonth: number[];
  months: number[];
  /** 0 to 6, Sunday is 0. */
  daysOfWeek: number[];
  /** The raw field text, for the wording. */
  fields: [string, string, string, string, string];
  domRestricted: boolean;
  dowRestricted: boolean;
}

const RANGES = [
  ["minute", 0, 59],
  ["hour", 0, 23],
  ["day of month", 1, 31],
  ["month", 1, 12],
  ["day of week", 0, 7],
] as const;

function number(text: string, name: string): number {
  if (!/^[0-9]+$/.test(text)) {
    throw new CronParseError(
      `the ${name} field has '${text}', which is not a number`,
    );
  }
  return Number(text);
}

function expandItem(
  item: string,
  name: string,
  low: number,
  high: number,
): number[] {
  if (item === "")
    throw new CronParseError(`the ${name} field has an empty list item`);
  const [base = "", stepText] = item.split("/") as [string, string?];
  const step = stepText === undefined ? 1 : number(stepText, name);
  if (step < 1) {
    throw new CronParseError(
      `the ${name} field has a step of ${step}; a step is at least 1`,
    );
  }
  let start: number;
  let end: number;
  if (base === "*") {
    start = low;
    end = high;
  } else if (base.includes("-")) {
    const [a = "", b = ""] = base.split("-");
    start = number(a, name);
    end = number(b, name);
    if (start > end) {
      throw new CronParseError(
        `the ${name} range ${start}-${end} runs backwards`,
      );
    }
  } else {
    if (stepText !== undefined) {
      throw new CronParseError(
        `the ${name} field supports steps only after '*' or a range`,
      );
    }
    start = number(base, name);
    end = start;
  }
  if (start < low || end > high) {
    throw new CronParseError(
      `the ${name} field is out of range ${low}-${high}`,
    );
  }
  const values: number[] = [];
  for (let value = start; value <= end; value += step) values.push(value);
  return values;
}

function expandField(text: string, index: number): number[] {
  const [name, low, high] = RANGES[index] as (typeof RANGES)[number];
  const values = new Set<number>();
  for (const item of text.split(",")) {
    for (const value of expandItem(item, name, low, high)) values.add(value);
  }
  return [...values].sort((a, b) => a - b);
}

export function parseCron(expression: string): ParsedCron {
  const fields = expression.trim().split(/\s+/);
  if (fields.length !== 5 || fields[0] === "") {
    throw new CronParseError(
      `a cron expression has five fields (minute hour day-of-month month day-of-week), not ${expression.trim() === "" ? 0 : fields.length}`,
    );
  }
  const [m, h, dom, mon, dow] = fields as [
    string,
    string,
    string,
    string,
    string,
  ];
  const weekdays = expandField(dow, 4).map((day) => day % 7);
  return {
    minutes: expandField(m, 0),
    hours: expandField(h, 1),
    daysOfMonth: expandField(dom, 2),
    months: expandField(mon, 3),
    daysOfWeek: [...new Set(weekdays)].sort((a, b) => a - b),
    fields: [m, h, dom, mon, dow],
    domRestricted: !dom.startsWith("*"),
    dowRestricted: !dow.startsWith("*"),
  };
}

/** Whether the zone name is one the browser knows. */
export function isKnownTimezone(zone: string): boolean {
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: zone });
    return true;
  } catch {
    return false;
  }
}

interface WallClock {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
}

function wallClock(instant: number, zone: string): WallClock {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: zone,
    hourCycle: "h23",
    year: "numeric",
    month: "numeric",
    day: "numeric",
    hour: "numeric",
    minute: "numeric",
  }).formatToParts(new Date(instant));
  const read = (type: string) =>
    Number(parts.find((part) => part.type === type)?.value);
  return {
    year: read("year"),
    month: read("month"),
    day: read("day"),
    hour: read("hour"),
    minute: read("minute"),
  };
}

/** The offset of the zone from UTC at an instant, in milliseconds. */
function offsetAt(instant: number, zone: string): number {
  const clock = wallClock(instant, zone);
  const asUtc = Date.UTC(
    clock.year,
    clock.month - 1,
    clock.day,
    clock.hour,
    clock.minute,
  );
  return asUtc - Math.floor(instant / 60000) * 60000;
}

/** The instant of a wall-clock time in the zone, or null when that time does not exist (a gap). */
function instantOf(clock: WallClock, zone: string): number | null {
  const naive = Date.UTC(
    clock.year,
    clock.month - 1,
    clock.day,
    clock.hour,
    clock.minute,
  );
  let guess = naive - offsetAt(naive, zone);
  guess = naive - offsetAt(guess, zone);
  const back = wallClock(guess, zone);
  return back.hour === clock.hour &&
    back.minute === clock.minute &&
    back.day === clock.day
    ? guess
    : null;
}

function dayMatches(
  cron: ParsedCron,
  year: number,
  month: number,
  day: number,
): boolean {
  if (!cron.months.includes(month)) return false;
  const weekday = new Date(Date.UTC(year, month - 1, day)).getUTCDay();
  const domOk = cron.daysOfMonth.includes(day);
  const dowOk = cron.daysOfWeek.includes(weekday);
  if (cron.domRestricted && cron.dowRestricted) return domOk || dowOk;
  return domOk && dowOk;
}

/** The next `count` fire times after `after`, as instants. The zone must be known. */
export function nextFires(
  cron: ParsedCron,
  zone: string,
  after: Date,
  count = 5,
): Date[] {
  const fires: Date[] = [];
  const start = wallClock(after.getTime(), zone);
  const cursor = new Date(Date.UTC(start.year, start.month - 1, start.day));
  // Two years of days is far past any real schedule; a rare one (Feb 29) is searched further.
  for (let step = 0; step < 366 * 8 && fires.length < count; step += 1) {
    const year = cursor.getUTCFullYear();
    const month = cursor.getUTCMonth() + 1;
    const day = cursor.getUTCDate();
    if (dayMatches(cron, year, month, day)) {
      for (const hour of cron.hours) {
        for (const minute of cron.minutes) {
          const at = instantOf({ year, month, day, hour, minute }, zone);
          if (at !== null && at > after.getTime()) fires.push(new Date(at));
        }
      }
    }
    cursor.setUTCDate(cursor.getUTCDate() + 1);
  }
  return fires.sort((a, b) => a.getTime() - b.getTime()).slice(0, count);
}

const WEEKDAYS = [
  "Sunday",
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
];
const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

function joinWords(items: string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items.at(-1)}`;
}

/** Consecutive runs become "Monday to Friday"; the rest are listed. */
function describeRuns(
  values: number[],
  name: (value: number) => string,
): string {
  const runs: number[][] = [];
  for (const value of values) {
    const last = runs.at(-1);
    if (last && value === (last.at(-1) as number) + 1) last.push(value);
    else runs.push([value]);
  }
  return joinWords(
    runs.map((run) =>
      run.length >= 3
        ? `${name(run[0] as number)} to ${name(run.at(-1) as number)}`
        : run.map(name).join(" and "),
    ),
  );
}

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

function plural(count: number, unit: string): string {
  return count === 1 ? `every ${unit}` : `every ${count} ${unit}s`;
}

function timePhrase(cron: ParsedCron): string {
  const [minuteField, hourField] = cron.fields;
  const everyMinute = cron.minutes.length === 60;
  const everyHour = cron.hours.length === 24;
  const minuteStep = /^\*\/(\d+)$/.exec(minuteField);
  const hourStep = /^\*\/(\d+)$/.exec(hourField);

  if (everyMinute && everyHour) return "Every minute";
  if (minuteStep && everyHour) return `Every ${minuteStep[1]} minutes`;
  if (everyHour && cron.minutes.length === 1) {
    const minute = cron.minutes[0] as number;
    return minute === 0
      ? "Every hour, on the hour"
      : `Every hour, at minute ${minute}`;
  }
  if (hourStep && cron.minutes.length === 1) {
    const at = cron.minutes[0] as number;
    return `At minute ${at}, ${plural(Number(hourStep[1]), "hour")}`;
  }
  if (cron.hours.length * cron.minutes.length <= 6) {
    const times: string[] = [];
    for (const hour of cron.hours) {
      for (const minute of cron.minutes)
        times.push(`${pad(hour)}:${pad(minute)}`);
    }
    return `At ${joinWords(times)}`;
  }
  if (everyMinute) {
    return `Every minute, during ${describeRuns(cron.hours, (h) => `${pad(h)}:00`)}`;
  }
  return `At minute ${joinWords(cron.minutes.map(String))}, past hour ${joinWords(cron.hours.map(String))}`;
}

function dayPhrase(cron: ParsedCron): string {
  const parts: string[] = [];
  const dow = cron.dowRestricted
    ? `on ${describeRuns(cron.daysOfWeek, (day) => WEEKDAYS[day] as string)}`
    : "";
  const dom = cron.domRestricted
    ? `on day ${describeRuns(cron.daysOfMonth, String)} of the month`
    : "";
  if (dow && dom) parts.push(`${dom} or ${dow}`);
  else if (dow || dom) parts.push(dow || dom);
  if (cron.months.length < 12) {
    parts.push(
      `in ${describeRuns(cron.months, (month) => MONTHS[month - 1] as string)}`,
    );
  }
  return parts.join(", ");
}

/** The expression in plain words, for example "At 09:00, on Monday to Friday". */
export function describeCron(cron: ParsedCron): string {
  const days = dayPhrase(cron);
  return days === "" ? timePhrase(cron) : `${timePhrase(cron)}, ${days}`;
}

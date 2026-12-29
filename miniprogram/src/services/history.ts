import { getLedgerDataVersion, isCacheFresh, readCache, writeCache } from "./cache";
import { expenseDate } from "./ledger";
import { getActiveLedger, ledgerPath } from "./ledgers";
import { authenticated, cachedUser, getSession } from "./session";

interface DayTotal {
  date: string;
  count: number;
}

interface MonthOverview {
  month_total_cents: number;
  days: DayTotal[];
}

interface DayCell {
  id: string;
  day: number;
  count: number;
  future: boolean;
}

const CALENDAR_TTL_MS = 60 * 1000;
const CALENDAR_MAX_MONTHS = 12;

let openRequested = false;

export function requestHistoryCalendar() {
  openRequested = true;
}

export function takeHistoryCalendarRequest() {
  const requested = openRequested;
  openRequested = false;
  return requested;
}

function monthGrid(month: string, today: string, totals: DayTotal[]): DayCell[] {
  const start = new Date(month + "-01T00:00:00Z");
  const end = new Date(start);
  end.setUTCMonth(end.getUTCMonth() + 1);
  end.setUTCDate(0);
  const leading = (start.getUTCDay() + 6) % 7;
  const counts = new Map(totals.map((day) => [day.date, day.count]));
  const days: DayCell[] = [];
  for (let index = 0; index < leading; index++) {
    days.push({ id: "blank-" + index, day: 0, count: 0, future: false });
  }
  for (let day = 1; day <= end.getUTCDate(); day++) {
    const id = month + "-" + String(day).padStart(2, "0");
    days.push({ id, day, count: counts.get(id) || 0, future: id > today });
  }
  return days;
}

function calendarCacheKey(userId: number, ledgerId: number, month: string): string {
  return "cal:" + userId + ":" + ledgerId + ":" + month;
}

function calendarLruGroup(userId: number, ledgerId: number): string {
  return "cal:" + userId + ":" + ledgerId;
}

export function emptyCalendar() {
  return {
    month: "", today: "", currentMonth: "", days: [] as DayCell[],
    weekdays: ["一", "二", "三", "四", "五", "六", "日"],
    total: "", count: 0, loading: true, error: "",
  };
}

export function buildCachedCalendar(ledgerId: number, month: string) {
  const known = cachedUser();
  if (!known) return null;
  const active = getActiveLedger(known.id, known.timezone);
  const timezone = active.id === ledgerId ? active.timezone : known.timezone;
  const today = expenseDate(new Date(), timezone);
  const currentMonth = today.slice(0, 7);
  const targetMonth = month || currentMonth;
  const cached = readCache<MonthOverview>(calendarCacheKey(known.id, ledgerId, targetMonth), true);
  if (cached && cached.value) {
    return {
      ...emptyCalendar(),
      month: targetMonth,
      today,
      currentMonth,
      days: monthGrid(targetMonth, today, cached.value.days),
      total: (cached.value.month_total_cents / 100).toFixed(2),
      count: cached.value.days.reduce((sum, day) => sum + day.count, 0),
      loading: false,
      error: "",
    };
  }
  return {
    ...emptyCalendar(),
    month: targetMonth,
    today,
    currentMonth,
    days: monthGrid(targetMonth, today, []),
    total: "0.00",
    count: 0,
    loading: true,
    error: "",
  };
}

export async function loadCalendar(
  ledgerId: number,
  month: string,
  showGrid: (state: ReturnType<typeof emptyCalendar>) => void,
  force = false,
) {
  const { user } = await getSession();
  const active = getActiveLedger(user.id, user.timezone);
  const timezone = active.id === ledgerId ? active.timezone : user.timezone;
  const today = expenseDate(new Date(), timezone);
  const currentMonth = today.slice(0, 7);
  month = month || currentMonth;

  const cacheKey = calendarCacheKey(user.id, ledgerId, month);
  const version = getLedgerDataVersion(user.id, ledgerId);
  const cached = readCache<MonthOverview>(cacheKey, true);

  let fallbackState: ReturnType<typeof emptyCalendar>;
  if (cached && cached.value) {
    fallbackState = {
      ...emptyCalendar(),
      month,
      today,
      currentMonth,
      days: monthGrid(month, today, cached.value.days),
      total: (cached.value.month_total_cents / 100).toFixed(2),
      count: cached.value.days.reduce((sum, day) => sum + day.count, 0),
      loading: false,
      error: "",
    };
    showGrid(fallbackState);
    if (!force && isCacheFresh(cached, CALENDAR_TTL_MS, version)) {
      return fallbackState;
    }
  } else {
    fallbackState = {
      ...emptyCalendar(),
      month,
      today,
      currentMonth,
      days: monthGrid(month, today, []),
      total: "0.00",
      count: 0,
      loading: true,
      error: "",
    };
    showGrid(fallbackState);
  }

  const [year, number] = month.split("-").map(Number);
  try {
    const result = await authenticated<MonthOverview>(
      user.id, ledgerPath(ledgerId, "/calendar/month?year=" + year + "&month=" + number),
    );
    writeCache(cacheKey, result, {
      persist: true,
      version: getLedgerDataVersion(user.id, ledgerId),
      lruGroup: calendarLruGroup(user.id, ledgerId),
      maxEntries: CALENDAR_MAX_MONTHS,
    });
    return {
      ...emptyCalendar(),
      month,
      today,
      currentMonth,
      days: monthGrid(month, today, result.days),
      total: (result.month_total_cents / 100).toFixed(2),
      count: result.days.reduce((sum, day) => sum + day.count, 0),
      loading: false,
      error: "",
    };
  } catch (error) {
    return {
      ...fallbackState,
      loading: false,
      error: error instanceof Error ? error.message : "日历加载失败",
    };
  }
}

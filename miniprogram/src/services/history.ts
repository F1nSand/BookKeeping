import { expenseDate } from "./ledger";
import { authenticated, getSession } from "./session";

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

export function emptyCalendar() {
  return {
    month: "", today: "", currentMonth: "", days: [] as DayCell[],
    weekdays: ["一", "二", "三", "四", "五", "六", "日"],
    total: "", count: 0, loading: true, error: "",
  };
}

export async function loadCalendar(month: string, showGrid: (state: ReturnType<typeof emptyCalendar>) => void) {
  const { user } = await getSession();
  const today = expenseDate(new Date(), user.timezone);
  const currentMonth = today.slice(0, 7);
  month = month || currentMonth;
  const state = {
    ...emptyCalendar(), month, today, currentMonth, days: monthGrid(month, today, []),
  };
  showGrid(state);
  const [year, number] = month.split("-").map(Number);
  try {
    const result = await authenticated<MonthOverview>(user.id, "/calendar/month?year=" + year + "&month=" + number);
    return {
      ...state, days: monthGrid(month, today, result.days),
      total: (result.month_total_cents / 100).toFixed(2),
      count: result.days.reduce((sum, day) => sum + day.count, 0), loading: false,
    };
  } catch (error) {
    return { ...state, loading: false, error: error instanceof Error ? error.message : "日历加载失败" };
  }
}

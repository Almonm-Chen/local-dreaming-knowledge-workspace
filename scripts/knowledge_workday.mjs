// Read-only calendar gate shared with the recruitment pipeline reminder.
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { isWorkingDate } from '../../hrdemo-feishu-mcp/src/recruiting-monitor.mjs';

const workspace = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const configPath = path.join(workspace, 'runner-data/recruiting-monitor/config.json');
const overridesPath = path.join(workspace, 'runner-data/recruiting-monitor/calendar-overrides.json');
try {
  const args = process.argv.slice(2);
  if (args.length && (args.length !== 2 || args[0] !== '--date')) throw new Error('usage: knowledge_workday.mjs [--date YYYY-MM-DD]');
  const date = args[1] ?? new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(new Date());
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || new Date(`${date}T12:00:00Z`).toISOString().slice(0, 10) !== date) throw new Error('invalid date');
  const config = JSON.parse(await fs.readFile(configPath, 'utf8'));
  const overrides = JSON.parse(await fs.readFile(overridesPath, 'utf8'));
  const calendar = config.calendar;
  if (calendar?.timezone !== 'Asia/Shanghai' || !calendar.alternatingSaturday?.anchorDate || typeof calendar.alternatingSaturday.anchorWorking !== 'boolean') throw new Error('pipeline calendar unavailable or invalid');
  const working = isWorkingDate(date, calendar, overrides);
  const manual = overrides.dates?.[date];
  const reason = typeof manual === 'boolean' || typeof manual?.working === 'boolean' ? 'manual_override'
    : calendar.officialDaysOff?.includes(date) ? 'official_day_off'
    : calendar.officialWorkdays?.includes(date) ? 'official_workday'
    : 'weekday_or_alternating_saturday';
  console.log(JSON.stringify({ status: working ? 'run' : 'skip_non_working_day', date, timezone: 'Asia/Shanghai', working, reason, configPath, overridesPath }));
} catch (error) {
  console.log(JSON.stringify({ status: 'blocked_calendar_unavailable', working: false, error: error.message }));
  process.exitCode = 1;
}

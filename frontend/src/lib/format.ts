// A Show's date and time as the Buyer reads it (frontend design 3, the dates row): the API sends UTC, and the app is for
// India only, so it is always shown in India time, whatever zone the device is set to. The formatter is made once.
const showTime = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  dateStyle: 'medium',
  timeStyle: 'short',
})

export function formatShowTime(utc: string): string {
  return showTime.format(new Date(utc))
}

// The date tab on a Poster (DESIGN.md): the day and the month, in India time.
const showDay = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  day: 'numeric',
  month: 'short',
})

export function formatShowDay(utc: string): string {
  return showDay.format(new Date(utc))
}

// A price from the API's decimal string, in rupees (frontend design 3, the money row). The browser never adds prices.
const rupees = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' })

export function formatRupees(amount: string): string {
  // The string itself is formatted, so no step through a binary fraction can change a digit.
  return rupees.format(amount as `${number}`)
}

// What is left of a countdown: `1 day 02:03:04`, or `02:03:04` within the last day.
export function formatTimeLeft(seconds: number): string {
  const days = Math.floor(seconds / 86_400)
  const clock = [Math.floor(seconds / 3600) % 24, Math.floor(seconds / 60) % 60, seconds % 60]
    .map((part) => String(part).padStart(2, '0'))
    .join(':')
  if (days === 0) return clock
  return `${days} ${days === 1 ? 'day' : 'days'} ${clock}`
}

// India is UTC+5:30 all year. The Show form's `datetime-local` fields hold India time, whatever zone the device is set
// to (frontend design 3 and 4): `2026-12-06T02:00` there is `2026-12-05T20:30:00.000Z`.
const IST_OFFSET_MS = 330 * 60_000

export function istToUtc(local: string): string {
  return new Date(`${local}:00+05:30`).toISOString()
}

export function utcToIst(utc: string): string {
  return new Date(Date.parse(utc) + IST_OFFSET_MS).toISOString().slice(0, 16)
}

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

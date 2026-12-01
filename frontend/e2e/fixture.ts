import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

// The Show the browser tests look at, put into Postgres by SQL (04-11, Decisions). The other way, the API as an approved
// Organizer, needs an Organizer who signs in (F2) and an Admin who approves them (F4), and neither sign-in exists yet. The
// rows have fixed IDs so the teardown removes exactly these, and a crashed run leaves nothing that blocks the next one.
const venueId = 'e2e00000-0000-4000-8000-000000000001'
const organizerId = 'e2e00000-0000-4000-8000-000000000002'
const showId = 'e2e00000-0000-4000-8000-000000000003'

// The Show starts at 20:30 UTC on 5 Dec 2099, which is 2:00 am on 6 Dec in India (UTC+5:30): the Indian date is not the
// UTC date, so a page that shows UTC fails. The year is far ahead so the Show stays "ahead" for ever, and last in the
// soonest-first list: the first page holds 20, so the database the tests run on must hold fewer than 20 other Shows.
export const testShow = {
  name: 'E2E Midnight Show',
  performer: 'E2E Performer',
  where: 'E2E Arena, Testville',
  // The wording between the date and the time is the browser's own: Chromium and Firefox print `6 Dec 2099, 2:00 am`, WebKit
  // `6 Dec 2099 at 2:00 AM`. The date and the time are what must be Indian (UTC would be `5 Dec 2099` and `8:30 pm`).
  when: /6 Dec 2099\D+2:00 [ap]m/i,
}

const repoRoot = fileURLToPath(new URL('../..', import.meta.url))

// The superuser of the Compose Postgres, through its own container: no password and no open port are needed.
function psql(sql: string) {
  execFileSync(
    'docker',
    ['compose', 'exec', '-T', 'postgres', 'psql', '--username=concert', '--dbname=concert'].concat([
      '--set=ON_ERROR_STOP=1',
      '--quiet',
      `--command=${sql}`,
    ]),
    { cwd: repoRoot, stdio: ['ignore', 'ignore', 'inherit'] },
  )
}

// Every Show has a Block (the form and the API ask for one, and the list's "from" price is read from it). One section of
// one seat's price is enough for a Show these tests only look at.
const blockFor = (id: string) =>
  `INSERT INTO show_block (show_id, position, name, row_count, seats_per_row, price)
     VALUES ('${id}', 0, 'Floor', 1, 1, 999);`

// The rate limit counts of earlier tests (and of earlier runs) are removed, so no test is refused for what another one
// sent. Only the limiter's own keys (low-level 9), in the store the API counts in.
export function resetRateLimits() {
  execFileSync(
    'docker',
    ['compose', 'exec', '-T', 'kept-store', 'sh', '-c'].concat([
      "redis-cli --scan --pattern 'ratelimit:*' | xargs -r redis-cli unlink",
    ]),
    { cwd: repoRoot, stdio: ['ignore', 'ignore', 'inherit'] },
  )
}

// A Show of the signed-in test Organizer (14-06), the soonest-first list's last like the others.
const ownShowId = 'e2e00000-0000-4000-8000-000000000005'
export const ownShow = { id: ownShowId, name: 'E2E Own Evening' }
// The made-up Organizer's Show, for what another Organizer may not see.
export const otherShowId = showId

export function removeOwnShow() {
  psql(`
    DELETE FROM show_block WHERE show_id = '${ownShowId}';
    DELETE FROM show WHERE id = '${ownShowId}';
  `)
}

export function insertOwnShow(organizerEmail: string) {
  removeOwnShow()
  psql(`
    INSERT INTO show (id, organizer_id, venue_id, name, performer, starts_at, booking_opens_at,
                      booking_closes_at, refund_deadline)
      VALUES ('${ownShowId}', (SELECT id FROM account WHERE email = '${organizerEmail}'),
              '${venueId}', '${ownShow.name}', 'E2E Performer', '2099-12-03T20:30:00Z',
              '2099-11-01T04:30:00Z', '2099-12-03T18:00:00Z', '2099-12-01T00:00:00Z');
    ${blockFor(ownShowId)}
  `)
}

// Children first: the Show points at the Venue and the Organizer.
export function removeTestShow() {
  removeOwnShow()
  psql(`
    DELETE FROM show_block WHERE show_id = '${showId}';
    DELETE FROM show WHERE id = '${showId}';
    DELETE FROM account WHERE id = '${organizerId}';
    DELETE FROM venue WHERE id = '${venueId}';
  `)
}

export function insertTestShow() {
  removeTestShow()
  psql(`
    INSERT INTO venue (id, name, city) VALUES ('${venueId}', 'E2E Arena', 'Testville');
    INSERT INTO account (id, email, name, role, status)
      VALUES ('${organizerId}', 'e2e-organizer@example.invalid', 'E2E Organizer', 'organizer', 'active');
    INSERT INTO show (id, organizer_id, venue_id, name, performer, starts_at, booking_opens_at,
                      booking_closes_at, refund_deadline)
      VALUES ('${showId}', '${organizerId}', '${venueId}', '${testShow.name}', '${testShow.performer}',
              '2099-12-05T20:30:00Z', '2099-11-01T04:30:00Z', '2099-12-05T18:00:00Z', '2099-12-01T00:00:00Z');
    ${blockFor(showId)}
  `)
}

// A test user's rows in our own tables, made by their first request and their application. Only for an account that
// owns nothing else.
export function removeAccount(email: string) {
  const id = `(SELECT id FROM account WHERE email = '${email}')`
  psql(`
    DELETE FROM organizer_profile WHERE account_id = ${id};
    DELETE FROM account WHERE email = '${email}';
  `)
}

// The Admin's decision, written straight in: the Admin's own pages are F4's.
export function decideProfile(email: string, status: 'approved' | 'rejected') {
  psql(`
    UPDATE organizer_profile SET status = '${status}'
    WHERE account_id = (SELECT id FROM account WHERE email = '${email}');
  `)
}

// A Show of the test Organizer whose texts try to be markup (coverage 06, item 12).
const scriptShowId = 'e2e00000-0000-4000-8000-000000000004'
export const scriptShow = {
  name: '<script>window.pwned=1</script>',
  performer: '<img src=x onerror=window.pwned=1>',
  description: '<script>alert(1)</script>',
}

export function removeScriptShow() {
  psql(`
    DELETE FROM show_block WHERE show_id = '${scriptShowId}';
    DELETE FROM show WHERE id = '${scriptShowId}';
  `)
}

export function insertScriptShow() {
  removeScriptShow()
  psql(`
    INSERT INTO show (id, organizer_id, venue_id, name, performer, description, starts_at,
                      booking_opens_at, booking_closes_at, refund_deadline)
      VALUES ('${scriptShowId}', '${organizerId}', '${venueId}', '${scriptShow.name}',
              '${scriptShow.performer}', '${scriptShow.description}', '2099-12-04T20:30:00Z',
              '2099-11-01T04:30:00Z', '2099-12-04T18:00:00Z', '2099-12-01T00:00:00Z');
    ${blockFor(scriptShowId)}
  `)
}

// A Show made through the app has Blocks and Seats, which point at it: children first. By name, as the app picks the ID.
export function removeShowsNamed(name: string) {
  const ids = `(SELECT id FROM show WHERE name = '${name.replaceAll("'", "''")}')`
  psql(`
    DELETE FROM show_seat WHERE show_id IN ${ids};
    DELETE FROM show_block WHERE show_id IN ${ids};
    DELETE FROM show WHERE id IN ${ids};
  `)
}

import { expect } from '@playwright/test'

// Clerk's development instance, not a mock (frontend design 10, E16): the test users are real users there, made through
// Clerk's Backend API. `+clerk_test` addresses make Clerk send no email, and their emailed code is always 424242.
const clerkApi = 'https://api.clerk.com/v1'

export const testCode = '424242'

function headers() {
  return {
    Authorization: `Bearer ${process.env.CLERK_SECRET_KEY}`,
    'Content-Type': 'application/json',
  }
}

async function findUsers(email: string): Promise<{ id: string }[]> {
  const found = await fetch(`${clerkApi}/users?email_address=${encodeURIComponent(email)}`, {
    headers: headers(),
  })
  expect(found.status, 'Clerk lists users by email').toBe(200)
  return (await found.json()) as { id: string }[]
}

// Made once; every later run finds it. A password, when given, is set again, so a changed setting still signs in.
export async function ensureUser(email: string, name: string, password?: string) {
  const [user] = await findUsers(email)
  const secret = password ? { password } : { skip_password_requirement: true }
  if (!user) {
    const made = await fetch(`${clerkApi}/users`, {
      method: 'POST',
      headers: headers(),
      body: JSON.stringify({ email_address: [email], first_name: name, ...secret }),
    })
    expect(made.status, `Clerk makes ${email}`).toBe(200)
  } else if (password) {
    const changed = await fetch(`${clerkApi}/users/${user.id}`, {
      method: 'PATCH',
      headers: headers(),
      body: JSON.stringify({ password }),
    })
    expect(changed.status, `Clerk sets the password of ${email}`).toBe(200)
  }
}

export async function deleteUser(email: string) {
  for (const user of await findUsers(email)) {
    const gone = await fetch(`${clerkApi}/users/${user.id}`, {
      method: 'DELETE',
      headers: headers(),
    })
    expect(gone.status, `Clerk deletes ${email}`).toBe(200)
  }
}

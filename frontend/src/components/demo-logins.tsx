import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import type { DemoLogin } from '@/env'
import { strings } from '@/strings'

// The demo logins beside the sign-in form (3.27): each is a normal account with normal rights. Plain text, so a visitor
// can select and copy it.
export function DemoLogins({ logins }: { logins: DemoLogin[] }) {
  return (
    <section aria-labelledby="demo-heading" className="w-full lg:w-96">
      <Card>
        <CardHeader>
          <CardTitle level={2} id="demo-heading">
            {strings.demoLogins.title}
          </CardTitle>
          <CardDescription>{strings.demoLogins.intro}</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex flex-col gap-lg">
            {logins.map((login) => (
              <div key={login.role}>
                <h3 className="type-label-lg">{strings.demoLogins.roles[login.role]}</h3>
                <dl className="type-body-sm">
                  <dt className="text-muted-foreground">{strings.demoLogins.email}</dt>
                  <dd className="break-all select-all">{login.email}</dd>
                  <dt className="text-muted-foreground">{strings.demoLogins.password}</dt>
                  <dd className="break-all select-all">{login.password}</dd>
                </dl>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </section>
  )
}

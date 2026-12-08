import { strings } from '@/strings'

type Section = {
  heading: string
  paragraphs?: string[]
  items?: { name: string; text: string }[]
}

// A page of rules or notice (privacy, terms): a title, an intro, sections, and how to reach us at the end. Written
// once, so the two pages look and read alike. The texts are in `strings.legal`.
export function LegalPage({
  title,
  intro,
  sections,
}: {
  title: string
  intro: string
  sections: Section[]
}) {
  return (
    <article className="mx-auto flex max-w-prose flex-col gap-xl">
      <header className="flex flex-col gap-md">
        <h1 className="type-headline-lg">{title}</h1>
        <p className="type-body-md text-muted-foreground">{intro}</p>
      </header>
      {sections.map((section) => (
        <section key={section.heading} className="flex flex-col gap-md">
          <h2 className="type-headline-md">{section.heading}</h2>
          {section.items && (
            <ul className="flex list-disc flex-col gap-sm pl-xl type-body-md">
              {section.items.map((item) => (
                <li key={item.name}>
                  <span className="type-label-lg">{item.name}</span>: {item.text}
                </li>
              ))}
            </ul>
          )}
          {section.paragraphs?.map((text) => (
            <p key={text} className="type-body-md">
              {text}
            </p>
          ))}
        </section>
      ))}
      <section className="flex flex-col gap-md">
        <h2 className="type-headline-md">{strings.legal.contact.heading}</h2>
        <p className="type-body-md">
          {strings.legal.contact.write}{' '}
          <a
            href={`mailto:${strings.contactEmail}`}
            className="text-primary underline underline-offset-4"
          >
            {strings.contactEmail}
          </a>
          .
        </p>
        <p className="type-body-md">{strings.legal.contact.removal}</p>
      </section>
    </article>
  )
}

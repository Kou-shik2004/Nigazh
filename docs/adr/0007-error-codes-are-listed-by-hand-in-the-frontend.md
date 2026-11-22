# The frontend lists the API's error codes by hand

Every API error has a `code` (`SERVICE_BUSY`, `RATE_LIMITED`, `SHOW_CHANGED`, ...) and the frontend shows its own text
for each, in the domain's words. The OpenAPI document types `code` as a plain `string` (`ErrorBody.code`), so the generated
client has no list of codes to read. The codes the app names live in one place, the `errorTexts` map in `strings.ts`; the
`ErrorCode` type is its keys. A mutation lists the codes its page shows in place (`handledCodes`) with that type, so a
typo does not compile. A code that is not in the map shows the API's own message, which the API writes for people.

## Considered Options

- **The API publishes the codes as an enum in the OpenAPI document**, so the client is generated with them and an
  unmapped code fails the type check by itself: each route would have to declare its own error codes, and every area's
  `ErrorCode` would have to be wired into the document. A large backend change for a text map; revisit if the list grows
  past what review can keep in step.
- **Show only the API's message, with no map**: the API's texts are written once and cannot know the page (a "Reload the
  page" or a "Choose something smaller" belongs to the frontend). It also ties every wording change to a backend deploy.
- **A test that compares the frontend list with the backend's enums**: the two live in different languages and builds; a
  check would need the backend's codes exported to a file. Not worth a second contract until a code is missed in practice.

## Consequences

A new backend code is not an error in the frontend: it shows the API's message until someone adds its text, which is the
safe way to fail. The cost is that the two lists can drift, and only review notices it. The list of the design
(the API design's table of one answer for each situation) is pinned by a unit test that names every code as a literal and checks each has
its own text. Codes owned by one route (a conflict, a missing thing) join the map with the page that handles them.

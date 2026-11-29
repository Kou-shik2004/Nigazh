import { strings } from '@/strings'

const { invalid } = strings.showForm

function isField(name: unknown): name is keyof typeof invalid {
  return typeof name === 'string' && Object.hasOwn(invalid, name)
}

// The page's words for a field the schema refuses. A rule over several fields brings its own message, which wins.
export const showResolverOptions = {
  error: (issue: { path?: PropertyKey[] }) => {
    const name = issue.path?.[0]
    return isField(name) ? invalid[name] : undefined
  },
}

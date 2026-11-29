import { useState } from 'react'

// A field whose value lives in the URL but is typed ahead of it. It shows what the person typed, and takes the URL's
// value only when the URL changed without them (Back, "Clear the filters"). `sent` records what the field itself put in
// the URL, so that change is not read as someone else's.
export function useUrlDraft(value: string) {
  const [draft, setDraft] = useState(value)
  const [seen, setSeen] = useState(value)
  const [sent, setSent] = useState(value)
  // Counts the changes made without the field, so what it still had waiting can be dropped.
  const [outside, setOutside] = useState(0)
  if (value !== seen) {
    setSeen(value)
    if (value !== sent) {
      setSent(value)
      setDraft(value)
      setOutside(outside + 1)
    }
  }
  return { draft, setDraft, sent: setSent, outside }
}

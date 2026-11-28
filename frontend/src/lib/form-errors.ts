import type { FieldValues, Path, UseFormReturn } from 'react-hook-form'

import { type ApiError, errorText } from '@/lib/errors'

// A refused form, shown where it belongs (frontend design 4, Forms; standard 11, F71 and F72): an error naming a field
// the form shows goes on that field, and the first of them takes the focus; every other one, and a refusal that names
// no field, is the form's general error, so no server message is lost.
export function showServerErrors<Values extends FieldValues>(
  form: UseFormReturn<Values>,
  error: ApiError,
): void {
  const shown = Object.keys(form.getValues())
  const onFields = error.errors.filter((item) => shown.includes(item.field))
  onFields.forEach((item, index) => {
    form.setError(item.field as Path<Values>, { message: item.error }, { shouldFocus: index === 0 })
  })
  const rest = error.errors
    .filter((item) => !shown.includes(item.field))
    .map((item) => `${item.field}: ${item.error}`)
  if (rest.length > 0) form.setError('root', { message: rest.join(' ') })
  else if (error.errors.length === 0) form.setError('root', { message: errorText(error) })
}

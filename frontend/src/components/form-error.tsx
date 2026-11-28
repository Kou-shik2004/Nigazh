// A form's general error: announced, and brought into view when it is off screen (F72).
export function FormError({ message }: { message: string | undefined }) {
  if (!message) return null
  return (
    <p
      role="alert"
      ref={(element) => element?.scrollIntoView({ block: 'nearest' })}
      className="type-body-md text-destructive"
    >
      {message}
    </p>
  )
}

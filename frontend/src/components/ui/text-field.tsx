import { cn } from 'cn'
import { useId } from 'react'

// DESIGN.md, field: a 44 px pill on `surface` with the `border-input` edge; a text area keeps the same look with softer
// corners. The error sits under the field, is tied to it for a screen reader and marks it invalid. The focus ring is the
// global `:focus-visible` rule.
const fieldClass =
  'w-full border border-border-input bg-surface px-4.5 type-body-md text-foreground transition-colors hover:border-foreground disabled:opacity-50 disabled:hover:border-border-input aria-invalid:border-destructive'

type FieldProps = { label: string; error?: string }

function useFieldProps(error: string | undefined) {
  const id = useId()
  return {
    id,
    'aria-invalid': error ? true : undefined,
    'aria-describedby': error ? `${id}-error` : undefined,
  }
}

function FieldFrame({
  id,
  label,
  error,
  children,
}: FieldProps & { id: string; children: React.ReactNode }) {
  return (
    <div data-slot="text-field" className="flex flex-col gap-xs">
      <label htmlFor={id} className="type-label-lg">
        {label}
      </label>
      {children}
      {error && (
        <p id={`${id}-error`} className="type-body-sm text-destructive">
          {error}
        </p>
      )}
    </div>
  )
}

function TextField({
  label,
  error,
  className,
  ...props
}: FieldProps & React.ComponentProps<'input'>) {
  const shared = useFieldProps(error)
  return (
    <FieldFrame id={shared.id} label={label} error={error}>
      <input {...props} {...shared} className={cn(fieldClass, 'h-11 rounded-full', className)} />
    </FieldFrame>
  )
}

function TextAreaField({
  label,
  error,
  className,
  ...props
}: FieldProps & React.ComponentProps<'textarea'>) {
  const shared = useFieldProps(error)
  return (
    <FieldFrame id={shared.id} label={label} error={error}>
      <textarea
        {...props}
        {...shared}
        className={cn(fieldClass, 'min-h-32 rounded-md py-md', className)}
      />
    </FieldFrame>
  )
}

// The browser's own list: it works with a keyboard, a screen reader and a phone's picker with no code of ours.
function SelectField({
  label,
  error,
  className,
  ...props
}: FieldProps & React.ComponentProps<'select'>) {
  const shared = useFieldProps(error)
  return (
    <FieldFrame id={shared.id} label={label} error={error}>
      <select {...props} {...shared} className={cn(fieldClass, 'h-11 rounded-full', className)} />
    </FieldFrame>
  )
}

export { SelectField, TextAreaField, TextField }

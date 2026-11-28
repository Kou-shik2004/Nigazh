import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { organizersReadProfileOptions } from '@/client/@tanstack/react-query.gen'
import { Button } from '@/components/ui/button'
import { errorText } from '@/lib/errors'
import { strings } from '@/strings'

import { ApplyForm } from './apply-form'

// A rejected application can be changed and sent again, starting from what was sent before.
export function Rejected() {
  const [again, setAgain] = useState(false)
  const profile = useQuery({ ...organizersReadProfileOptions(), staleTime: 30_000 })
  if (again && profile.data) return <ApplyForm profile={profile.data} />
  return (
    <div className="flex flex-col items-start gap-md">
      <p className="type-headline-sm">{strings.organizerApply.rejectedTitle}</p>
      <p className="type-body-md">{strings.organizerApply.rejectedText}</p>
      {profile.error && (
        <p role="alert" className="type-body-md text-destructive">
          {errorText(profile.error)}
        </p>
      )}
      <Button disabled={!profile.data} onClick={() => setAgain(true)}>
        {strings.organizerApply.applyAgain}
      </Button>
    </div>
  )
}

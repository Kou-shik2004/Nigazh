// Every text the person sees (frontend design 9, Copy).
export const strings = {
  appName: 'Rowlight',
  skipToMain: 'Skip to main content',
  // Help is in the same place on every page (WCAG 3.2.6, frontend design 8, E10).
  footerHelp: 'Questions or a problem? Write to',
  // A placeholder that cannot receive mail (Koushik, 22 Nov): the launch checklist, Site basics, asks for a real address.
  contactEmail: 'help@rowlight.invalid',
  // The loading screen while Clerk starts (frontend design 2): nothing is routed before it has answered.
  loading: 'Loading',
  // The name of each page in its tab title, `<Page> · <App name>` (frontend design 8, E11).
  pages: {
    home: 'Home',
    signIn: 'Sign in',
    error: 'Something went wrong',
    notFound: 'Page not found',
  },
  // The pages that say why a page cannot be shown (frontend design 7, E8; design 2, the full-page states). Plain words
  // that say what happened and what to do (frontend design 9, Copy).
  failures: {
    signIn: { title: 'Please sign in again', body: 'Your sign-in has ended.', action: 'Sign in' },
    suspended: {
      title: 'Your account is suspended',
      body: 'You cannot book or manage anything until it is lifted. If you think this is a mistake, write to',
    },
    forbidden: {
      title: "You don't have access to this page.",
      body: 'Your account is not allowed to open it.',
      action: 'Go to the home page',
    },
    notFound: {
      title: 'We could not find this page',
      body: 'The address may be wrong, or the page may have moved.',
      action: 'Go to the home page',
    },
    backSoon: {
      title: 'We will be back in a few minutes',
      body: 'Something on our side needs a moment. This page tries again by itself.',
    },
    signInUnavailable: {
      title: 'Sign-in is unavailable right now',
      body: 'We are trying again. You do not need to do anything.',
    },
    other: {
      title: 'Something went wrong on our side',
      offlineTitle: 'You seem to be offline',
      tryAgain: 'Try again',
    },
    // The request ID a person can quote when they write to us (frontend design 3, E3).
    requestId: {
      label: 'Request ID',
      copy: 'Copy request ID',
      copied: 'Copied',
      copyFailed: 'Could not copy. Select the ID instead.',
    },
  },
  // An error answer that is not in the API's shape (a proxy's page): no code to map, so one plain text (frontend design 3, E3).
  unexpectedResponse: 'Something went wrong. Please try again.',
  // The request never got an answer (offline, a dropped connection).
  networkError: 'We could not reach the server. Check your connection and try again.',
  // One text for each code of low-level 5 ("One situation, one answer"). Each says what to do, in the domain's words
  // (frontend design 9, Copy). The keys are also the type of a code the app may name (`ErrorCode`): a code that is not
  // here cannot be listed in a mutation's `handledCodes`. A code of one route joins with its page.
  errorTexts: {
    VALIDATION_FAILED: 'Some details are not valid. Check the marked fields and try again.',
    HOST_NOT_ALLOWED: 'This address is not allowed. Open the site from its usual address.',
    CAPTCHA_FAILED: 'The check was not passed. Try it again.',
    CAPTCHA_REQUIRED: 'Complete the check to go on.',
    UNAUTHORIZED: 'Please sign in again.',
    ACCOUNT_SUSPENDED: 'Your account is suspended.',
    FORBIDDEN: 'You may not do this.',
    NOT_FOUND: 'We could not find that.',
    METHOD_NOT_ALLOWED: 'This action is not available here.',
    PRECONDITION_REQUIRED: 'Reload the page and try again.',
    SHOW_CHANGED: 'Someone else changed this Show. Reload the page to see the latest version.',
    PAYLOAD_TOO_LARGE: 'That is too large to send. Choose something smaller.',
    RATE_LIMITED: 'Too many tries. Wait a moment and try again.',
    SERVICE_BUSY: 'We are very busy right now. Please try again in a moment.',
    SERVICE_UNAVAILABLE: 'We will be back in a few minutes.',
    BOOKING_PAUSED: 'Booking is paused for a moment. You can still browse Shows.',
    PAYMENTS_UNAVAILABLE: 'Payments are not available right now. Try again soon.',
    POSTERS_UNAVAILABLE: 'Poster upload is not available right now. Try again soon.',
    SIGN_IN_UNAVAILABLE: 'Sign-in is unavailable right now. We are trying again.',
    INTERNAL_SERVER_ERROR: 'Something went wrong on our side. Please try again.',
  },
}

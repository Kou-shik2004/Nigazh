// Every text the person sees (frontend design 9, Copy).
export const strings = {
  appName: 'Rowlight',
  skipToMain: 'Skip to main content',
  // Help is in the same place on every page (WCAG 3.2.6, frontend design 8, E10).
  footerHelp: 'Questions or a problem? Write to',
  // The name of the footer's two links to the privacy notice and the terms, for a screen reader's list of landmarks.
  footerNoticesLabel: 'Privacy and terms',
  // A placeholder that cannot receive mail (Koushik, 22 Nov): the launch checklist, Site basics, asks for a real address.
  contactEmail: 'help@rowlight.invalid',
  // What the app is, in one sentence: the sign-in page shows it, and `index.html` has the same words for link previews
  // (E11; a test keeps the two equal).
  site: {
    description:
      'Pick a Show, choose your Seats on a live seat map, pay, and get your tickets by email.',
  },
  // Under the sign-in form; the two links are the notice and the terms.
  signInNotices: { before: 'By continuing you accept the', between: 'and have read the' },
  // Under Buyer sign-up, and above Organizer sign-up.
  organizerSignUp: {
    ask: 'Do you want to sell tickets for your Shows?',
    link: 'Sign up as an Organizer',
    intro: 'Make your account, then tell us about your organization. The Admin decides.',
  },
  organizerApply: {
    intro: 'Tell us about your organization. You can create Shows once the Admin approves it.',
    fields: {
      organizationName: 'Organization name',
      phone: 'Phone',
      website: 'Website (optional)',
      about: 'About your organization',
    },
    invalid: {
      organizationName: 'Enter the name of your organization (up to 200 characters).',
      phone: 'Enter a phone number of 7 to 20 digits, such as +91 98765 43210.',
      website: 'Enter an address that starts with http:// or https://, or leave it empty.',
      about: 'Tell us about your organization (up to 2000 characters).',
    },
    send: 'Send application',
    pendingTitle: 'Your application is waiting for the Admin.',
    pendingText: 'We will tell you by email.',
    rejectedTitle: 'Your application was not accepted.',
    rejectedText: 'You can change your details and send them again.',
    applyAgain: 'Apply again',
    approvedTitle: 'Your application is approved.',
    approvedAction: 'Go to your Shows',
    admin: 'The Admin account cannot apply. Use another email to be an Organizer.',
  },
  // The header's controls for a signed-in person.
  header: { account: 'Account', signOut: 'Sign out', myTickets: 'My tickets', admin: 'Admin' },
  // The ready accounts a visitor can try the app with, beside sign-in (3.27).
  demoLogins: {
    title: 'Try the demo',
    intro: 'Sign in with one of these accounts. No sign-up needed.',
    roles: { buyer: 'Demo Buyer', organizer: 'Demo Organizer' },
    email: 'Email',
    password: 'Password',
  },
  // The loading screen while Clerk starts (frontend design 2): nothing is routed before it has answered.
  loading: 'Loading',
  // The name of each page in its tab title, `<Page> · <App name>` (frontend design 8, E11).
  pages: {
    shows: 'Shows',
    show: 'Show',
    signIn: 'Sign in',
    signUp: 'Sign up',
    account: 'Account',
    organizerSignUp: 'Organizer sign-up',
    organizerApply: 'Become an Organizer',
    organizerShows: 'Your Shows',
    organizerShow: 'Your Show',
    newShow: 'New Show',
    editShow: 'Edit Show',
    buyers: 'Buyer list',
    organizerProfiles: 'Organizer applications',
    adminAccounts: 'Accounts',
    privacy: 'Privacy notice',
    terms: 'Terms of use',
    error: 'Something went wrong',
    notFound: 'Page not found',
  },
  // The Show list: search, filters, pages (frontend design 2 and 4).
  showList: {
    search: 'Search Shows or performers',
    city: 'City',
    allCities: 'All cities',
    from: 'From',
    to: 'To',
    tooShort: 'Type 3 letters or more to search.',
    tooLong: 'Use 100 characters or fewer.',
    endsBeforeStart: 'The end date is before the start date.',
    emptyTitle: 'No Shows match',
    clear: 'Clear the filters',
    tooMany: (seconds: number) =>
      `Too many tries. Wait ${seconds} ${seconds === 1 ? 'second' : 'seconds'}.`,
    mayTry: 'You can try again now.',
    pageOf: (page: number, last: number, total: number) =>
      `Page ${page} of ${last}, ${total} Shows`,
  },
  // The Show page (frontend design 2, "The Show page's main action, by state").
  showPage: {
    posterOf: (name: string) => `Poster for ${name}`,
    when: 'Date and time',
    where: 'Venue',
    prices: 'Prices',
    block: 'Block',
    price: 'Price per Seat',
    cancelled: 'This Show is cancelled. Ticket holders get a full refund.',
    opens: (time: string) => `Booking opens ${time}`,
    queueOpens: (time: string) => `The queue opens ${time}`,
    timeLeft: 'Time left',
    joinQueue: 'Join the queue',
    pickSeats: 'Pick seats',
    closed: 'Booking closed',
    buyerOnly: 'Use a Buyer account to book',
  },
  // The queue page (frontend design 4 and 6).
  queue: {
    title: (name: string) => `Queue · ${name}`,
    heading: 'The queue',
    opensIn: 'Booking opens in',
    place: (place: string) => `You are number ${place}`,
    raffle: 'Everyone here before the opening gets a random place.',
    keepOpen: 'Keep this page open. If you are away for more than 2 minutes you lose your place.',
    paused: 'Booking is paused. You keep your place.',
    reconnecting: 'Live updates paused. Reconnecting…',
    yourTurn: 'It’s your turn',
    turnEnded: 'Your turn ended.',
    backInQueue: 'You are back in the queue.',
    ticketLimit: 'You already have as many Tickets for this Show as one account may buy.',
  },
  // The Organizer's live sales (frontend design 4).
  sales: {
    heading: 'Sales',
    block: 'Block',
    sold: 'Sold',
    left: 'Left',
    revenue: 'Revenue',
    none: 'No Seats sold yet',
    live: 'Live',
    paused: 'Live updates paused',
    failed: 'The sales could not be shown.',
    tryAgain: 'Try again',
  },
  // The seat map page (frontend design 5).
  seatMap: {
    title: (name: string) => `Seats · ${name}`,
    heading: 'Pick your Seats',
    back: 'Back to the Show',
    canvas: (name: string) => `Seat map of ${name}`,
    stage: 'Stage',
    legend: 'Legend',
    available: 'Available',
    taken: 'Taken',
    selected: 'Selected',
    soldOut: 'No Seats left',
    failed: 'The seat map could not be shown.',
    tryAgain: 'Try again',
    continue: 'Continue',
    zoomIn: 'Zoom in',
    zoomOut: 'Zoom out',
    fit: 'Show the whole map',
    seat: (block: string, row: string, number: number, price: string) =>
      `${block} · Row ${row} · Seat ${number} · ${price}`,
    yourSeats: 'Your Seats',
    paused: 'Live updates paused. Reconnecting…',
    focusSeat: (block: string, row: string, number: number, price: string, taken: boolean) =>
      `${block}, row ${row}, Seat ${number}, ${price}, ${taken ? 'taken' : 'available'}`,
    justTaken: (seat: string) => `Seat ${seat} was just taken.`,
    timeUp: 'Time is up. Your Seats were released.',
    admitted: 'Pick your Seats and continue within 5 minutes.',
    pickAgain: (count: number) =>
      `${count} of your Seats ${count === 1 ? 'was' : 'were'} just taken. Pick again.`,
    bookingPaused: 'Booking is paused for a moment. Try again shortly.',
    unpaidLimit: (minutes: number) =>
      `Your Seats for this Show were left unpaid too many times. Try again in ${minutes} ${minutes === 1 ? 'minute' : 'minutes'}.`,
    best: {
      heading: 'Best available',
      block: 'Block',
      count: 'Number of Seats',
      countInvalid: (limit: number) => `Choose from 1 to ${limit}`,
      submit: 'Find Seats',
    },
    selectedCount: (count: number) => `${count} ${count === 1 ? 'Seat' : 'Seats'} selected.`,
    noneSelected: 'Tap a Seat on the map to choose it.',
    remove: (seat: string) => `Remove ${seat}`,
    limit: (count: number) => `You can pick up to ${count} ${count === 1 ? 'Seat' : 'Seats'}`,
  },
  // "My tickets" and the Booking page (frontend design 4).
  bookings: {
    myTickets: 'My tickets',
    booking: 'Booking',
    periods: 'Which Shows',
    period: { upcoming: 'Upcoming', past: 'Past' },
    none: 'No tickets yet.',
    findShow: 'Find a Show',
    loadMore: 'Load more',
    summary: (code: string, count: number) =>
      `${code} · ${count} ${count === 1 ? 'Ticket' : 'Tickets'}`,
    status: { cancelled: 'Cancelled', refunded: 'Refunded' },
    refund: { pending: 'Your refund is on its way.', refunded: 'Your money was refunded.' },
    lastRefundDay: (when: string) => `Last day for a refund: ${when}`,
    code: (code: string) => `Booking ${code}`,
    ticket: (block: string, row: string, seat: number) => `${block} · Row ${row} · Seat ${seat}`,
    download: 'Download PDF',
    downloadOf: (name: string) => `Download PDF of Ticket ${name}`,
    cancel: {
      trigger: 'Cancel Booking',
      title: 'Cancel this Booking?',
      feeKept: (amount: string) => `${amount} comes back; the booking fee is kept.`,
      all: (amount: string) => `${amount} comes back.`,
      noRefund: 'No refund after the deadline.',
      confirm: 'Yes, cancel it',
      keep: 'Keep Booking',
    },
    refundRequest: {
      trigger: 'Ask for a refund',
      title: 'Ask for a refund?',
      consequence:
        'The ticket prices come back to you and the booking fee is kept. Your Tickets stop working when the money is sent.',
      confirm: 'Ask for the refund',
      keep: 'Keep Booking',
    },
  },
  // The confirming page (frontend design 4).
  payment: {
    title: 'Payment',
    confirming: 'Confirming your payment…',
    failed: 'No booking was made',
    notThrough: 'Your payment did not go through.',
    notBooked: 'We could not finish your booking. Your money will return by itself.',
  },
  // The checkout page (frontend design 6).
  checkout: {
    title: 'Checkout',
    heading: 'Checkout',
    summary: 'Your Seats',
    seat: (block: string, row: string, number: number) => `${block} · Row ${row} · Seat ${number}`,
    total: 'Total',
    includes: 'includes fees and taxes',
    timeLeft: (clock: string) => `Time left ${clock}`,
    oneMinute: 'One minute left.',
    timeUp: 'Time is up.',
    pay: 'Pay',
    leave: {
      title: 'Leave and release your Seats?',
      consequence: 'Other people will be able to book them.',
      confirm: 'Leave',
      stay: 'Stay here',
    },
  },
  // The Organizer's own Shows: the table, one Show's overview and cancelling it (frontend design 2 and 4).
  organizerShows: {
    show: 'Show',
    when: 'Date and time',
    status: 'Status',
    statuses: { published: 'On sale', cancelled: 'Cancelled' },
    emptyTitle: 'No Shows yet',
    create: 'Create your first Show',
    venue: 'Venue',
    bookingOpens: 'Booking opens',
    bookingCloses: 'Booking closes',
    refundDeadline: 'Refund deadline',
    ticketLimit: 'Tickets per Booking',
    queue: 'Queue',
    queueOn: 'On',
    queueOff: 'Off',
    blocks: 'Blocks',
    block: 'Block',
    seats: 'Seats',
    price: 'Price per Seat',
    edit: 'Edit',
    buyers: 'Buyer list',
    cancelled: 'This Show is cancelled.',
    cancel: 'Cancel this Show',
    cancelTitle: 'Cancel this Show?',
    cancelConsequence:
      'Booking stops, every ticket holder gets a full refund, and this cannot be undone.',
    cancelConfirm: 'Yes, cancel the Show',
    keep: 'Keep the Show',
  },
  // The Show form (frontend design 4, Forms): create, and later edit.
  showForm: {
    details: 'The Show',
    times: 'Date and time, India time',
    booking: 'Booking',
    venue: 'Venue',
    chooseVenue: 'Choose a Venue',
    name: 'Show name',
    performer: 'Performer',
    description: 'Description (optional)',
    startsAt: 'Show starts',
    bookingOpensAt: 'Booking opens',
    bookingClosesAt: 'Booking closes (optional)',
    closesHint: 'Left empty, booking closes when the Show starts.',
    refundDeadline: 'Refund deadline',
    ticketLimit: 'Tickets per Booking',
    queueEnabled: 'Use a queue when booking opens',
    blocks: 'Blocks',
    block: 'Block',
    blockName: 'Block name',
    rowCount: 'Rows',
    seatsPerRow: 'Seats per row',
    price: 'Price per Seat (₹)',
    addBlock: 'Add a Block',
    remove: 'Remove',
    moveUp: 'Move up',
    moveDown: 'Move down',
    // A button's name for a screen reader: its own words first, then which Block (WCAG 2.5.3).
    ofBlock: (action: string, position: number) => `${action} Block ${position}`,
    seatTotal: 'Seats in total:',
    seatCap: 'of at most 15,000',
    preview: 'Preview of the Blocks',
    stage: 'Stage',
    create: 'Create the Show',
    save: 'Save the changes',
    fixed: 'Fixed once booking opens',
    cancelled: 'This Show is cancelled, so it cannot be edited.',
    back: 'Back to the Show',
    changedTitle: 'This Show changed',
    changedText:
      'Someone else saved it. Reload it to see the latest version; what you typed is replaced.',
    reload: 'Reload',
    keepTyping: 'Keep editing',
    invalid: {
      venueId: 'Choose a Venue.',
      name: 'Enter a name of at most 200 characters.',
      performer: 'Enter a performer of at most 200 characters.',
      description: 'At most 5,000 characters.',
      startsAt: 'Enter a date and time.',
      bookingOpensAt: 'Enter a date and time.',
      bookingClosesAt: 'Enter a date and time.',
      refundDeadline: 'Enter a date and time.',
      ticketLimit: 'Enter a number from 1 to 20.',
      queueEnabled: 'Choose on or off.',
      blocks: 'Add from 1 to 20 Blocks.',
      blockName: 'Enter a name of at most 100 characters.',
      rowCount: 'From 1 to 26 rows.',
      seatsPerRow: 'From 1 to 200 Seats.',
      price: 'A price above 0 and at most 5,00,000, with at most 2 decimals.',
      opensAfterCloses: 'Booking must open before it closes.',
      afterStart: 'This cannot be after the Show starts.',
      onlyLater: 'The Show can only move later.',
      tooManySeats: 'A Show holds at most 15,000 Seats.',
    },
  },
  // The Poster upload on the overview and the edit page (frontend design 4; 3.18).
  poster: {
    heading: 'Poster',
    choose: 'New Poster (JPEG, PNG or WebP, at most 5 MB)',
    chosen: 'The picture you chose',
    upload: 'Upload this Poster',
    progress: 'Uploading the Poster',
    done: 'The new Poster is saved. Buyers see it within a minute.',
    wrongType: 'Choose a JPEG, PNG or WebP picture.',
    tooLarge: 'This file is too large. The limit is 5 MB.',
    unavailable: 'Posters cannot be uploaded right now. Try again later.',
    crashed: 'The Poster part could not be shown.',
    cancelled: 'A cancelled Show keeps its Poster.',
  },
  // The Buyer list of one Show (frontend design 4, Long lists).
  buyers: {
    name: 'Name',
    email: 'Email',
    code: 'Booking code',
    seats: 'Seats',
    erased: 'Account deleted',
    empty: 'No Bookings yet',
    next: 'Next page',
    first: 'First page',
    download: 'Download CSV',
  },
  // The Admin's pages (frontend design 2 and 4).
  admin: {
    nav: 'Admin pages',
    pageOf: (page: number, last: number, total: number) =>
      `Page ${page} of ${last}, ${total} in all`,
    profiles: {
      link: 'Applications',
      tabs: 'Applications by status',
      statuses: { pending: 'Pending', approved: 'Approved', rejected: 'Rejected' },
      organization: 'Organization',
      contact: 'Contact',
      applied: 'Applied',
      decision: 'Decision',
      empty: {
        pending: 'Nothing waiting',
        approved: 'No approved applications',
        rejected: 'No rejected applications',
      },
      approve: 'Approve',
      reject: 'Reject',
      rejectTitle: 'Reject this application?',
      rejectConsequence: 'They are told by email and cannot create Shows unless they apply again.',
      rejectConfirm: 'Yes, reject',
      keep: 'Go back',
    },
    accounts: {
      link: 'Accounts',
      search: 'Search by email',
      account: 'Account',
      role: 'Role',
      status: 'Status',
      joined: 'Joined',
      action: 'Action',
      roles: { buyer: 'Buyer', organizer: 'Organizer', admin: 'Admin' },
      statuses: { active: 'Active', suspended: 'Suspended', deleted: 'Deleted' },
      erased: 'Account deleted',
      empty: 'No accounts match',
      suspend: 'Suspend',
      suspendTitle: 'Suspend this account?',
      suspendConsequence: 'Everything they try is refused until you lift the suspension.',
      suspendConfirm: 'Yes, suspend',
      keep: 'Go back',
      lift: 'Lift suspension',
    },
  },
  // Asked when a half-filled form is about to be left (frontend design 4, Forms).
  leaveForm: {
    title: 'Leave this form?',
    consequence: 'What you typed will be lost.',
    confirm: 'Leave',
    stay: 'Stay here',
  },
  showGone: { title: 'This Show no longer exists', action: 'See all Shows' },
  pagination: { label: 'Pages', previous: 'Previous page', next: 'Next page' },
  // The privacy notice and the terms (frontend design 8, E11): plain words that say what this app really does. Every
  // `Name: text` item is shown as it is written here.
  legal: {
    contact: { heading: 'Contact', text: 'Questions, or a request about your data? Write to' },
    privacy: {
      intro: 'This notice says what Rowlight keeps about you, why, and who helps us do it.',
      sections: [
        {
          heading: 'What we collect and why',
          items: [
            {
              name: 'Name and email',
              text: 'to sign you in, to send your tickets and to write to you about your Bookings.',
            },
            {
              name: 'Bookings and Tickets',
              text: 'to hold your Seats, give you your tickets and pay your refunds.',
            },
            {
              name: 'Payment references',
              text: 'the ID and the status of a payment, to match it to your Booking and to refund it. Your card details go to Razorpay. We never see or store them.',
            },
            {
              name: 'Organizer details',
              text: 'what you send when you apply to be an Organizer, so the Admin can decide on it.',
            },
            {
              name: 'Who booked a Show',
              text: 'the Organizer of a Show sees the name, email, Seats and Booking code of each person who booked it.',
            },
            {
              name: 'Device ID and IP address',
              text: 'to stop bots and to keep the queue fair.',
            },
            {
              name: 'Crash reports',
              text: 'the error, the address of the page and the type of browser, so we can fix bugs. We do not add your name or email.',
            },
          ],
        },
        {
          heading: 'Who handles your data',
          items: [
            { name: 'Clerk', text: 'sign-in and your account.' },
            { name: 'Razorpay', text: 'payments.' },
            { name: 'Brevo', text: 'the emails we send you.' },
            { name: 'Sentry', text: 'crash reports.' },
            { name: 'Grafana', text: 'how fast and how well the site works.' },
            { name: 'Cloudflare Turnstile', text: 'the check that tells people from bots.' },
            {
              name: 'Amazon Web Services (AWS)',
              text: 'where the site runs and where its data is kept.',
            },
          ],
        },
        {
          heading: 'Cookies and browser storage',
          items: [
            { name: 'Clerk sign-in cookies', text: 'keep you signed in, for up to 7 days.' },
            {
              name: '__Host-device',
              text: 'our own cookie with a random device ID, for the limits that stop bots.',
            },
            {
              name: 'Session ID in your browser tab',
              text: 'Grafana keeps a random ID in session storage, with no account or email in it. It ends when you close the tab.',
            },
          ],
          paragraphs: [
            'These are all needed for the site to work. We use no advertising or tracking cookies, so there is no cookie banner.',
          ],
        },
        {
          heading: 'Withdrawing your consent',
          paragraphs: [
            'To withdraw your consent, delete your account: open the Account page and choose Delete account. Within a day we erase your name, email and sign-in ID. Bookings, Tickets and payment records stay, without your name.',
          ],
        },
        {
          heading: 'Your other rights',
          paragraphs: [
            'You can ask to see the data we hold about you, to correct it or to erase it. Write to the email below. If we do not solve it, you can complain to the Data Protection Board of India.',
          ],
        },
      ],
    },
    terms: {
      intro: 'These are the rules for using Rowlight.',
      sections: [
        {
          heading: 'What Rowlight is',
          paragraphs: [
            'Rowlight is a demonstration site made as a portfolio project. Its Shows are examples, and payments run in test mode: no real money is taken and no ticket is for a real event.',
            'The site is provided as it is, with no promise that it is always available.',
          ],
        },
        {
          heading: 'Your account',
          paragraphs: [
            'You sign in with an email and password or with Google. Keep your sign-in to yourself, and use one account for one person. We can suspend an account that breaks these terms.',
          ],
        },
        {
          heading: 'Booking and paying',
          paragraphs: [
            'Seats are held for you for a short time while you pay. When the time runs out, they go back on sale. A Booking is made when your payment is confirmed, and your tickets are sent to your email.',
          ],
        },
        {
          heading: 'Cancelling and refunds',
          paragraphs: [
            "If a Show is cancelled, you get a full refund. If its date or time changes, you can ask for a refund for a limited time. You can cancel a whole Booking before the Organizer's refund deadline.",
          ],
        },
        {
          heading: 'Fair use',
          paragraphs: [
            'Do not use bots or scripts to book Seats, and do not try to get around the queue or the limits.',
          ],
        },
        {
          heading: 'Organizers',
          paragraphs: [
            'An Organizer is responsible for the details of their Shows. The Admin can cancel any Show.',
          ],
        },
      ],
    },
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
    UNAUTHORIZED: 'Please sign in again.',
    ACCOUNT_SUSPENDED: 'Your account is suspended.',
    FORBIDDEN: 'You may not do this.',
    NOT_FOUND: 'We could not find that.',
    METHOD_NOT_ALLOWED: 'This action is not available here.',
    PRECONDITION_REQUIRED: 'Reload the page and try again.',
    SEAT_TAKEN: 'Some of your Seats were just taken.',
    NO_SEATS_TOGETHER: 'No row has that many Seats side by side. Try fewer, or another Block.',
    BLOCK_NOT_FOUND: 'That Block is no longer part of this Show. Reload the page.',
    TICKET_LIMIT_EXCEEDED: 'This is more than the ticket limit for this Show.',
    UNPAID_LIMIT_REACHED:
      'Your Seats for this Show were left unpaid too many times. Try again later.',
    REQUEST_IN_PROGRESS: 'Your payment is already being started. Wait a moment.',
    BOOKING_NOT_CANCELLABLE:
      'This Booking is already cancelled or refunded, or its refund has started.',
    REFUND_NOT_AVAILABLE: 'A refund cannot be asked for now, or it was already asked for.',
    PAYMENT_SETTLING: 'Your payment is still being completed. Try again in a few minutes.',
    TICKET_NOT_VALID: 'This ticket is no longer valid.',
    SHOW_CHANGED: 'Someone else changed this Show. Reload the page to see the latest version.',
    PAYLOAD_TOO_LARGE: 'That is too large to send. Choose something smaller.',
    RATE_LIMITED: 'Too many tries. Wait a moment and try again.',
    SERVICE_BUSY: 'We are very busy right now. Please try again in a moment.',
    SERVICE_UNAVAILABLE: 'We will be back in a few minutes.',
    BOOKING_PAUSED: 'Booking is paused for a moment. You can still browse Shows.',
    PAYMENTS_UNAVAILABLE: 'Payments are unavailable, try again.',
    SHOW_NOT_FOUND: 'This Show no longer exists.',
    SHOW_ALREADY_CANCELLED: 'This Show is already cancelled.',
    SHOW_CANCELLED: 'This Show has been cancelled.',
    CAPTCHA_FAILED: 'The check did not pass. Try again.',
    CAPTCHA_REQUIRED: 'One quick check before you go on',
    QUEUE_NOT_ENABLED: 'This Show has no queue.',
    QUEUE_NOT_OPEN: 'The queue is not open yet.',
    QUEUE_PASS_REQUIRED: 'This Show uses a queue. Join it to book.',
    BOOKING_CLOSED: 'Booking for this Show is closed.',
    DEVICE_LIMIT_REACHED: 'Too many accounts joined this queue from this device.',
    POSTERS_UNAVAILABLE: 'Poster upload is not available right now. Try again soon.',
    SIGN_IN_UNAVAILABLE: 'Sign-in is unavailable right now. We are trying again.',
    INTERNAL_SERVER_ERROR: 'Something went wrong on our side. Please try again.',
    ORGANIZER_PROFILE_NOT_FOUND: 'This application no longer exists.',
    ORGANIZER_PROFILE_ALREADY_DECIDED: 'This application was already decided.',
    ACCOUNT_NOT_FOUND: 'This account no longer exists.',
    ACCOUNT_ALREADY_SUSPENDED: 'This account is already suspended.',
    ACCOUNT_NOT_SUSPENDED: 'This account is not suspended.',
    ADMIN_NOT_SUSPENDABLE: 'The Admin account cannot be suspended.',
    ACCOUNT_HAS_PAYMENTS:
      'This account has bought tickets, so it stays a Buyer account. Sign up with another email to be an Organizer.',
  },
}

import { strings } from '@/strings'

// Clerk's own forms and account page, dressed with our tokens. They are CSS variables, so the forms follow the theme
// by themselves.
export const clerkAppearance = {
  variables: {
    colorPrimary: 'var(--color-primary)',
    colorPrimaryForeground: 'var(--color-primary-foreground)',
    colorBackground: 'var(--color-surface)',
    colorForeground: 'var(--color-foreground)',
    colorMutedForeground: 'var(--color-muted-foreground)',
    colorMuted: 'var(--color-surface-raised)',
    colorNeutral: 'var(--color-foreground)',
    colorInput: 'var(--color-background)',
    colorInputForeground: 'var(--color-foreground)',
    colorBorder: 'var(--color-foreground)',
    colorDanger: 'var(--color-destructive)',
    borderRadius: '0.75rem',
    fontFamily: 'var(--font-body-md), var(--fallback-text)',
  },
  elements: {
    formButtonPrimary: { borderRadius: '9999px', minHeight: '2.75rem' },
    formFieldInput: { borderRadius: '9999px', minHeight: '2.75rem' },
    socialButtonsBlockButton: {
      borderRadius: '9999px',
      minHeight: '2.75rem',
      border: '1px solid var(--color-border-input)',
    },
    // Koushik, 30 Nov: the list of signed-in devices is not needed on the account page.
    profileSection__activeDevices: { display: 'none' },
  },
}

// Clerk's dashboard names the app "BMS" (`.notes/wizard-clerk-name.sh`); the forms say the app's name either way.
const toContinue = { subtitle: `to continue to ${strings.appName}` }

export const clerkLocalization = {
  signIn: {
    start: { title: `Sign in to ${strings.appName}` },
    password: toContinue,
    emailCode: toContinue,
    emailLink: toContinue,
    alternativePhoneCodeProvider: toContinue,
  },
  signUp: {
    start: { title: `Create your ${strings.appName} account` },
    emailCode: toContinue,
    emailLink: toContinue,
  },
}

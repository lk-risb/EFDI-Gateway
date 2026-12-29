// Why the sign-in page is being shown. The reason for an ended session is kept in sessionStorage: the redirect to /login reloads the console.
export const ENDED_KEY = 'efdi-signin-ended'
const ENDED = ['Session expired. Sign in again.', 'Single sign-on ended this session']
const CODES: Record<string, string> = {
  oidc: 'The sign-in was not completed. Try again.',
  disabled: 'This account is disabled. Ask an administrator.',
  provider: 'The sign-in server cannot be reached or single sign-on is not set up. Use a password, or ask an administrator.',
}

/** The sentence for a refused /auth/refresh that ended a session; null for a first visit or a signed-out one. */
export function endedMessage(detail: unknown): string | null {
  if (typeof detail !== 'string' || !ENDED.includes(detail)) return null
  return detail.endsWith('.') ? detail : `${detail}. Sign in again.`
}

/** ?error= from single sign-on. The text in the address is never shown. */
export const codeMessage = (code: string | null): string => (code === null ? '' : Object.prototype.hasOwnProperty.call(CODES, code) ? CODES[code] : 'Sign-in failed. Try again.')

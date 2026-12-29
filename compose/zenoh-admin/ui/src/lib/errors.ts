// Only known raw texts are replaced. A sentence the server wrote for the operator (a 4xx detail) passes unchanged.
const RAW: [RegExp, string][] = [
  [/urlopen error|Errno \d|Host control agent unavailable/i, 'The host control agent does not answer. Check that it runs on the gateway, then try again.'],
  [/Unexpected token|not valid JSON|Unexpected end of JSON|Internal Server Error|^Bad Gateway$|^Gateway Time-?out$|^Service Unavailable$|HTTP 5\d\d/i,
    'The server did not answer correctly. Wait a minute, then try again.'],
  [/Failed to fetch|NetworkError|^Load failed$/i, 'Cannot reach the server. Check your connection, then try again.'],
]

export function plainError(raw: string): string {
  const text = raw.trim()
  if (!text) return 'The action failed. Reload the page, then try again.'
  return RAW.find(([pattern]) => pattern.test(text))?.[1] ?? text
}

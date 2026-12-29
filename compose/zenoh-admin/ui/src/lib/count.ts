/** "1 user", "2 users". The label is given in the plural. */
export function countText(n: number, plural: string): string {
  if (n !== 1) return `${n} ${plural}`
  return `1 ${plural.replace(/ies$/, 'y').replace(/([^s])s$/, '$1')}`
}

function luminance(hex: string): number | null {
  const m = /^#([0-9a-f]{6}|[0-9a-f]{3})$/i.exec(hex.trim())
  if (!m) return null
  const full = m[1].length === 3 ? [...m[1]].map(c => c + c).join('') : m[1]
  const [r, g, b] = [0, 2, 4].map(i => {
    const v = parseInt(full.slice(i, i + 2), 16) / 255
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

export function contrast(a: string, b: string): number | null {
  const x = luminance(a), y = luminance(b)
  return x === null || y === null ? null : (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05)
}

/** For the brand colour: button text sits on it, and links on the light page use it. null = readable. */
export function readabilityWarning(fill: string, text: string): string | null {
  const onButton = contrast(fill, text), onPage = contrast(fill, '#ffffff')
  if (onButton !== null && onButton < 4.5) return `Button text on this colour is hard to read (${onButton.toFixed(1)}:1, needs 4.5:1). Choose a darker colour or another text colour.`
  if (onPage !== null && onPage < 4.5) return `Links in this colour are hard to read on a light page (${onPage.toFixed(1)}:1, needs 4.5:1). Choose a darker colour.`
  return null
}

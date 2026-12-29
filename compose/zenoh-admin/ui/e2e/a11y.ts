import type { Page } from '@playwright/test'

/** Text nodes below 4.5:1 against what is painted behind them. Disabled controls are exempt (WCAG 1.4.3). */
export function lowContrast(page: Page) {
  return page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 1
    const ctx = canvas.getContext('2d', { willReadFrequently: true })!
    const rgba = (css: string) => {
      ctx.clearRect(0, 0, 1, 1)
      ctx.fillStyle = css
      ctx.fillRect(0, 0, 1, 1)
      const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data
      return [r, g, b, a / 255] as const
    }
    const lum = (c: readonly number[]) => {
      const [r, g, b] = c.slice(0, 3).map(v => (v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4))
      return 0.2126 * r + 0.7152 * g + 0.0722 * b
    }
    const over = (top: readonly number[], under: readonly number[]) => [0, 1, 2].map(i => top[i] * top[3] + under[i] * (1 - top[3]))
    const background = (el: Element | null) => {
      const layers: (readonly number[])[] = []
      for (; el; el = el.parentElement) layers.push(rgba(getComputedStyle(el).backgroundColor))
      return layers.reverse().reduce<number[]>((under, layer) => over(layer, under), [255, 255, 255])
    }
    const bad: string[] = []
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const el = node.parentElement!
      if (!node.textContent!.trim() || el.closest(':disabled, option, svg, .sr-only, [inert], [aria-hidden="true"]') || !el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue
      const bg = background(el)
      const fg = over(rgba(getComputedStyle(el).color), bg)
      const [a, b] = [lum(fg), lum(bg)]
      const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)
      if (ratio < 4.5) bad.push(`${ratio.toFixed(2)} "${node.textContent!.trim().slice(0, 40)}" ${el.className}`)
    }
    return bad
  })
}

/** Visible controls lower or narrower than 24 px. A link inside a sentence is exempt. */
export function smallTargets(page: Page) {
  return page.evaluate(() => [...document.querySelectorAll<HTMLElement>('button, select, summary, input:not([type=hidden]):not([type=range])')].flatMap(el => {
    const target = el.matches('input[type=checkbox], input[type=radio]') ? el.closest('label') ?? el : el
    if (!el.checkVisibility() || el.closest('.sr-only, [inert]')) return []
    const box = target.getBoundingClientRect()
    return box.height < 23.5 || box.width < 23.5 ? [`${Math.round(box.width)}x${Math.round(box.height)} ${el.outerHTML.slice(0, 120)}`] : []
  }))
}

export const sidewaysScroll = (page: Page) => page.evaluate(() => {
  const main = document.querySelector('main')!
  return Math.max(main.scrollWidth - main.clientWidth, document.documentElement.scrollWidth - window.innerWidth)
})

export const setTheme = (page: Page, theme: 'light' | 'dark') =>
  page.addInitScript(t => localStorage.setItem('zenoh-admin-theme', JSON.stringify({ state: { theme: t }, version: 0 })), theme)

/** Controls a screen reader cannot name: no label, aria name, text or title. A placeholder is not a name (it goes on typing). */
export const unnamed = (page: Page) => page.locator(['main', 'dialog[open]'].flatMap(root => ['input:not([type=hidden])', 'select', 'textarea', 'button'].map(c => `${root} ${c}`)).join(', ')).evaluateAll(els => els.flatMap(el => {
  const c = el as HTMLInputElement
  const named = c.labels?.length || c.getAttribute('aria-label') || c.getAttribute('aria-labelledby') || c.title || (c.tagName === 'BUTTON' && c.textContent!.trim())
  return named || !c.checkVisibility() ? [] : [c.outerHTML.slice(0, 120)]
}))

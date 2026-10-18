import { useEffect, useState } from 'react'

const NAMES = ['series-1', 'series-2', 'series-3', 'diverge-pos', 'diverge-neg',
  'grid', 'axis', 'text-muted', 'text-secondary', 'surface-1'] as const

export type Tokens = Record<(typeof NAMES)[number], string>

const read = (): Tokens => {
  const css = getComputedStyle(document.documentElement)
  return Object.fromEntries(NAMES.map((n) => [n, css.getPropertyValue(`--${n}`).trim()])) as Tokens
}

/** Кольори беремо з CSS-токенів, щоб графіки й верстка не розʼїхались у темній темі. */
export function useTokens(): Tokens {
  const [tokens, setTokens] = useState(read)
  useEffect(() => {
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    const update = () => setTokens(read())
    mq.addEventListener('change', update)
    return () => mq.removeEventListener('change', update)
  }, [])
  return tokens
}

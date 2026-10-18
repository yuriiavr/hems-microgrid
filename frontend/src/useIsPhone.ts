import { useEffect, useState } from 'react'

const QUERY = '(max-width: 720px)'

/** Телефон отримує власний каркас: нижня панель замість бічної і вертикальна
    схема потоків. Це той самий застосунок, а не друга збірка. */
export function useIsPhone(): boolean {
  const [phone, setPhone] = useState(() => window.matchMedia(QUERY).matches)
  useEffect(() => {
    const mq = window.matchMedia(QUERY)
    const update = () => setPhone(mq.matches)
    mq.addEventListener('change', update)
    return () => mq.removeEventListener('change', update)
  }, [])
  return phone
}

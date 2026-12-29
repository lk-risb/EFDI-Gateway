// What one fetched thing is doing. Data and its time survive a failed refresh, so a page can say "not updated since".
export interface Load<T> { data: T | null; error: string | null; updatedAt: number | null }
export type Phase = 'loading' | 'error' | 'empty' | 'data' | 'stale'

export const initialLoad = <T>(): Load<T> => ({ data: null, error: null, updatedAt: null })
export const loaded = <T>(data: T, now: number): Load<T> => ({ data, error: null, updatedAt: now })
export const failed = <T>(prev: Load<T>, error: string): Load<T> => ({ ...prev, error })

export function phase<T>({ data, error, updatedAt }: Load<T>, isEmpty?: (d: T) => boolean): Phase {
  if (updatedAt === null) return error === null ? 'loading' : 'error'
  if (error !== null) return 'stale'
  return isEmpty?.(data as T) ? 'empty' : 'data'
}

export const newlyFailed = <T>(prev: Load<T>, next: Load<T>): boolean => prev.error === null && next.error !== null

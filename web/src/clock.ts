import { useSyncExternalStore } from 'react'

/** The playback position, shared without re-rendering everything that holds it.
 *  Components that show the playhead subscribe with useClock(); the heavy timeline doesn't. */
export interface Clock { get: () => number; set: (t: number) => void; subscribe: (f: () => void) => () => void }

export function createClock(): Clock {
  let t = 0
  const subs = new Set<() => void>()
  return {
    get: () => t,
    set: v => { if (v !== t) { t = v; subs.forEach(f => f()) } },
    subscribe: f => { subs.add(f); return () => { subs.delete(f) } },
  }
}

export function useClock(c: Clock): number {
  return useSyncExternalStore(c.subscribe, c.get)
}

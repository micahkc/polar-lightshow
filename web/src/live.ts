import { useEffect, useRef, useState } from 'react'
import type { PlayerStatus } from './api'

/** Live player status + the frame currently being sent to the lights. */
export function useLive(withFrames = true) {
  const [status, setStatus] = useState<PlayerStatus | null>(null)
  const [frame, setFrame] = useState<Uint8Array | null>(null)
  const [connected, setConnected] = useState(false)
  const wsRef = useRef<WebSocket | null>(null)

  useEffect(() => {
    let closed = false
    let retry: number | undefined
    const connect = () => {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      const ws = new WebSocket(`${proto}://${location.host}/ws`)
      ws.binaryType = 'arraybuffer'
      wsRef.current = ws
      ws.onopen = () => setConnected(true)
      ws.onmessage = ev => {
        if (typeof ev.data === 'string') setStatus(JSON.parse(ev.data))
        else if (withFrames) setFrame(new Uint8Array(ev.data))
      }
      ws.onclose = () => {
        setConnected(false)
        if (!closed) retry = window.setTimeout(connect, 1500)
      }
    }
    connect()
    return () => { closed = true; clearTimeout(retry); wsRef.current?.close() }
  }, [withFrames])

  return { status, frame, connected }
}

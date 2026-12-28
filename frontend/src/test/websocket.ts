import { vi } from 'vitest'

export class FakeWebSocket {
  static all: FakeWebSocket[] = []
  onopen: (() => void) | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  onerror: (() => void) | null = null
  onclose: ((event: { code: number }) => void) | null = null
  closed = false
  url: string
  constructor(url: string) {
    this.url = url
    FakeWebSocket.all.push(this)
  }
  close() {
    this.closed = true
    this.onclose?.({ code: 1000 })
  }
  open() { this.onopen?.() }
  send(message: unknown) { this.onmessage?.({ data: JSON.stringify(message) }) }
  /** The connection breaks off. */
  drop() { this.onclose?.({ code: 1006 }) }
}

export function mockWebSocket() {
  FakeWebSocket.all = []
  vi.stubGlobal('WebSocket', FakeWebSocket)
  return FakeWebSocket.all
}

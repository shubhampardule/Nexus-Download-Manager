import type { WsEvent } from './types'

export type { WsEvent } from './types'

type MessageListener = (event: WsEvent) => void
type ConnectionListener = (connected: boolean) => void

const API_KEY = (import.meta.env.VITE_API_KEY as string | undefined)?.trim() ?? ''

class WebSocketManager {
  private socket: WebSocket | null = null
  private reconnectTimer: number | null = null
  private reconnectDelayMs = 1_000
  private readonly maxReconnectDelayMs = 30_000
  private readonly messageListeners = new Set<MessageListener>()
  private readonly connectionListeners = new Set<ConnectionListener>()
  private manuallyDisconnected = false

  private readonly wsUrl = this.resolveWsUrl()

  constructor() {
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', this.handleVisibilityChange)
    }
  }

  connect(): void {
    this.manuallyDisconnected = false

    if (
      this.socket &&
      (this.socket.readyState === WebSocket.OPEN || this.socket.readyState === WebSocket.CONNECTING)
    ) {
      return
    }

    const socket = new WebSocket(this.wsUrl)
    this.socket = socket

    socket.onopen = () => {
      this.reconnectDelayMs = 1_000
      this.emitConnection(true)
    }

    socket.onmessage = (messageEvent) => {
      try {
        const parsed = JSON.parse(messageEvent.data as string) as WsEvent
        this.messageListeners.forEach((listener) => listener(parsed))
      } catch {
        // Ignore malformed payloads.
      }
    }

    socket.onerror = () => {
      this.emitConnection(false)
    }

    socket.onclose = () => {
      this.emitConnection(false)
      this.socket = null
      this.scheduleReconnect()
    }
  }

  disconnect(): void {
    this.manuallyDisconnected = true
    this.clearReconnectTimer()

    if (this.socket) {
      this.socket.close()
      this.socket = null
    }

    this.emitConnection(false)
  }

  onMessage(callback: MessageListener): () => void {
    this.messageListeners.add(callback)
    return () => {
      this.messageListeners.delete(callback)
    }
  }

  onConnectionChange(callback: ConnectionListener): () => void {
    this.connectionListeners.add(callback)
    return () => {
      this.connectionListeners.delete(callback)
    }
  }

  send(data: unknown): void {
    if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
      throw new Error('WebSocket is not connected')
    }

    this.socket.send(JSON.stringify(data))
  }

  private scheduleReconnect(): void {
    if (this.manuallyDisconnected || this.reconnectTimer !== null) {
      return
    }

    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null
      this.connect()
    }, this.reconnectDelayMs)

    this.reconnectDelayMs = Math.min(this.reconnectDelayMs * 2, this.maxReconnectDelayMs)
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
  }

  private emitConnection(connected: boolean): void {
    this.connectionListeners.forEach((listener) => listener(connected))
  }

  private handleVisibilityChange = (): void => {
    if (typeof document === 'undefined') {
      return
    }

    if (document.visibilityState !== 'visible') {
      return
    }

    if (!this.socket || this.socket.readyState === WebSocket.CLOSED) {
      this.connect()
    }
  }

  private resolveWsUrl(): string {
    const override = import.meta.env.VITE_WS_URL as string | undefined
    if (override && override.trim()) {
      return this.withApiKeyQuery(override.trim())
    }

    const apiBase = (import.meta.env.VITE_API_URL as string | undefined) ?? 'http://localhost:8080'
    let wsUrl: string
    if (apiBase.startsWith('https://')) {
      wsUrl = `wss://${apiBase.replace(/^https:\/\//, '').replace(/\/$/, '')}/ws`
      return this.withApiKeyQuery(wsUrl)
    }

    wsUrl = `ws://${apiBase.replace(/^http:\/\//, '').replace(/\/$/, '')}/ws`
    return this.withApiKeyQuery(wsUrl)
  }

  private withApiKeyQuery(url: string): string {
    if (!API_KEY) {
      return url
    }

    try {
      const parsed = new URL(url)
      parsed.searchParams.set('api_key', API_KEY)
      return parsed.toString()
    } catch {
      return url
    }
  }
}

export const wsManager = new WebSocketManager()

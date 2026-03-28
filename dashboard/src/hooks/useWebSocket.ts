/**
 * QRNE-X WebSocket Hook
 * Real-time connection with exponential backoff reconnection.
 */

import { useState, useEffect, useRef, useCallback } from 'react';
import type { RoutingDecision, WebSocketMessage } from '../types';

const MAX_BUFFER = 500;
const RECONNECT_DELAYS = [500, 1000, 2000, 4000, 8000, 16000, 30000];

interface UseWebSocketReturn {
  decisions: RoutingDecision[];
  isConnected: boolean;
  latestDecision: RoutingDecision | null;
  pause: () => void;
  resume: () => void;
  isPaused: boolean;
}

export function useWebSocket(token: string | null): UseWebSocketReturn {
  const [decisions, setDecisions] = useState<RoutingDecision[]>([]);
  const [isConnected, setIsConnected] = useState(false);
  const [isPaused, setIsPaused] = useState(false);
  const [latestDecision, setLatestDecision] = useState<RoutingDecision | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const retryCountRef = useRef(0);
  const reconnectTimeoutRef = useRef<ReturnType<typeof setTimeout>>();

  const connect = useCallback(() => {
    if (!token) return;

    const wsUrl = `${import.meta.env.VITE_WS_URL || 'ws://localhost:3000'}/ws/stream?token=${token}`;
    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;

    ws.onopen = () => {
      console.log('[WS] Connected');
      setIsConnected(true);
      retryCountRef.current = 0;
    };

    ws.onmessage = (event) => {
      try {
        const msg: WebSocketMessage = JSON.parse(event.data);

        if (msg.type === 'decision' && msg.data) {
          setLatestDecision(msg.data);
          setDecisions((prev) => {
            const updated = [msg.data!, ...prev];
            return updated.slice(0, MAX_BUFFER);
          });
        } else if (msg.type === 'batch' && msg.events) {
          setDecisions((prev) => {
            const updated = [...msg.events!, ...prev];
            return updated.slice(0, MAX_BUFFER);
          });
          if (msg.events.length > 0) {
            setLatestDecision(msg.events[0]);
          }
        }
      } catch (e) {
        console.error('[WS] Parse error:', e);
      }
    };

    ws.onclose = (event) => {
      console.log(`[WS] Closed: code=${event.code}`);
      setIsConnected(false);
      wsRef.current = null;

      // Exponential backoff reconnect
      if (event.code !== 4001) { // 4001 = Unauthorized, don't retry
        const delay = RECONNECT_DELAYS[Math.min(retryCountRef.current, RECONNECT_DELAYS.length - 1)];
        retryCountRef.current++;
        console.log(`[WS] Reconnecting in ${delay}ms (attempt ${retryCountRef.current})`);
        reconnectTimeoutRef.current = setTimeout(connect, delay);
      }
    };

    ws.onerror = (err) => {
      console.error('[WS] Error:', err);
    };
  }, [token]);

  useEffect(() => {
    connect();
    return () => {
      clearTimeout(reconnectTimeoutRef.current);
      wsRef.current?.close();
    };
  }, [connect]);

  const pause = useCallback(() => {
    setIsPaused(true);
    wsRef.current?.send(JSON.stringify({ type: 'pause' }));
  }, []);

  const resume = useCallback(() => {
    setIsPaused(false);
    wsRef.current?.send(JSON.stringify({ type: 'resume' }));
  }, []);

  return { decisions, isConnected, latestDecision, pause, resume, isPaused };
}

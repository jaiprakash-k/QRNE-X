/**
 * QRNE-X TypeScript Type Definitions
 * Shared types mirroring the FastAPI output contracts.
 */

export interface RoutingDecision {
  event_id: string;
  session_id: string;
  input_port: number;
  output_port: number;
  isolation_db: number;
  loss_db: number;
  confidence: number;
  mode: 'hybrid' | 'fallback' | 'rule_based';
  latency_ms: number;
  sigma_norm: number;
  fallback_streak: number;
  timestamp: string;
  frequency_hz?: number;
  amplitude_dbm?: number;
}

export interface SessionInfo {
  session_id: string;
  status: 'active' | 'degraded' | 'closed' | 'suspended';
  quantum_mode: 'mock' | 'sim' | 'hardware';
  expires_at: string;
  config_snapshot: {
    matrix_A: number[][];
    matrix_B: number[][];
    confidence_threshold: number;
    fallback_threshold: number;
    max_norm: number;
    quantum_provider: string;
  };
  created_at: string;
}

export interface MetricsSummary {
  active_sessions: number;
  total_routing_events: number;
  avg_confidence: number;
  avg_latency_ms: number;
  fallback_rate: number;
  avg_isolation_db: number;
}

export interface UserInfo {
  id: string;
  email: string;
  role: 'admin' | 'operator' | 'viewer';
  is_active: boolean;
}

export interface WebSocketMessage {
  type: 'decision' | 'batch' | 'error';
  data?: RoutingDecision;
  events?: RoutingDecision[];
  message?: string;
}

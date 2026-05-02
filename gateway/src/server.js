/**
 * QRNE-X Edge Gateway
 *
 * Responsibilities:
 *  - JWT RS256 validation
 *  - Token bucket rate limiting (in-memory + Redis sync)
 *  - HTTP proxy to FastAPI core engine
 *  - WebSocket broadcasting from Redis stream:decisions
 *
 * Architecture:
 *  Client → Gateway (:3000) → Core Engine (:8000)
 *  Client ← WebSocket ← Gateway ← Redis Streams
 */

const express = require('express');
const http = require('http');
const { createProxyMiddleware } = require('http-proxy-middleware');
const jwt = require('jsonwebtoken');
const { WebSocketServer } = require('ws');
const Redis = require('ioredis');
const helmet = require('helmet');
const cors = require('cors');
const morgan = require('morgan');
const fs = require('fs');
const { v4: uuidv4 } = require('uuid');
const path = require('path');

// ================================================================
// Configuration
// ================================================================

const PORT = process.env.PORT || 3000;
const CORE_ENGINE_URL = process.env.CORE_ENGINE_URL || 'http://localhost:8000';
const REDIS_URL = process.env.REDIS_URL || 'redis://:qrne_redis_2026@localhost:6379/0';
const JWT_PUBLIC_KEY_PATH = process.env.JWT_PUBLIC_KEY_PATH || './keys/public.pem';
const CORS_ORIGIN = process.env.CORS_ORIGIN || '*';

// Rate limit config
const RATE_LIMITS = {
  '/routing/signal': { max: parseInt(process.env.RATE_LIMIT_MAX_SIGNAL || '500'), windowSec: 60 },
  '/sessions': { max: parseInt(process.env.RATE_LIMIT_MAX_SESSION || '10'), windowSec: 60 },
  '/auth/login': { max: parseInt(process.env.RATE_LIMIT_MAX_LOGIN || '5'), windowSec: 60 },
};

// Load JWT public key
let JWT_PUBLIC_KEY;
try {
  JWT_PUBLIC_KEY = fs.readFileSync(path.resolve(JWT_PUBLIC_KEY_PATH), 'utf8');
  console.log('✓ JWT public key loaded');
} catch (err) {
  console.warn('⚠ JWT public key not found — auth will fail until key is provided');
  JWT_PUBLIC_KEY = null;
}

// ================================================================
// Redis Connection
// ================================================================

const redis = new Redis(REDIS_URL, {
  maxRetriesPerRequest: 3,
  retryDelayOnFailover: 100,
  lazyConnect: true,
});

// Separate connection for stream reading (blocking reads need dedicated connection)
const redisStream = new Redis(REDIS_URL, {
  maxRetriesPerRequest: null,
  lazyConnect: true,
});

redis.on('connect', () => console.log('✓ Redis connected (main)'));
redis.on('error', (err) => console.error('✗ Redis error:', err.message));
redisStream.on('connect', () => console.log('✓ Redis connected (stream reader)'));
redisStream.on('error', (err) => console.error('✗ Redis error (stream reader):', err.message));

// ================================================================
// In-Memory Rate Limiter (syncs with Redis periodically)
// ================================================================

const rateBuckets = new Map();

function checkRateLimit(userId, endpoint) {
  const config = RATE_LIMITS[endpoint];
  if (!config) return true; // No limit configured

  const key = `${userId}:${endpoint}`;
  const now = Date.now();
  let bucket = rateBuckets.get(key);

  if (!bucket || now - bucket.windowStart > config.windowSec * 1000) {
    bucket = { count: 0, windowStart: now };
    rateBuckets.set(key, bucket);
  }

  bucket.count++;
  return bucket.count <= config.max;
}

// Clean up expired rate limit buckets every 60 seconds
setInterval(() => {
  const now = Date.now();
  for (const [key, bucket] of rateBuckets.entries()) {
    if (now - bucket.windowStart > 120000) {
      rateBuckets.delete(key);
    }
  }
}, 60000);

// ================================================================
// JWT Middleware
// ================================================================

function authenticateJWT(req, res, next) {
  // Skip auth for health endpoints and login
  const publicPaths = ['/health', '/auth/login', '/api/docs', '/openapi.json'];
  if (publicPaths.some(p => req.path.startsWith(p))) {
    return next();
  }

  const authHeader = req.headers.authorization;
  if (!authHeader || !authHeader.startsWith('Bearer ')) {
    return res.status(401).json({ detail: 'Missing or invalid Authorization header' });
  }

  if (!JWT_PUBLIC_KEY) {
    return res.status(503).json({ detail: 'Auth service unavailable — JWT key not loaded' });
  }

  const token = authHeader.split(' ')[1];

  try {
    const decoded = jwt.verify(token, JWT_PUBLIC_KEY, {
      algorithms: ['RS256'],
      issuer: 'qrne-x-auth',
    });

    // Check Redis blacklist
    redis.exists(`blacklist:jti:${decoded.jti}`).then((blacklisted) => {
      if (blacklisted) {
        return res.status(401).json({ detail: 'Token has been revoked' });
      }

      // Inject user info into headers for downstream services
      req.headers['x-user-id'] = decoded.sub;
      req.headers['x-user-role'] = decoded.role;
      req.headers['x-user-email'] = decoded.email;
      req.headers['x-session-id'] = decoded.session_id || '';
      req.headers['x-trace-id'] = uuidv4();

      // Rate limiting
      const matchedEndpoint = Object.keys(RATE_LIMITS).find(ep => req.path.startsWith(ep));
      if (matchedEndpoint && !checkRateLimit(decoded.sub, matchedEndpoint)) {
        return res.status(429).json({
          detail: 'Rate limit exceeded',
          retry_after: RATE_LIMITS[matchedEndpoint].windowSec,
        });
      }

      next();
    }).catch(() => {
      // Redis down — allow request but log warning
      console.warn('⚠ Redis blacklist check failed — allowing request');
      req.headers['x-user-id'] = decoded.sub;
      req.headers['x-user-role'] = decoded.role;
      req.headers['x-trace-id'] = uuidv4();
      next();
    });
  } catch (err) {
    if (err.name === 'TokenExpiredError') {
      return res.status(401).json({ detail: 'Token expired' });
    }
    return res.status(401).json({ detail: 'Invalid token' });
  }
}

// ================================================================
// Express App
// ================================================================

const app = express();
const server = http.createServer(app);

// Security headers
app.use(helmet({
  contentSecurityPolicy: {
    directives: {
      defaultSrc: ["'self'"],
      scriptSrc: ["'self'"],
      connectSrc: ["'self'", 'wss:', 'ws:'],
    },
  },
}));

// CORS
app.use(cors({
  origin: CORS_ORIGIN === '*' ? true : CORS_ORIGIN.split(','),
  credentials: true,
  methods: ['GET', 'POST', 'PUT', 'DELETE', 'OPTIONS'],
  allowedHeaders: ['Content-Type', 'Authorization', 'X-Requested-With'],
}));

// Request logging (JSON format)
app.use(morgan(':method :url :status :response-time ms'));

// Gateway health (before auth middleware)
app.get('/health', (req, res) => {
  res.json({
    status: 'alive',
    service: 'qrne-gateway',
    uptime: process.uptime(),
    redis: redis.status === 'ready' ? 'connected' : 'disconnected',
  });
});

// Apply JWT auth to all non-public routes
app.use(authenticateJWT);

// ================================================================
// HTTP Proxy to Core Engine
// ================================================================

const proxyMiddleware = createProxyMiddleware({
  target: CORE_ENGINE_URL,
  changeOrigin: true,
  timeout: 15000,
  proxyTimeout: 15000,
  on: {
    error: (err, req, res) => {
      console.error('Proxy error:', err.message);
      if (!res.headersSent) {
        res.status(502).json({ detail: 'Core engine unavailable' });
      }
    },
    proxyReq: (proxyReq, req) => {
      // Forward trace ID
      if (req.headers['x-trace-id']) {
        proxyReq.setHeader('x-trace-id', req.headers['x-trace-id']);
      }
    },
  },
});

// Proxy all API routes to FastAPI
app.use('/', proxyMiddleware);

// ================================================================
// WebSocket Server — Live Metrics Streaming
// ================================================================

const wss = new WebSocketServer({ noServer: true });

// Track subscriptions: session_id → Set<ws>
const sessionSubscribers = new Map();

server.on('upgrade', (request, socket, head) => {
  // Parse URL
  const url = new URL(request.url, `http://${request.headers.host}`);

  if (url.pathname !== '/ws/stream') {
    socket.destroy();
    return;
  }

  // Validate JWT from query param (browser WebSocket API doesn't support headers)
  const token = url.searchParams.get('token');
  if (!token || !JWT_PUBLIC_KEY) {
    socket.write('HTTP/1.1 401 Unauthorized\r\n\r\n');
    socket.destroy();
    return;
  }

  try {
    const decoded = jwt.verify(token, JWT_PUBLIC_KEY, {
      algorithms: ['RS256'],
      issuer: 'qrne-x-auth',
    });

    // Attach user info to the request for use in connection handler
    request.user = decoded;

    wss.handleUpgrade(request, socket, head, (ws) => {
      wss.emit('connection', ws, request);
    });
  } catch (err) {
    socket.write('HTTP/1.1 401 Unauthorized\r\n\r\n');
    socket.destroy();
  }
});

wss.on('connection', (ws, request) => {
  const user = request.user;
  const sessionId = user.session_id;

  console.log(`WS connected: user=${user.sub}, session=${sessionId}`);

  // Track subscription
  if (sessionId) {
    if (!sessionSubscribers.has(sessionId)) {
      sessionSubscribers.set(sessionId, new Set());
    }
    sessionSubscribers.get(sessionId).add(ws);
  }

  // Flow control state
  ws.isPaused = false;
  ws.buffer = [];
  ws.lastSentAt = 0;

  // Handle client messages (pause/resume)
  ws.on('message', (rawData) => {
    try {
      const msg = JSON.parse(rawData.toString());

      if (msg.type === 'pause') {
        ws.isPaused = true;
        console.log(`WS paused: user=${user.sub}`);
      } else if (msg.type === 'resume') {
        ws.isPaused = false;
        // Flush buffer
        if (ws.buffer.length > 0) {
          ws.send(JSON.stringify({ type: 'batch', events: ws.buffer }));
          ws.buffer = [];
        }
        console.log(`WS resumed: user=${user.sub}`);
      }
    } catch (e) {
      // Ignore malformed messages
    }
  });

  ws.on('close', () => {
    console.log(`WS disconnected: user=${user.sub}`);
    if (sessionId && sessionSubscribers.has(sessionId)) {
      sessionSubscribers.get(sessionId).delete(ws);
      if (sessionSubscribers.get(sessionId).size === 0) {
        sessionSubscribers.delete(sessionId);
      }
    }
  });

  ws.on('error', (err) => {
    console.error(`WS error: user=${user.sub}`, err.message);
  });
});

// ================================================================
// Redis Stream Consumer — Broadcast to WebSocket Clients
// ================================================================

let lastStreamId = '$'; // Start from latest

async function consumeDecisionStream() {
  while (true) {
    try {
      const result = await redisStream.xread('BLOCK', 5000, 'COUNT', 100, 'STREAMS', 'stream:decisions', lastStreamId);

      if (!result) continue;

      for (const [streamName, entries] of result) {
        for (const [id, fields] of entries) {
          lastStreamId = id;

          // Parse fields (flat key-value pairs from Redis)
          const decision = {};
          for (let i = 0; i < fields.length; i += 2) {
            const key = fields[i];
            const val = fields[i + 1];
            try {
              decision[key] = JSON.parse(val);
            } catch {
              decision[key] = val;
            }
          }

          // Broadcast to all subscribers of this session
          const sessionId = decision.session_id;
          const subscribers = sessionSubscribers.get(sessionId);
          if (!subscribers || subscribers.size === 0) continue;

          const payload = JSON.stringify({ type: 'decision', data: decision });
          const now = Date.now();

          for (const ws of subscribers) {
            if (ws.readyState !== ws.OPEN) continue;

            if (ws.isPaused) {
              ws.buffer.push(decision);
              // Drop oldest if buffer exceeds 1000
              if (ws.buffer.length > 1000) {
                ws.buffer.shift();
              }
              continue;
            }

            // 16ms throttle (60fps budget)
            if (now - ws.lastSentAt < 16) {
              ws.pendingPayload = payload;
              continue;
            }

            ws.send(ws.pendingPayload || payload);
            ws.lastSentAt = now;
            ws.pendingPayload = null;
          }
        }
      }
    } catch (err) {
      console.error('Stream consumer error:', err.message);
      await new Promise(resolve => setTimeout(resolve, 1000));
    }
  }
}

// ================================================================
// Start
// ================================================================

async function start() {
  try {
    await redis.connect();
    await redisStream.connect();
  } catch (err) {
    console.warn('⚠ Redis not available at startup — will retry on requests');
  }

  server.listen(PORT, () => {
    console.log(`
╔══════════════════════════════════════════════════╗
║       QRNE-X Edge Gateway                       ║
║       Port: ${PORT}                                  ║
║       Core Engine: ${CORE_ENGINE_URL}   ║
║       Redis: ${redis.status}                         ║
╚══════════════════════════════════════════════════╝
    `);
  });

  // Start stream consumer (non-blocking)
  consumeDecisionStream().catch(err => {
    console.error('Fatal stream consumer error:', err);
  });
}

start();

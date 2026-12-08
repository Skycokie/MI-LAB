import type { NextConfig } from "next";

// Hardcoded Railway fallback for production — .env may not be available when next.config is evaluated.
// In local `next dev`, default to the local FastAPI backend on 127.0.0.1:8000 unless BACKEND_URL overrides it.
const BACKEND = (
  process.env.BACKEND_URL ||
  (process.env.NODE_ENV === "development"
    ? "http://127.0.0.1:8000"
    : process.env.NEXT_PUBLIC_API_URL ||
      "https://backend-production-35920.up.railway.app")
).replace(/\/$/, "");

if (process.env.NODE_ENV === "development") {
  console.info(`[next.config] API rewrite → ${BACKEND}`);
}

const nextConfig: NextConfig = {
  // Slim production image for Railway (node server.js from .next/standalone).
  output: "standalone",
  // Browser MCP / local tooling often opens http://127.0.0.1:3000 while `next dev`
  // advertises localhost — without this, client HMR/dev assets are blocked.
  allowedDevOrigins: ["127.0.0.1", "localhost"],
  cacheComponents: true,
  partialPrefetching: true,
  experimental: {
    agentUpgrade: "security",
    // Default 30s proxy cut-off turned slow Yahoo scans into "Internal Server Error".
    proxyTimeout: 120_000,
  },
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${BACKEND}/api/:path*`,
      },
    ];
  },
  turbopack: {
    root: __dirname,
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;

FROM node:20-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev=false

FROM node:20-alpine AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM node:20-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1
ENV PORT=3010
ENV HOSTNAME=0.0.0.0

RUN addgroup --system --gid 1001 nodejs && adduser --system --uid 1001 nextjs

# Copy standalone server + static assets
COPY --from=builder /app/.next/standalone ./
COPY --from=builder /app/.next/static ./.next/static

# better-sqlite3 native module needs to be in the standalone output
# (it's listed in serverComponentsExternalPackages so it stays external)
COPY --from=builder /app/node_modules/better-sqlite3 ./node_modules/better-sqlite3

# undici likewise stays external (bundling it corrupts proxied POST bodies —
# proven live: publicnode rejected the identical eth_call as invalid hex).
COPY --from=builder /app/node_modules/undici ./node_modules/undici

# Next.js writes the incremental/prerender cache at runtime; the standalone
# copy lands root-owned, so the non-root user gets EACCES on /app/.next/cache.
RUN mkdir -p /app/.next/cache && chown -R nextjs:nodejs /app/.next

USER nextjs
EXPOSE 3010
CMD ["node", "server.js"]

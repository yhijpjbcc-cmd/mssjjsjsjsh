# Main Sada Iraq web service. This explicitly avoids Railpack language autodetection.
FROM node:22.23.0-bookworm-slim

ENV NODE_ENV=production \
    NPM_CONFIG_FUND=false \
    NPM_CONFIG_AUDIT=false \
    NPM_CONFIG_UPDATE_NOTIFIER=false

WORKDIR /app

# Install exactly the dependency graph recorded in package-lock.json.
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund

# Include the complete application, including the separate Python translator source.
COPY . .

# Run the project's production preflight in the exact Node runtime selected above.
RUN npm run build

EXPOSE 3000
CMD ["npm", "start"]

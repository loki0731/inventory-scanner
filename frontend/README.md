# Kage Inventory web application

The interface uses React, TypeScript, Vite, and TanStack Query. Use it to manage assets, credentials, projects, and scan tasks, browse inventory and software history, and generate reports.

## Development

Use Node.js 22. Start the backend before running the development server.

```sh
npm install
npm run dev
npm run build
```

The production Dockerfile builds the frontend and serves it with Nginx. Nginx proxies `/api/` to the backend and serves the React entry point for client-side routes.

Browser sign-ins use an HTTP-only session cookie. The browser API client can also pass a configured integration bearer token from session storage. Navigation reflects the signed-in user's workspace permissions.

## Export routes

- `/software` opens the software registry and its Excel, Word, and PDF reports.
- `/software/export` opens the CVE Monitor JSON export.
- `/export` redirects to the JSON export and preserves query parameters on existing bookmarks.

See the [project README](../README.md) for deployment and the [export contract](../docs/cve-monitor-integration.md) for JSON compatibility.

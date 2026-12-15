# ThyTrader Web

The browser workstation for ThyTrader, built with SvelteKit, Svelte 5 and strict TypeScript.
Portfolio history and backtest equity curves use the pinned `lightweight-charts` library.

Most people never need this guide. `make run` from the repository root builds and serves the UI
at http://127.0.0.1:5175 (see [Setup](../docs/user/setup.md)). Use the steps below to work on the
frontend itself.

## Requirements

- Node `22.23.1`, pinned in the root `.nvmrc`. Run `nvm use` from the repository root. The
  package accepts Node 22 only. Node 24 is not supported because its Rolldown native binding has
  crashed with `SIGBUS` on Linux and WSL2 during Vite startup.
- The backend environment from the repository root (`uv sync`).

## Run the dev server

Start the API from the repository root.

```bash
uv run thytrader-api
```

Then start the web app in a second terminal.

```bash
cd web
npm ci
npm run dev
```

Vite serves on port `5175` and stops with an error if that port is taken, rather than picking
another one. Ports `5173` and `5174` are avoided on purpose. If the Compose stack is running, its
`web` and `api` services already hold `5175` and `8200`. Stop them first with
`docker compose stop web api`.

The dev server proxies `/api` to `http://127.0.0.1:8200`. Set `THYTRADER_API_PROXY_TARGET` to
point it elsewhere on loopback. A native API in the default `development` environment does not
require the installation token. If you point the proxy at an API that does, set
`THYTRADER_INSTALLATION_TOKEN` in the dev server's environment. The proxy adds it server-side and
the browser never sees it.

## Quality gates

```bash
npm run lint
npm run check
npm run test
npm run build
```

Run `npx playwright install chromium` once on a new machine. `npm run test` runs the unit and
browser component tests, then the Playwright end-to-end suite. That suite starts its own FastAPI
and SvelteKit processes on ports `18200` and `14173`. Tests use per-browser fixtures, mocked API
responses and the local API, without Coinbase credentials.

Locally, Playwright uses the Vite dev server and one browser worker. CI runs the same tests in
parallel against the compiled Node server. To reproduce one CI group after `npm run build`, run
`THYTRADER_E2E_BUILT=1 npm run test:e2e -- --fully-parallel --workers=3 --shard=1/5`.
Omit `--shard` for the whole suite. Leave `THYTRADER_E2E_DATABASE_URL` unset when running in parallel.

## Production build

Compose builds this directory with `web/Dockerfile` and serves the compiled output through
`server.js`. That server proxies `/api` the same way the dev server does and reads the
installation token from the shared credentials volume, so the token stays out of the browser.

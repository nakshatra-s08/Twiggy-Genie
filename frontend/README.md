# Twiggy Genie — Phase 3 Frontend

React 19 + TypeScript + Vite + Tailwind CSS v4 frontend for Twiggy Genie.

## Local Development

```bash
cd frontend
npm install
cp .env.example .env   # Optional; leave VITE_API_BASE_URL blank to use Vite proxy -> localhost:8000
npm run dev
```

Open `http://localhost:5173`.

## Production Build

```bash
npm run build
npm run preview
```

Set `VITE_API_BASE_URL` in Vercel to your deployed Render backend URL.

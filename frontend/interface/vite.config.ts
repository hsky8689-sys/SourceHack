import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  devtools: {
    // Remove this `apply` property to enable devtools for build as well
    apply: 'serve',
  },
  plugins: [react(), tailwindcss()],
  server: {
    // Locally, /api goes to Django (`uv run python manage.py runserver`); on Vercel a rewrite does the same.
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
})

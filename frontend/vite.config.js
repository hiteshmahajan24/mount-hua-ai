
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  build: { copyPublicDir: false, sourcemap: false },
  plugins: [
    react(),
    tailwindcss(),
  ],
})


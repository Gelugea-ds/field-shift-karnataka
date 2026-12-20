
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import cesium from 'vite-plugin-cesium'
import { cpSync, existsSync, mkdirSync } from 'node:fs'
import { resolve } from 'node:path'

function copyCesiumAssets() {
  return {
    name: 'copy-cesium-assets',
    closeBundle() {
      const source = resolve(
        process.cwd(),
        'node_modules/cesium/Build/Cesium'
      )

      const destination = resolve(process.cwd(), 'dist/cesium')

      const folders = [
        'Assets',
        'Workers',
        'ThirdParty',
        'Widgets',
      ]

      if (!existsSync(source)) {
        throw new Error(`Cesium build directory not found: ${source}`)
      }

      mkdirSync(destination, { recursive: true })

      for (const folder of folders) {
        const from = resolve(source, folder)
        const to = resolve(destination, folder)

        if (!existsSync(from)) {
          throw new Error(`Missing Cesium folder: ${from}`)
        }

        cpSync(from, to, { recursive: true })
        console.log(`Copied Cesium ${folder}`)
      }
    },
  }
}

export default defineConfig({
  base: '/field-shift-karnataka/',

  plugins: [
    cesium({ rebuildCesium: true }),
    react(),
    tailwindcss(),
    copyCesiumAssets(),
  ],

  server: {
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})

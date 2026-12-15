import { cp } from 'node:fs/promises';
import { resolve } from 'node:path';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vite';
import solidPlugin from 'vite-plugin-solid';

export default defineConfig({
  plugins: [
    solidPlugin(),
    tailwindcss(),
    {
      // main 的子目录预览和在线示例直接调用 Vite。
      name: 'cesium-runtime',
      async configResolved({ root, publicDir, isPreview }) {
        if (isPreview || !publicDir) return;
        await Promise.all(
          ['Workers', 'ThirdParty', 'Assets', 'Widgets'].map((directory) =>
            cp(
              resolve(root, 'node_modules/cesium/Build/Cesium', directory),
              resolve(publicDir, 'cesium', directory),
              { recursive: true },
            ),
          ),
        );
      },
    },
  ],
  server: {
    port: 3000,
  },
  build: {
    target: 'esnext',
  },
});

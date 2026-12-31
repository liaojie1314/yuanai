import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  esbuild: { jsx: 'automatic' },
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  test: {
    environment: 'jsdom',
    setupFiles: ['./tests/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    coverage: {
      provider: 'v8',
      thresholds: { statements: 95, branches: 88, functions: 89, lines: 95 },
      reporter: ['text', 'lcov'],
      include: ['src/**/*.{ts,tsx}'],
      // Next.js 框架入口由真实构建/浏览器验收覆盖，jsdom 单测只统计可调用模块。
      exclude: [
        'src/**/*.test.{ts,tsx}',
        'src/app/**/page.tsx',
        'src/app/**/layout.tsx',
        'src/app/global-error.tsx',
        'src/instrumentation.ts',
        'src/instrumentation-client.ts',
      ],
    },
  },
})

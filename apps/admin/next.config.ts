import type { NextConfig } from 'next'

const config: NextConfig = {
  output: 'standalone',
  transpilePackages: ['@yuanai/ui', '@yuanai/core'],
  webpack(config) {
    // 共享源码保留 ESM 的 .js 扩展名，构建时解析到实际 TypeScript 文件。
    config.resolve.extensionAlias = { '.js': ['.ts', '.tsx', '.js'], '.jsx': ['.tsx', '.jsx'] }
    return config
  },
}
export default config

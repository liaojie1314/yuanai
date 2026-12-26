import { initializeClientTelemetry } from './lib/telemetry'

// 可选诊断设施不可阻止应用加载。
void initializeClientTelemetry().catch(() => undefined)

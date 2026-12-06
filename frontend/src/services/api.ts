import type { HealthResponse } from '../../shared/contracts'

export async function getHealth(): Promise<HealthResponse> {
  const response = await fetch('/api/v1/health')
  if (!response.ok) throw new Error('Backend health check failed')
  return (await response.json()) as HealthResponse
}

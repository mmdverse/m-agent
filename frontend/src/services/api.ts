export async function api<T = any>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = { ...(init?.headers as Record<string, string> || {}) }
  if (init?.body && !(init.body instanceof FormData) && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json'
  }
  const res = await fetch(`/api${path}`, { ...init, headers })
  let data: any = null
  try { data = await res.json() } catch { data = { detail: await res.text() } }
  if (!res.ok) throw new Error(typeof data?.detail === 'string' ? data.detail : JSON.stringify(data?.detail || data))
  return data as T
}
export const get = <T = any>(p: string) => api<T>(p)
export const post = <T = any>(p: string, body?: any) => api<T>(p, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })
export const patch = <T = any>(p: string, body?: any) => api<T>(p, { method: 'PATCH', body: JSON.stringify(body || {}) })
export const put = <T = any>(p: string, body?: any) => api<T>(p, { method: 'PUT', body: JSON.stringify(body || {}) })
export const del = <T = any>(p: string) => api<T>(p, { method: 'DELETE' })

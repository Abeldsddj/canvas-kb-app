/** Keep credential decisions tied to URL origins, including non-default ports. */
export function endpoint(value: string): URL | null {
  const input = value.trim()
  if (!/^https?:\/\/[^/]/i.test(input) || /[\s\\?#]/.test(input)) return null
  try {
    const url = new URL(input)
    return url.username || url.password || url.port === '0' ? null : url
  } catch {
    return null
  }
}

export function loopback(url: URL | null): boolean {
  return !!url && ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
}

export function canvasError(value: string): string | null {
  const url = endpoint(value)
  if (!url || url.protocol !== 'https:' || !/^https:\/\/[^/@]+\/*$/i.test(value.trim())) {
    return '请填写学校 Canvas 的 HTTPS 根地址，例如 https://canvas.example.edu，不含子路径、账号或查询参数。'
  }
  const host = url.hostname.replace(/\.$/, '')
  if (
    (!host.includes('.') && !host.startsWith('[')) ||
    /\.(local|localhost|internal|lan)$/.test(host) ||
    /^(0|10|127|169\.254|172\.(1[6-9]|2\d|3[01])|192\.168)\./.test(host) ||
    /^(100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])|192\.0\.[02]|198\.(1[89]|51\.100)|203\.0\.113)\./.test(host) ||
    /^(22[4-9]|2[3-5]\d)\.\d+\.\d+\.\d+$/.test(host) ||
    /^\[(::|f[cd]|fe[89ab]|ff|2001:db8:)/.test(host)
  ) return '请填写学校 Canvas 的公网域名，不能使用本机或内网地址。'
  return null
}

/** Only suggest an origin. The original input must still pass canvasError before saving. */
export function canvasRootSuggestion(value: string): string | null {
  const input = value.trim()
  if (!/^https:\/\/[^/?#@]+[/?#]/i.test(input) || /[\s\\\x00-\x1f\x7f]/.test(input)) return null
  if (/^https:\/\/[^/?#]+\/*$/i.test(input)) return null
  try {
    const url = new URL(input)
    return canvasError(url.origin) ? null : url.origin
  } catch {
    return null
  }
}

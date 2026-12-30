/** 只放行网页链接，拒绝 javascript: 等协议。 */
export function safeHref(value: string | undefined): string | undefined {
  return value && /^https?:\/\//i.test(value) ? value : undefined
}

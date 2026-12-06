const CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]/;
const CONTROL_CHARS_GLOBAL_RE = /[\u0000-\u001f\u007f]+/g;

/**
 * Vérifie qu'une URL externe utilise strictement http: ou https: sans caractères de contrôle.
 */
export function isSafeHttpUrl(raw: string | null | undefined): boolean {
  if (!raw) return false;
  const candidate = raw.trim();
  if (!candidate || CONTROL_CHARS_RE.test(candidate)) return false;
  try {
    const parsed = new URL(candidate);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

/**
 * Nettoie un texte issu d'un paramètre d'URL (suppression des caractères de contrôle et bornage).
 */
export function sanitizeUrlParamText(
  raw: string | null | undefined,
  fallback: string,
  maxLen = 120
): string {
  if (!raw) return fallback;
  const cleaned = raw.replace(CONTROL_CHARS_GLOBAL_RE, " ").trim();
  if (!cleaned) return fallback;
  return cleaned.length > maxLen ? cleaned.slice(0, maxLen) : cleaned;
}

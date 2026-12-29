/**
 * Get XSRF token from cookie
 */
function getXsrfToken(): string {
  const cookie = document.cookie
    .split(';')
    .find(c => c.trim().startsWith('_xsrf='));
  return cookie ? decodeURIComponent(cookie.split('=')[1]) : '';
}

/**
 * Get base headers for API requests
 */
export function getHeaders(): Record<string, string> {
  return {
    'Content-Type': 'application/json',
    'X-XSRFToken': getXsrfToken(),
  };
}

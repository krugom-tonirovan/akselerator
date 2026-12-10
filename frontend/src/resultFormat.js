export const DIR_NAMES = ['С', 'СВ', 'В', 'ЮВ', 'Ю', 'ЮЗ', 'З', 'СЗ'];

export function formatNumber(value, digits = 1) {
  return new Intl.NumberFormat('ru-RU', { maximumFractionDigits: digits }).format(Number(value));
}

export function formatLength(meters) {
  return meters >= 1000 ? `${formatNumber(meters / 1000)} км` : `${formatNumber(meters, 0)} м`;
}

export function stripLabel(count) {
  if (count === 0) return 'Без лесополос';
  const last = count % 10, lastTwo = count % 100;
  const noun = lastTwo >= 11 && lastTwo <= 14 ? 'полос' : last === 1 ? 'полоса' : last >= 2 && last <= 4 ? 'полосы' : 'полос';
  return `${count} ${noun}`;
}

export function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, character => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character]);
}
